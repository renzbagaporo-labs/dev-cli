"""The page dev serves, src/web/, in a headless Chromium against dev's own server.

DEV_PAGE_SHOTS names a folder for screenshots of the page at
the widths of a phone, a tablet and a desktop, in light and dark. What the page loads from https://<host>/<path> comes
from the file <host>/<path> in DEV_TEST_CDN, /cdn in the test image.
"""

import base64
import contextlib
import fcntl
import http.client
import http.server
import json
import mimetypes
import os
import queue
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import termios
import threading
import time
import unittest
import zlib
from pathlib import Path

from support import DevCase, real_server

CHROMIUM = shutil.which("chromium") or shutil.which("google-chrome")
SHOTS = os.environ.get("DEV_PAGE_SHOTS")
CDN = Path(os.environ.get("DEV_TEST_CDN") or "/cdn")
CDN_HOSTS = sorted(host.name for host in CDN.iterdir()) if CDN.is_dir() else []
LONG = "y" * 40


def png(width, height, colour):
    """A PNG of one colour with a lighter band."""
    def chunk(kind, data):
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")

    light = bytes(min(255, c + 60) for c in colour)
    rows = b"".join(b"\0" + (light if height // 3 < y < height // 2 else bytes(colour)) * width for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x02\0\0\0")
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class Browser:
    """A Chromium spoken to in the DevTools protocol over its pipe, a zero byte after each message."""

    def __init__(self, profile, env, maps=()):
        in_read, self.out = os.pipe()
        self.inp, out_write = os.pipe()

        def pipes():  # Chromium reads its file 3 and writes its 4.
            spare = [fcntl.fcntl(fd, fcntl.F_DUPFD, 10) for fd in (in_read, out_write)]
            os.dup2(spare[0], 3)
            os.dup2(spare[1], 4)

        self.process = subprocess.Popen(
            [CHROMIUM, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run",
             "--remote-debugging-pipe", "--host-resolver-rules=MAP devbox 127.0.0.1"
             + "".join(f", MAP {name} {to}" for name, to in maps), "--ignore-certificate-errors", f"--user-data-dir={profile}", "about:blank"],
            env=env, preexec_fn=pipes, close_fds=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        os.close(in_read)
        os.close(out_write)
        self.count, self.answers, self.events, self.news = 0, {}, [], threading.Condition()
        self.writing, self.paused = threading.Lock(), queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()
        threading.Thread(target=self.serve_cdn, daemon=True).start()

    def read(self):
        rest = b""
        while data := os.read(self.inp, 1 << 20):
            *messages, rest = (rest + data).split(b"\0")
            with self.news:
                for message in map(json.loads, messages):
                    if "id" in message:
                        self.answers[message["id"]] = message
                    elif message["method"] == "Fetch.requestPaused":
                        self.paused.put(message)
                    else:
                        self.events.append(message)
                self.news.notify_all()

    def serve_cdn(self):
        """Answer the requests a window's Fetch.enable stops with the files in CDN, 404 for one it has not."""
        while True:
            event = self.paused.get()
            url = event["params"]["request"]["url"]
            file = CDN / url.partition("://")[2].partition("?")[0]
            found = ".." not in file.parts and file.is_file()
            headers = {"Access-Control-Allow-Origin": "*", "Content-Type": mimetypes.guess_type(file.name)[0] or "text/plain"}
            with contextlib.suppress(OSError):  # Of a browser closed meanwhile.
                self.post("Fetch.fulfillRequest", event["sessionId"], requestId=event["params"]["requestId"],
                          responseCode=200 if found else 404, body=base64.b64encode(file.read_bytes() if found else b"").decode(),
                          responseHeaders=[{"name": name, "value": value} for name, value in headers.items()])

    def post(self, method, session=None, **params):
        """Send a command without waiting for its answer; its number."""
        with self.writing:
            self.count += 1
            data = memoryview(json.dumps({"id": self.count, "method": method, "params": params,
                                          **({"sessionId": session} if session else {})}).encode() + b"\0")
            while data:
                data = data[os.write(self.out, data):]
            return self.count

    def call(self, method, session=None, **params):
        number = self.post(method, session, **params)
        with self.news:
            if not self.news.wait_for(lambda: number in self.answers, 30):
                raise AssertionError(f"no answer to {method}")
            answer = self.answers.pop(number)
        if "error" in answer:
            raise AssertionError(f"{method}: {answer['error']}")
        return answer["result"]

    def close(self):
        if self.process.returncode is not None:
            return
        self.process.kill()
        self.process.wait()
        os.close(self.out)


class Window:
    """A window of the browser, as a tab of its own that counts as in sight."""

    def __init__(self, case, url=None, width=1280, height=800, dark=False, target=None):
        self.case, self.browser = case, case.browser
        self.target = target or self.browser.call("Target.createTarget", url="about:blank", newWindow=True)["targetId"]
        self.session = self.browser.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        for domain in ("Page", "Runtime", "Log"):
            self.call(f"{domain}.enable")
        if CDN_HOSTS:
            self.call("Fetch.enable", patterns=[{"urlPattern": f"https://{host}/*"} for host in CDN_HOSTS])
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        self.size(width, height, dark)
        if url:
            self.open(url)

    def call(self, method, **params):
        return self.browser.call(method, self.session, **params)

    def size(self, width, height, dark=False):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 700)
        self.call("Emulation.setTouchEmulationEnabled", enabled=width < 700)
        self.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}])

    def open(self, url):
        self.call("Page.navigate", url=url)
        self.until("document.readyState === 'complete' && typeof state !== 'undefined' && !!state")

    def js(self, expression):
        got = self.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True, userGesture=True)
        if "exceptionDetails" in got:
            raise AssertionError(f"{expression}: {got['exceptionDetails']}")
        return got["result"].get("value")

    def until(self, expression, timeout=20):
        deadline = time.monotonic() + timeout
        while True:
            try:
                if value := self.js(expression):
                    return value
            except AssertionError:
                if time.monotonic() > deadline:
                    raise
            if time.monotonic() > deadline:
                raise AssertionError(f"timed out: {expression}\n{self.js('document.body.innerText')}")
            time.sleep(0.1)

    def text(self, selector):
        return self.js(f"[...document.querySelectorAll({json.dumps(selector)})].filter(e => e.checkVisibility()).map(e => e.innerText)")

    def sees(self, selector):
        return self.js(f"!!document.querySelector({json.dumps(selector)})?.checkVisibility()")

    def click(self, selector):
        self.until(f"document.querySelector({json.dumps(selector)})?.checkVisibility()")
        self.js(f"document.querySelector({json.dumps(selector)}).click()")

    def key(self, key, commands=()):
        for kind in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent", type=kind, key=key, code=key, commands=list(commands) if kind == "keyDown" else [])

    def slow(self, bytes_per_second, latency=300):
        """A slow link from here on; 0 bytes takes the limits away."""
        self.call("Network.enable")
        self.call("Network.emulateNetworkConditions", offline=False, latency=latency if bytes_per_second else 0,
                  downloadThroughput=bytes_per_second or -1, uploadThroughput=bytes_per_second or -1)

    def traffic(self):
        """[(path, bytes over the wire)] of the finished requests since Network.enable."""
        asked, done = {}, []
        for event in self.browser.events[:]:
            if event.get("sessionId") == self.session:
                params = event["params"]
                if event["method"] == "Network.requestWillBeSent":
                    asked[params["requestId"]] = params["request"]["url"].partition(self.case.url)[2]
                elif event["method"] == "Network.loadingFinished" and params["requestId"] in asked:
                    done.append((asked[params["requestId"]], params["encodedDataLength"]))
        return done

    def reload(self):
        self.js("window.old = true")
        self.call("Page.reload")
        self.until("!window.old && document.readyState === 'complete' && typeof state !== 'undefined' && !!state")

    def shot(self, name):
        if SHOTS:
            time.sleep(0.4)  # For images and the frame of a page.
            data = self.call("Page.captureScreenshot", format="png")["data"]
            (Path(SHOTS) / f"{name}.png").write_bytes(base64.b64decode(data))

    def fits(self):
        """What reaches past the window's sides, [] when nothing does."""
        return self.js("""[...document.querySelectorAll('body *')].filter(e => e.checkVisibility() && !e.closest('#stage, .doc, .copies, .xterm-helpers, .xterm-char-measure-element'))
            .filter(e => { const r = e.getBoundingClientRect(); return r.width && (r.right > innerWidth + 1 || r.left < -1); })
            .map(e => e.outerHTML.slice(0, 120))""")


@unittest.skipUnless(CHROMIUM, "needs chromium")
class PageTests(DevCase):
    def setUp(self):
        super().setUp()
        self.browser = Browser(self.root / "chromium", {**self.env, "PATH": os.environ["PATH"]})
        self.addCleanup(self.browser.close)
        # Over plain HTTP by a name, as from another machine: by localhost or 127.0.0.1 a browser would allow the page
        # what it withholds there, the clipboard first.
        self.url = f"http://devbox:{self.port}/"

    def window(self, path="", **size):
        return Window(self, self.url + path, **size)

    def share(self, wt, name, data, *args):
        """dev web share of a file outside the repository; its name in .dev/share/."""
        file = self.root / "out" / name
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(data if isinstance(data, bytes) else data.encode())
        return self.dev("web", "share", str(file), *args, cwd=wt).strip().rpartition("#")[2]

    def fake_program(self, name, session, title):
        """An agent dev did not start, named name and running in a window of session, title its terminal's."""
        program = self.root / "bin" / name
        self.named_sleeper(program)
        before = len(self.sh("tmux", "list-windows", "-t", f"={self.full(session)}").stdout.splitlines())
        self.type_in_new_window(session, f"{program} 600")
        self.sh("tmux", "select-pane", "-t", f"={self.full(session)}:{before}.0", "-T", title)

    def no_errors(self):
        """No script of the page's failed and its Content-Security-Policy stopped nothing of it."""
        said = [e["params"] for e in self.browser.events if e["method"] == "Runtime.exceptionThrown"
                or e["method"] == "Log.entryAdded" and "Content Security Policy" in e["params"]["entry"]["text"]]
        self.assertEqual([], said)

    @real_server
    def test_the_sidebar_shows_worktrees_and_every_agent_by_name_with_its_logo(self):
        self.agent_setup()
        self.dev("wt", "open", "one")
        self.dev("wt", "open", "two")
        self.dev("wt", "open", "shut")
        self.dev("wt", "close", "shut")
        self.start_agent(self.pane_of("proj/one"))
        self.write(".codex/session_index.jsonl", {"id": "a", "thread_name": f"Sort the <i>parser</i> {LONG}"})
        self.fake_program("codex", "proj/two", "\u280b Sort the <i>parser</i> " + LONG)
        self.fake_program("codex-b", "proj/two", "two")
        self.fake_program("codex-c", "proj/two", "")
        self.fake_program("cursor-agent", "proj/two", "Review the plan")
        window = self.window()
        two = '#tree a[href$="/proj/two/"]'
        window.until(f"document.querySelectorAll('{two} .agent').length === 4")
        self.assertEqual("page", window.js("document.querySelector('#tree [aria-current]')?.getAttribute('aria-current') || 'page'"))
        self.assertEqual([f"Sort the <i>parser</i> {LONG}", "Codex", "1", "Codex", "2", "Review the plan"],
                         window.text(f"{two} .agent :is(.cut, .num)"))
        window.until(f"document.querySelector('{two.replace('two', 'one')} .agent .named')?.textContent === 'one1'")
        self.assertEqual(["Codex", "Codex", "Codex", "Cursor"],
                         window.js(f"[...document.querySelectorAll('{two} .logo')].map(e => e.title === e.getAttribute('aria-label') && e.title)"))
        self.assertEqual(4, window.js(f"document.querySelectorAll('{two} .logo svg[fill=currentColor] path').length"))
        self.assertIn(LONG, window.js(f"document.querySelector('{two} .agent .cut').title"))
        # The closed worktree waits behind a count, stays unfolded through a reload, and unfolds when gone to.
        shut = '#tree a[href$="/proj/shut/"]'
        self.assertEqual([], window.text(shut))
        self.assertEqual(["2 closed"], window.text("#tree .more"))  # The main checkout, with no session, is the other.
        window.click("#tree .more")
        self.assertTrue(window.js("document.querySelector('#tree a[href$=\"/proj/\"] .ic').getAttribute('aria-label')"))
        self.assertEqual("main", window.text('#tree a[href$="/proj/"] .name')[0])
        self.assertEqual(["closed"], window.text(shut + " .word"))
        window.reload()
        self.assertEqual(["closed"], window.text(shut + " .word"))
        window.click("#tree .more")
        self.assertEqual([], window.text(shut))
        direct = self.window("proj/shut/")
        direct.until("!$('shut').hidden")
        direct.click("#show-side")
        self.assertEqual(["closed"], direct.text(shut + "[aria-current] .word"))
        direct.click("#tree .more")  # It folds with its worktree on view, and the next poll leaves it so.
        time.sleep(3)
        self.assertEqual([], direct.text(shut))
        self.assertEqual(["idle"], window.text('#tree a[href$="/proj/one/"] .word'))
        # Blocked stands out, on a folded repository too.
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/one"), "block", "Enter")
        window.until("""[...document.querySelectorAll('#tree a[href$="/proj/one/"] .pill')].some(e => e.innerText === 'blocked')""")
        self.assertTrue(window.sees("main .void"))
        window.click("#tree .repo")
        self.assertEqual(["1 blocked"], window.text("#tree .pill"))
        window.reload()
        self.assertEqual(["1 blocked"], window.text("#tree .pill"))
        self.assertEqual([], window.fits())
        self.no_errors()

    @real_server
    def test_the_number_agents_are_told_apart_by_stays_in_sight(self):
        self.agent_setup()
        self.dev("wt", "open", "a_worktree_with_a_long_name_of_its_own")
        where = "proj/a_worktree_with_a_long_name_of_its_own"
        for n, title in enumerate(("title Fix the login", "title Fix the login", "", "title Something else entirely")):
            pane = self.pane_of(where) if not n else self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full(where)}:",
                                                             "-c", str(self.wt(where[5:]))).stdout.strip()
            self.start_agent(pane)
            self.sh("tmux", "send-keys", "-t", pane, title, *(["Enter"] if title else []))
        numbers = lambda window, at: window.js(f"""[...document.querySelectorAll('{at} .num')].map(e => {{ const r = e.getBoundingClientRect();
            return r.width > 4 && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === e && e.textContent; }})""")
        window = self.window(where + "/")
        window.click("#show-side")
        window.until("document.querySelectorAll('#about .num').length === 3")
        self.assertEqual([["1", "2", "3"]] * 2, [numbers(window, "#about"), numbers(window, "#tree")])
        window.shot("agents_alike")
        phone = self.window(where + "/", width=390)
        phone.until("document.querySelectorAll('#about .num').length === 3")
        self.assertEqual(["1", "2", "3"], numbers(phone, "#about"))
        self.assertEqual([], phone.fits())
        phone.shot("agents_alike_phone")
        phone = self.window(width=390)
        phone.until("document.querySelectorAll('#tree .num').length === 3")
        self.assertEqual(["1", "2", "3"], numbers(phone, "#tree"))
        phone.shot("agents_alike_phone_tree")

    @real_server
    def test_an_agent_goes_by_its_short_name_wherever_it_is_shown(self):
        self.agent_setup()
        self.dev("wt", "open", "rev3_layout")
        self.dev("wt", "open", "thermal")
        where, wt, title = "proj/rev3_layout", self.wt("rev3_layout"), "Move the gauge connector to the left side"
        opened = lambda: self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full(where)}:", "-c", str(wt)).stdout.strip()
        say = lambda agent, text: self.sh("herdr-core", "send", agent, text, env=self.hc_env())
        (wt / "plot.txt").write_text("x")
        first, other = self.start_agent(self.pane_of(where)), self.start_agent(opened(), kind="agy")
        self.start_agent(opened())
        self.start_agent(self.pane_of("proj/thermal"))
        # By their logos the two are told apart.
        for agent in (first, other):
            say(agent, "title " + title)
        full = "proj-claude-move-the-gauge-connector-to"
        self.wait_for(lambda: self.dev("wt", "ls", "-l").count("-move-the-gauge-connector-to") == 2, "the names")
        # One shared before agents had names, and one for the other agent.
        self.write(".codex/session_index.jsonl", {"id": "aaaaaaaa-1", "thread_name": "An older session"})
        own = next(t for t in self.hc_live() if t["name"] == other)["labels"]["dev.id"]
        self.log_of(wt, ("01:00:00", "old.txt", "codex", "aaaaaaaa-1", {}), ("02:00:00", "asked.txt", "me", "", {"to": own, "to_name": "x"}))
        say(first, f"run {sys.executable} {self.program} web share plot.txt -m 'the gauge'")
        self.wait_for(lambda: (wt / ".dev/ran_0.txt").exists(), "the file")
        shown = lambda at, window: window.js(f"[...document.querySelectorAll('{at} .named')].map(e => e.innerText.replace(/\\s+/g, ''))")
        named = ["move-the-gauge-connector-to", "move-the-gauge-connector-to", "rev3_layout2"]
        for width in (1280, 390):
            window = self.window(where + "/", width=width)
            window.until("document.querySelectorAll('.set').length === 3 && document.querySelectorAll('.who').length === 3")
            if width > 390:
                window.click("#show-side")
                self.assertEqual(named, shown("#about", window))
            self.assertEqual([["move-the-gauge-connector-to"], ["you", "move-the-gauge-connector-to"], ["Anoldersession"]],
                             window.js("[...document.querySelectorAll('.set h2')].map(h => [...h.querySelectorAll('.named')].map(e => e.innerText.replace(/\\s+/g, '')))"))
            self.assertEqual(f"{title}, {full}", window.js("document.querySelector('.set h2 .cut').title"))
            self.assertEqual(f"{title}, proj-agy-move-the-gauge-connector-to", window.js("document.querySelectorAll('.set h2')[1].querySelectorAll('.cut')[1].title"))
            self.assertTrue(window.js("(e => e.scrollWidth <= e.clientWidth)(document.querySelectorAll('.set h2')[1].querySelector('.cut'))"))  # All of "you".
            self.assertEqual([], window.fits())
            window.shot(f"names_{width}")
            if width == 390:
                window = self.window(width=width)
                window.until("document.querySelectorAll('#tree .agent').length === 4")
                window.shot("names_390_tree")
            self.assertEqual([*named, "thermal1"], shown("#tree", window))
            self.assertEqual(f"{title}, {full}, Claude, tmux pane 0.0", window.js("document.querySelector('#tree .agent .cut').title"))
            self.assertEqual("Copy name: " + full, window.js("document.querySelector('#tree .copy-name').title"))
            self.assertEqual([], window.fits())
        self.no_errors()

    @real_server
    def test_the_files_of_a_worktree_are_searched_by_name_note_and_agent(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")
        wt = self.wt("feat")
        agent = self.start_agent(self.pane_of("proj/feat"))
        self.sh("herdr-core", "send", agent, "title Move the gauge connector to the left side", env=self.hc_env())
        self.wait_for(lambda: "move-the-gauge" in self.dev("wt", "ls", "-l"), "the name")
        own = self.hc_live()[0]["labels"]["dev.id"]
        self.write(".codex/session_index.jsonl", {"id": "aaaaaaaa-1", "thread_name": "Thermal survey"})
        self.log_of(wt, ("01:00:00", "plot.png", "claude", "", {"agent": own, "by": "x", "note": "First try"}),
                    ("01:00:10", "layout.txt", "claude", "", {"agent": own, "by": "x", "note": "Board, both sides"}),
                    ("02:00:00", "survey.csv", "codex", "aaaaaaaa-1", {}), ("03:00:00", "photo.png", "me", "", {"to": own, "to_name": "x"}),
                    ("04:00:00", "plot.png", "me", "", {"note": "from the phone"}))
        self.log_of(self.wt("other"), ("01:00:00", "plot.png", "me", "", {}))
        shown = """[...document.querySelectorAll('.set')].filter(e => e.checkVisibility()).map(e => [e.querySelector('.count').innerText,
                   ...[...e.querySelectorAll('.card')].filter(c => c.checkVisibility()).map(c => c.querySelector('strong').innerText)])"""
        whole = [["1 file from", "plot.png"], ["1 file from", "photo.png"], ["1 file from", "survey.csv"], ["2 files from", "plot.png", "layout.txt"]]
        label = "document.activeElement.getAttribute('aria-label')"
        for width in (1280, 390):
            window = self.window("proj/feat/", width=width)
            window.until("document.querySelectorAll('.card').length === 5 && !!document.querySelector('.who')")
            window.until("[...document.querySelectorAll('.from')].some(e => e.innerText.includes('move-the-gauge'))")
            window.shot(f"files_closed_{width}")
            head = "$('head').getBoundingClientRect().height"
            before = window.js(head)
            window.click("#open-sift")
            self.assertEqual(["Search files by name, note or agent", "true", before],
                             window.js(f"[{label}, $('open-sift').getAttribute('aria-expanded'), {head}]"))
            self.assertEqual(whole, window.js(shown))
            window.shot(f"files_open_{width}")

            def sought(text):
                window.js(f"$('sought').value = {json.dumps(text)}; $('sought').dispatchEvent(new Event('input'))")
                return window.js(shown)

            window.js("window.first = document.querySelector('.card')")
            self.assertEqual([whole[0], ["1 of 2 files from", "plot.png"]], sought("PLOT"))
            self.assertEqual(["2 of 5"], window.text("#matches"))
            self.assertEqual(["latest of 2", "newer exists"], window.text(".card .pill"))
            for text, found in (("first plot", [["1 of 2 files from", "plot.png"]]), ("both  board", [["1 of 2 files from", "layout.txt"]]),
                                ("connector-to", [whole[1], whole[3]]), ("proj-claude-move", [whole[1], whole[3]]),  # Also whom it is for.
                                ("left side", [whole[1], whole[3]]), ("thermal", [whole[2]]), ("codex", [whole[2]]), ("you photo", [whole[1]]),
                                ("2026", []), ("  ", whole)):
                self.assertEqual(found, sought(text), text)
            self.assertTrue(window.js("first.isConnected"))  # Nothing was drawn again.
            sought("gauge png")
            window.shot(f"files_found_{width}")
            self.assertEqual([], sought("nothing like it"))
            self.assertEqual((["No file matches"], ["0 of 5"]), (window.text("#feed .none"), window.text("#matches")))
            self.assertEqual([], window.fits())
            window.shot(f"files_none_{width}")
            if width == 390:
                self.assertGreaterEqual(window.js("Math.min(...['open-sift', 'shut-sift', 'sought'].map(id => $(id).getBoundingClientRect().height))"), 44)
            # Enter opens the first; back from it the search is as it was. A link leads to a file it hides.
            sought("thermal")
            window.key("Enter")
            window.until("!!$('reader')")
            self.assertEqual([False, "Close"], window.js(f"[$('sift').checkVisibility(), {label}]"))
            window.js("location.hash = '20260101-030000-photo.png'")
            window.until("document.querySelector('.tools strong')?.innerText === 'photo.png'")
            window.click("#close-file")
            window.until("!!$('feed')")
            self.assertEqual([whole[2]], window.js(shown))
            window.js("$('sought').focus()")
            window.key("Escape")
            self.assertEqual([False, "Search files"], window.js(f"[$('sift').checkVisibility(), {label}]"))
            self.assertEqual(whole, window.js(shown))
            window.click("#open-sift")
            sought("photo")
            window.click("#shut-sift")
            self.assertEqual((whole, "Search files"), (window.js(shown), window.js(label)))
            # Another worktree has a search of its own.
            window.click("#open-sift")
            sought("photo")
            window.js("go(urlOf('proj/other'))")
            window.until("document.querySelectorAll('.card').length === 1")
            self.assertEqual([False, ""], window.js("[$('sift').checkVisibility(), $('sought').value]"))
            self.assertEqual([["1 file from", "plot.png"]], window.js(shown))
        self.no_errors()

    @real_server
    def test_a_search_goes_on_as_files_arrive_and_is_quick(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        clock = lambda n: f"{n // 60:02}:{n % 60:02}:00"
        self.log_of(wt, *((clock(n * 4), f"{'plot' if n % 2 else 'table'}-{n:03}.txt", "claude", f"aaaaaaaa-{n % 5}", {"note": f"run {n}"}) for n in range(300)))
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.card').length === 300")
        window.click("#open-sift")
        window.call("Performance.enable", timeDomain="threadTicks")  # Of the processor, which other tests leave alone.
        spent = lambda: next(m["value"] for m in window.call("Performance.getMetrics")["metrics"] if m["name"] == "TaskDuration")
        before = spent()
        window.js("""['p', 'pl', 'plo', 'plot', 'plot 1', 'plot', ''].forEach(text => { $('sought').value = text;
            $('sought').dispatchEvent(new Event('input')); document.body.offsetHeight; })""")
        self.assertLess(spent() - before, 1)  # For the seven of them.
        window.js("$('sought').value = 'plot'; $('sought').dispatchEvent(new Event('input')); $('sought').setSelectionRange(1, 3); $('view').scrollTop = 3000")
        window.until("$('matches').innerText === '150 of 300'")
        first = """(top => { const c = [...document.querySelectorAll('.card')].find(c => c.getBoundingClientRect().bottom > top); return [c.dataset.file, Math.round(c.getBoundingClientRect().top)]; })($('view').getBoundingClientRect().top)"""
        was = window.js(first)
        self.log_of(wt, ("23:00:00", "plot-new.txt", "me", "", {}), ("23:10:00", "table-new.txt", "me", "", {}))
        window.until("$('matches').innerText === '151 of 302'")
        self.assertEqual(was, window.js(first))
        self.assertEqual(["sought", 1, 3], window.js("[document.activeElement.id, $('sought').selectionStart, $('sought').selectionEnd]"))
        self.assertEqual("plot-new.txt", window.js("[...document.querySelectorAll('.card')].find(c => !c.hidden && !c.parentElement.parentElement.hidden).querySelector('strong').innerText"))
        # One that came while there was no search, waiting behind its button, is found too.
        window.click("#shut-sift")
        window.js("$('view').scrollTop = 3000")
        self.log_of(wt, ("23:20:00", "late.txt", "me", "", {}))
        window.until("!!$('fresh')")
        was = window.js("$('view').scrollTop")
        window.click("#open-sift")
        self.assertEqual(was, window.js("$('view').scrollTop"))
        window.js("$('sought').value = 'late'; $('sought').dispatchEvent(new Event('input'))")
        self.assertEqual(["late.txt"], window.text(".card strong"))
        self.no_errors()

    @real_server
    def test_each_window_keeps_its_own_worktree_and_sidebar(self):
        for name in ("one", "two", "three"):
            self.dev("wt", "open", name)
        kept = {name: self.share(self.wt(name), f"{name}.txt", name) for name in ("one", "two", "three")}
        overview = self.window()
        self.assertTrue(overview.sees("#side"))
        windows = {name: self.window(f"proj/{name}/#{kept[name]}") for name in kept}

        def shows(name):
            windows[name].until(f"document.querySelector('.tools strong')?.innerText === '{name}.txt'")
            self.assertTrue(windows[name].js("document.title").startswith(f"proj/{name} "))
            self.assertEqual([name], windows[name].text("#title"))

        for name in kept:  # A link dev web share prints opens its worktree alone.
            shows(name)
            self.assertFalse(windows[name].sees("#side"))
        windows["two"].click("#show-side")
        self.assertTrue(windows["two"].sees("#side"))
        overview.click('#tree a[href$="/proj/one/"]')
        overview.until("document.title.startsWith('proj/one')")
        self.assertTrue(overview.sees("#side"))
        overview.click('#tree a[href$="/proj/three/"]')
        for name in kept:
            shows(name)
            self.assertEqual(name == "two", windows[name].sees("#side"))
        for window in (*windows.values(), overview):
            window.reload()
        for name in kept:
            shows(name)
            self.assertEqual(name == "two", windows[name].sees("#side"))
        self.assertTrue(overview.js("document.title").startswith("proj/three"))
        overview.js("history.back()")
        overview.until("document.title.startsWith('proj/one')")
        # What a window's choice is kept in is its own.
        self.assertEqual(["null", "null"], overview.js("['side', 'folded'].map(k => String(localStorage.getItem(k)))"))
        # A new tab from the sidebar has a worktree of its own, alone as from any link.
        link = overview.js("""document.querySelector('#tree a[href$="/proj/two/"]').href""")
        self.assertEqual(self.url + "proj/two/", link)
        before = {t["targetId"] for t in self.browser.call("Target.getTargets")["targetInfos"]}
        modifier = "metaKey" if sys.platform == "darwin" else "ctrlKey"
        overview.js(f"""document.querySelector('#tree a[href$="/proj/two/"]').dispatchEvent(
            new MouseEvent('click', {{ bubbles: true, cancelable: true, {modifier}: true }}))""")
        self.wait_for(lambda: {t["targetId"] for t in self.browser.call("Target.getTargets")["targetInfos"]} - before, "a new tab")
        [new] = [t["targetId"] for t in self.browser.call("Target.getTargets")["targetInfos"] if t["targetId"] not in before]
        tab = Window(self, target=new)
        tab.until("document.title.startsWith('proj/two')")
        self.assertFalse(tab.sees("#side"))
        self.assertTrue(overview.js("document.title").startswith("proj/one"))
        self.no_errors()

    @real_server
    def test_a_dozen_windows_do_not_starve_each_other(self):
        for name in ("one", "two", "three"):
            self.dev("wt", "open", name)
        windows = [self.window(f"proj/{name}/") for name in ("one", "two", "three") * 4]
        for window in windows:
            window.js("""window.took = []; { const real = fetch; window.fetch = async (...a) => { const t = performance.now(); const r = await real(...a); took.push(performance.now() - t); return r; }; }""")
        time.sleep(7)
        took = [window.js("took") for window in windows]
        self.assertTrue(all(len(one) >= 2 for one in took), took)
        self.assertLess(max(max(one) for one in took), 2000)
        # A file reaches them all in a poll or so.
        self.share(self.wt("one"), "late.txt", "x")
        start = time.monotonic()
        for window in windows[::3]:
            window.until("document.querySelector('.card strong')?.innerText === 'late.txt'")
        self.assertLess(time.monotonic() - start, 8)
        # One out of sight asks for nothing.
        windows[0].js("""Object.defineProperty(document, 'hidden', { value: true, configurable: true })""")
        time.sleep(2.5)
        windows[0].js("took.length = 0")
        time.sleep(5)
        self.assertEqual([], windows[0].js("took"))
        windows[0].js("""delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))""")
        windows[0].until("took.length > 0")
        self.no_errors()

    @real_server
    def test_shared_files_of_every_kind_open_and_copies_and_sets_lead_on(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        files = {"old.txt": "first", "plot.png": png(640, 400, (30, 90, 60)), "notes.md": "# Title\n\ntext\n", "table.csv": 'a,b\n"1,2",3\n',
                 "code.py": "print(1)\n" * 300, "page.html": "<h1>Report</h1>", "data.bin": b"\0\1", "doc.pdf": b"%PDF-1.4\n",
                 "clip.mp4": b"\0", "big.html": "<!doctype html><h1>Big</h1>" + "<!-- " + "x" * (6 << 20) + " -->"}
        kept = {name: self.share(wt, name, data, "-m", f"note on {name}", "--from", "codex", "--session", "aaaaaaaa-1") for name, data in files.items()}
        newer = self.share(wt, "old.txt", "second", "--from", "claude", "--session", "bbbbbbbb-2")
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.card').length === 11")
        self.assertEqual(2, len(window.text(".set")))
        self.assertEqual(["Claude", "Codex"], window.text(".set h2 .cut"))
        self.assertEqual(["Claude", "Codex"], window.js("[...document.querySelectorAll('.set h2 .logo')].map(e => e.title)"))

        def shown(name, expression):
            window.js(f"location.hash = '#{kept[name]}'")
            window.until(f"document.querySelector('.tools strong')?.innerText === '{name}'")
            window.until(expression)

        shown("plot.png", "document.querySelector('#stage img')?.naturalWidth === 640")
        shown("code.py", "document.querySelector('#stage pre')?.innerText.split('\\n').length >= 200")
        window.click("#stage .more")
        window.until("document.querySelector('#stage pre').innerText.trim().split('\\n').length === 300")
        shown("table.csv", "document.querySelector('#stage td')?.innerText === '1,2'")
        shown("notes.md", "document.querySelector('#stage')?.innerText.includes('Title')")
        shown("data.bin", "!!document.querySelector('#stage .void')")
        shown("clip.mp4", "!!document.querySelector('#stage video')")
        shown("doc.pdf", "!!document.querySelector('#stage iframe:not([sandbox])')")
        for name in ("page.html", "big.html"):  # Of any size.
            shown(name, "document.querySelector('#stage iframe')?.getAttribute('sandbox') === 'allow-scripts'")
        self.assertNotIn("Source", window.js("[...document.querySelectorAll('.tools .btn')].map(e => e.title)"))
        # The older of two copies says so, and leads to the newer.
        shown("old.txt", "document.querySelector('#stage pre')?.innerText.trim() === 'first'")
        window.click("#reader .band a")
        window.until("document.querySelector('#stage pre')?.innerText.trim() === 'second'")
        self.assertTrue(window.js("location.hash").endswith(newer))
        if CDN_HOSTS:  # Markdown rendered, its source a click away.
            shown("notes.md", "document.querySelector('.md h1')?.innerText === 'Title'")
            window.js("[...document.querySelectorAll('.tools .btn')].find(e => e.title === 'Source' && !e.disabled).click()")
            window.until("!document.querySelector('.md') && document.querySelector('#stage pre')?.innerText.includes('# Title')")
        # Through a set, and back to the list from wherever it led.
        window.open(self.url + "proj/feat/")
        window.click(f'[data-file="{kept["plot.png"]}"]')
        window.click('[aria-label="Next in this set"]')
        window.until("document.querySelector('.tools strong')?.innerText === 'notes.md'")
        window.js("history.back()")
        window.until("document.querySelectorAll('.card').length === 11")
        window.click(f'[data-file="{kept["plot.png"]}"]')
        window.key("Escape")
        window.until("document.querySelectorAll('.card').length === 11 && !location.hash")
        self.no_errors()

    @real_server
    def test_files_and_text_are_sent_and_a_failed_send_is_tried_again(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")  # The server ends with the last session.
        window = self.window("proj/feat/")
        window.until("!!document.querySelector('.void')")
        drop = """{ const d = new DataTransfer(); for (const [n, t] of %s) d.items.add(new File([t], n));
            document.body.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: d })); }"""
        window.js(drop % json.dumps([["a b.txt", "one"], ["c.txt", "two"]]))
        self.assertEqual("proj/feat", window.js("dest"))
        window.js("$('note').value = 'look at these'")
        # The server goes while the first is on its way; what was not sent stays, to send again.
        self.stop_server()
        window.click("#send")
        window.until("!$('failed').hidden && !sending")
        self.assertEqual(2, len(window.text(".item")))
        self.assertEqual(["Retry"], window.text("#send"))
        self.dev("web", "url", cwd=self.wt("feat"))
        window.click("#send")
        window.until("$('tray').hidden")
        self.assertEqual([("a_b.txt", "look at these"), ("c.txt", "look at these")],
                         [(e["file"][16:], e["note"]) for e in self.shared(self.wt("feat"))])
        window.until("document.querySelectorAll('.card').length === 2")
        window.js("""{ const d = new DataTransfer(); d.setData('text', 'a\\tb\\n1\\t2\\n');
            document.body.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: d })); }""")
        window.until("document.querySelector('.item .edit')?.innerText === 'snippet.tsv'")
        window.click("#send")
        self.wait_for(lambda: len(self.shared(self.wt("feat"))) == 3, "the snippet")
        window.until("$('tray').hidden && !sending")
        window.click("#open-tray")
        window.click("#snip")
        window.js("$('sbody').value = '# A heading'; $('sname').value = 'plan'; $('sbody').oninput()")
        window.click("#ssave")
        window.until("document.querySelector('.item .edit')?.innerText === 'plan.md'")
        # On another worktree nothing pasted or dropped joins what waits for this one.
        window.click("#show-side")
        window.click('#tree a[href$="/proj/other/"]')
        window.until("$('title').textContent === 'other'")
        window.click("#shut-tray")
        window.js(drop % json.dumps([["wrong.txt", "x"]]))
        self.assertTrue(window.sees("#other"))
        self.assertEqual(1, window.js("pending.length"))
        window.click('#tree a[href$="/proj/feat/"]')
        window.until("$('title').textContent === 'feat'")
        self.assertFalse(window.sees("#other"))
        # Closed, the worktree can still be read, and nothing sent to it.
        window.click(".item .square")
        self.dev("wt", "close", "feat")
        window.until("!$('shut').hidden && $('open-tray').hidden")
        window.js("$('tray').hidden = true")
        window.js(drop % json.dumps([["d.txt", "x"]]))
        self.assertFalse(window.sees("#tray"))
        window.until("document.querySelectorAll('.card').length === 3")
        window.open(self.url + "proj/nope/")
        self.assertEqual(self.url, window.js("document.querySelector('.void .btn').href"))
        self.no_errors()

    @real_server
    def test_copying_and_pasting_work_over_plain_http(self):
        self.dev("wt", "open", "feat")
        file = self.share(self.wt("feat"), "log.txt", "the text\n")
        window = self.window(f"proj/feat/#{file}")
        self.assertEqual([False, "undefined"], window.js("[isSecureContext, typeof navigator.clipboard]"))
        window.until("!!document.querySelector('#stage pre')")
        window.js("openTray()")

        def pasted():
            window.js("$('note').value = ''; $('note').focus()")
            window.key("v", ["paste"])
            return window.js("$('note').value")

        window.click(".tools .primary")
        self.assertTrue(window.sees("#toast"))
        self.assertEqual(f".dev/share/{file}", pasted())
        window.js("[...document.querySelectorAll('.tools .btn')].find(b => b.title === 'Copy text').click()")
        self.assertEqual("the text\n", pasted())
        # Refused, it says so and has the text to select.
        window.js("document.execCommand = () => false; window.prompt = (...said) => { window.said = said; }")
        window.click(".tools .primary")
        self.assertEqual(f".dev/share/{file}", window.js("said[1]"))
        # A screenshot pasted is on its way in a paste and a key.
        window.js("$('note').value = ''")
        image = base64.b64encode(png(20, 10, (1, 2, 3))).decode()
        window.js("""{ const d = new DataTransfer(); d.items.add(new File([Uint8Array.from(atob('%s'), c => c.charCodeAt(0))], 'image.png', { type: 'image/png' }));
            document.body.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: d })); }""" % image)
        self.assertEqual("proj/feat", window.js("dest"))
        self.assertTrue(window.js("document.activeElement === $('note')"))
        window.js("$('note').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true }))")
        self.wait_for(lambda: len(self.shared(self.wt("feat"))) == 2, "the screenshot")
        sent = self.shared(self.wt("feat"))[1]["file"]
        self.assertEqual(base64.b64decode(image), (self.wt("feat") / ".dev/share" / sent).read_bytes())
        self.no_errors()

    LOSE_ANSWER = """{ const send = XMLHttpRequest.prototype.send; XMLHttpRequest.prototype.send = function (body) {
        this.onload = () => this.onerror(); XMLHttpRequest.prototype.send = send; send.call(this, body); }; }"""

    @real_server
    def test_a_file_that_was_deleted_says_so(self):
        self.dev("wt", "open", "feat")
        for name in ("kept.txt", "plan.txt"):
            self.share(self.wt("feat"), name, b"x")
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.card').length === 2")
        gone = self.shared(self.wt("feat"))[1]["file"]
        (self.wt("feat") / ".dev/share" / gone).unlink()
        window.until("document.querySelectorAll('.card .pill').length === 1")
        self.assertEqual(["deleted"], window.text(".card .pill"))
        window.click(f'[data-file="{gone}"]')
        window.until("document.querySelector('#stage .void')?.innerText.includes('Deleted')")
        self.assertEqual([], window.text("#reader .tools a"))
        self.no_errors()

    @real_server
    def test_on_a_slow_link_a_sending_cut_off_is_sent_again_once(self):
        self.dev("wt", "open", "feat")
        share = self.wt("feat") / ".dev/share"
        window = self.window("proj/feat/")
        window.until("!!document.querySelector('.void')")
        window.slow(100_000)
        window.js("addFiles([new File([new Uint8Array(700000).fill(65)], 'big.bin')])")
        window.click("#send")
        window.until("uploading?.sent > 100000")
        window.shot("sending_slow_1280_light")
        os.kill(self.server_pid(), signal.SIGKILL)
        window.until("!$('failed').hidden && !sending")
        window.until("!document.querySelector('main .lost').hidden")
        window.shot("offline_retry_1280_light")
        self.assertEqual((["Retry"], 1), (window.text("#send"), len(window.text(".item"))))
        window.click("#send")  # With no one there it stays.
        window.until("!$('failed').hidden && !sending")
        self.assertEqual(1, len(window.text(".item")))
        time.sleep(5)
        self.dev("web", "url", cwd=self.wt("feat"))
        window.until("document.querySelector('main .lost').hidden")  # By itself.
        window.click("#send")
        window.until("$('tray').hidden")
        [entry] = self.shared(self.wt("feat"))
        self.assertEqual({"log.jsonl", entry["file"]}, {f.name for f in share.iterdir()})
        self.assertEqual(b"A" * 700000, (share / entry["file"]).read_bytes())
        # One whose answer alone was lost is there already: the page looks before it says otherwise.
        window.js(self.LOSE_ANSWER)
        window.js("addFiles([new File(['once'], 'once.txt')])")
        window.click("#send")
        window.until("$('tray').hidden && !sending")
        self.assertEqual(2, len(self.shared(self.wt("feat"))))
        # Where it cannot look either, it says so, and sends it no second time.
        window.js(self.LOSE_ANSWER)
        window.js("real = ask; ask = async () => { throw new Error('cut'); }")
        window.js("addFiles([new File(['twice'], 'twice.txt')])")
        window.click("#send")
        window.until("!$('failed').hidden && !sending")
        window.js("ask = real")
        window.click("#send")
        window.until("$('tray').hidden")
        self.assertEqual(3, len(self.shared(self.wt("feat"))))

    @real_server
    def test_on_a_slow_link_only_what_is_in_view_is_fetched_and_polls_are_small(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        noise = lambda size: png(8, 8, (9, 9, 9)) + os.urandom(size)
        self.share(wt, "huge.png", noise(4 << 20))
        for n in range(16):
            self.share(wt, f"shot{n:02}.png", noise(100_000))
        window = self.window("proj/feat/", width=390, height=844)
        window.slow(200_000)
        window.call("Page.reload")
        window.until("document.querySelectorAll('.card').length === 17")
        in_view = window.js("[...document.querySelectorAll('.card img')].filter(i => i.getBoundingClientRect().top < innerHeight + 100).length")
        window.until(f"[...document.querySelectorAll('.card img')].filter(i => i.naturalWidth).length >= {in_view}", timeout=40)
        time.sleep(2)  # For any more it would fetch.
        fetched = {path for path, _ in window.traffic() if "/files/" in path}
        self.assertTrue(0 < in_view < 16, in_view)
        self.assertEqual(in_view, len(fetched), fetched)
        self.assertFalse(any("huge" in path for path in fetched))
        # Nothing changed, so each poll is a few headers.
        before = len(self.browser.events)
        time.sleep(7)
        polls = [e["params"] for e in self.browser.events[before:] if e["method"] == "Network.responseReceivedExtraInfo"]
        self.assertGreaterEqual(len(polls), 2)
        self.assertEqual({304}, {poll["statusCode"] for poll in polls})
        self.assertLess(max(sum(map(len, [*poll["headers"], *poll["headers"].values()])) for poll in polls), 300)
        # Scrolled to, the rest comes, and what was seen is not fetched twice.
        window.js("document.querySelector('.card:last-child').scrollIntoView()")
        window.until("[...document.querySelectorAll('.card:last-child img')].every(i => i.naturalWidth)")
        window.click(".card:last-child")
        window.click("#close-file")
        time.sleep(3)
        sizes = {}
        for path, size in window.traffic():
            if "/files/" in path:
                sizes.setdefault(path, []).append(size)
        self.assertTrue(all(sum(size > 1000 for size in each) <= 1 for each in sizes.values()), sizes)
        self.no_errors()

    def proxy(self, keeps_host):
        """A reverse proxy to dev that speaks HTTPS; its port. It sends on the Host it was asked for, or dev's address."""
        dev = self.port

        class Proxy(http.server.BaseHTTPRequestHandler):
            def forward(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                headers = {**self.headers, **({} if keeps_host else {"Host": f"127.0.0.1:{dev}"})}
                upstream = http.client.HTTPConnection("127.0.0.1", dev, timeout=20)
                upstream.request(self.command, self.path, body=body or None, headers=headers)
                answer = upstream.getresponse()
                data = answer.read()
                self.send_response(answer.status)
                for name, value in answer.getheaders():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)
                upstream.close()

            do_GET = do_POST = forward

            def log_message(self, *args):
                pass

        self.sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=share.example.test",
                "-keyout", "key.pem", "-out", "cert.pem")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(self.root / "cert.pem", self.root / "key.pem")
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl")
    @real_server
    def test_behind_an_https_proxy_the_page_works_and_copies_images(self):
        self.configure("https://share.example.test")
        self.dev("wt", "open", "feat")
        link = self.share(self.wt("feat"), "plot.png", png(40, 30, (9, 90, 40)))
        for keeps_host in (True, False):
            with self.subTest(keeps_host=keeps_host):
                self.browser.close()
                # The name's own port, 443, leads to the proxy's.
                self.browser = Browser(self.root / f"chromium-{keeps_host}", {**self.env, "PATH": os.environ["PATH"]},
                                       [("share.example.test:443", f"127.0.0.1:{self.proxy(keeps_host)}")])
                self.addCleanup(self.browser.close)
                self.browser.call("Browser.grantPermissions", permissions=["clipboardSanitizedWrite", "clipboardReadWrite"])
                window = Window(self, f"https://share.example.test/proj/feat/#{link}")
                self.assertTrue(window.js("isSecureContext"))
                window.call("Network.enable")
                window.until("document.querySelector('#stage img')?.naturalWidth === 40")
                window.js("[...document.querySelectorAll('.tools .btn')].find(b => b.title === 'Copy image').click()")
                window.until("!$('toast').hidden")
                self.assertEqual(["image/png"], window.js("navigator.clipboard.read().then(items => [...items[0].types])"))
                window.click(".tools .primary")
                window.until("navigator.clipboard.readText().then(text => text.startsWith('.dev/share/'))")
                window.js("addFiles([new File(['hello'], 'hello.txt')])")
                window.click("#send")
                window.until("$('tray').hidden")
                window.click("#show-side")
                window.click("#brand")
                window.until("location.href === 'https://share.example.test/'")
                asked = [e["params"]["request"]["url"] for e in self.browser.events if e["method"] == "Network.requestWillBeSent"]
                self.assertTrue(asked and all(url.startswith(("https://", "data:", "blob:")) for url in asked), asked)
                self.no_errors()
        self.assertEqual(3, len(self.shared(self.wt("feat"))))

    def log_of(self, wt, *entries):
        """wt's log, of (time on one day, name, agent, session, more) each."""
        share = wt / ".dev/share"
        share.mkdir(parents=True, exist_ok=True)
        with open(share / "log.jsonl", "a") as log:
            for clock, name, who, session, more in entries:
                log.write(json.dumps({"time": f"2026-01-01T{clock}+0000", "from": who, "name": name, "size": 1, "note": "",
                                      "file": f"20260101-{clock.replace(':', '')}-{name}",
                                      **({"session": session} if session else {}), **more}) + "\n")
                (share / f"20260101-{clock.replace(':', '')}-{name}").write_text("x")

    def press(self, window, selector):
        """A real click in the middle of what selector finds."""
        x, y = window.until(f"""(() => {{ const r = document.querySelector({json.dumps(selector)})?.getBoundingClientRect();
            return r?.width && [r.x + r.width / 2, r.y + r.height / 2]; }})()""")
        for kind in ("mousePressed", "mouseReleased"):
            window.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    @real_server
    def test_a_poll_whose_drawing_fails_is_not_the_last(self):
        self.dev("wt", "open", "feat")
        window = self.window("proj/feat/")
        window.until("!!document.querySelector('.void')")
        window.js("window.drawn = renderTree; window.failed = 0; window.renderTree = () => { failed++; throw new Error('test'); }; 1")
        window.until("failed >= 2")
        window.js("window.renderTree = drawn; 1")
        self.share(self.wt("feat"), "after.txt", "x")
        window.until("document.querySelectorAll('.card').length === 1")

    @unittest.skipUnless(CDN_HOSTS, "needs the CDN's files, in DEV_TEST_CDN")
    @real_server
    def test_shared_markdown_neither_runs_nor_leads_the_page_away(self):
        self.dev("wt", "open", "feat")
        away = "https://cdn.jsdelivr.net/away"  # A name the browser finds, so that a click that led there would show.
        text = f"""<script>window.pwn = 1</script><img src=x onerror="window.pwn = 1"> [link]({away}) <a id=j href="javascript:pwn=1">j</a>
<img src="data:," width=300 height=60 usemap="#user-content-m"><map name="m"><area shape="default" href="{away}" alt=a aria-label="Next in this set"></map>
<svg width="300" height="60"><a href="{away}"><text x="10" y="50">svg</text></a></svg><math href="{away}"><mi>x</mi></math>
<div aria-label="Next in this set" id="fake"><a href="{away}">fake</a></div> <style>body {{ display: none }}</style>

![a remote image](https://cdn.jsdelivr.net/beacon.png?opened=1)

<img src="data:," srcset="https://cdn.jsdelivr.net/beacon.png?set=1">

```mermaid
graph TD
A["<img src=x onerror=top.pwn=1>"] --> B
click A href "{away}" "t" _top
```

```python
x = 1
```
"""
        first = self.share(self.wt("feat"), "a.md", text)
        self.share(self.wt("feat"), "b.txt", "b")
        window = self.window(f"proj/feat/#{first}")
        window.call("Network.enable")
        # Mermaid draws in a frame of its own first, with an empty sandbox.
        window.until("!!document.querySelector('.md .mermaid iframe:not([sandbox=\"\"])') && !!document.querySelector('.md code.hljs span')")
        self.assertEqual(0, window.js("document.querySelectorAll('.md :is(script, style, map, area, svg, math, [onerror], [style]:not(iframe))').length"))
        self.assertEqual([], window.js("[...document.querySelectorAll('.md [href]')].filter(a => a.target !== '_blank' || a.rel !== 'noopener noreferrer' || !a.href.startsWith('https://')).map(a => a.outerHTML)"))
        self.assertEqual("a remote image", window.js("document.querySelector('.md a[href*=beacon]').textContent"))
        # The diagram is in a frame that can neither run script nor lead the page anywhere.
        self.assertEqual("allow-popups", window.js("document.querySelector('.md .mermaid iframe').getAttribute('sandbox')"))
        self.press(window, ".md img[usemap]")
        # On the diagram's first box, a link that would take the whole page's place.
        x, y = window.js("(() => { const r = document.querySelector('.md .mermaid iframe').getBoundingClientRect(); return [r.x + 50, r.y + 32]; })()")
        for kind in ("mousePressed", "mouseReleased"):
            window.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        time.sleep(0.5)
        self.assertEqual("undefined", window.js("typeof pwn"))
        self.assertTrue(window.js("location.href").endswith(f"/proj/feat/#{first}"))
        # The arrow key goes to the set's next file, not to what the file calls so.
        window.js("document.activeElement.blur()")
        window.key("ArrowRight")
        window.until("document.querySelector('.tools strong')?.innerText === 'b.txt'")
        asked = [e["params"]["request"]["url"] for e in self.browser.events if e["method"] == "Network.requestWillBeSent"]
        self.assertFalse([url for url in asked if "beacon" in url or "away" in url])

    @unittest.skipUnless(CDN_HOSTS, "needs the CDN's files, in DEV_TEST_CDN")
    @real_server
    def test_a_diagram_follows_the_pages_light_and_dark(self):
        self.dev("wt", "open", "feat")
        file = self.share(self.wt("feat"), "a.md", "```mermaid\ngraph TD; A-->B\n```\n")
        window = self.window(f"proj/feat/#{file}")  # The system is light.
        drawn = "document.querySelector('.md .mermaid iframe')?.src"
        light = window.until(drawn)
        window.js("$('theme').click()")
        dark = window.until(f"{drawn} !== {json.dumps(light)} && {drawn}")
        self.assertIn(b"#63d2c3", base64.b64decode(dark.partition("base64,")[2]))
        self.assertNotIn(b"#63d2c3", base64.b64decode(light.partition("base64,")[2]))
        self.no_errors()

    @real_server
    def test_signing_in_goes_on_to_the_address_asked_for_also_by_a_link_from_another_site(self):
        self.dev("wt", "open", "feat")
        file = self.share(self.wt("feat"), "a.txt", "the text")
        self.login("correct horse")
        link = f"{self.url}proj/feat/#{file}"
        window = Window(self, width=390, height=800)
        window.call("Page.navigate", url=link)
        window.until("document.activeElement?.name === 'password'")
        self.assertEqual([], window.fits())
        window.shot("sign-in-phone")
        for password in ("wrong horse", "correct horse"):
            window.js(f"document.querySelector('[name=password]').value = {json.dumps(password)}")
            window.click("button")
            if password == "wrong horse":
                window.until("!!document.getElementById('said').innerText")
        window.until("typeof state !== 'undefined' && !!state && document.body.innerText.includes('the text')")
        self.assertEqual(link, window.js("location.href"))
        # From a page of another site, the machine's address standing for one.
        other = Window(self)
        other.call("Page.navigate", url="data:text/html,<a href='%s'>x</a>" % link.replace("#", "%23"))
        other.click("a")
        other.until("typeof state !== 'undefined' && !!state && document.body.innerText.includes('the text')")
        # An address with nothing at it says so, with a way on.
        other.call("Page.navigate", url=f"{self.url}proj/feat/files/gone.png")
        other.until("!!document.querySelector('a.btn') && !document.querySelector('form')")
        self.assertEqual(self.url + "proj/feat/", other.js("document.querySelector('a.btn').href"))
        # Another password: the open page asks for it.
        self.login("another one")
        window.until("!!document.querySelector('[name=password]')")

    @real_server
    def test_a_log_of_two_thousand_files_is_drawn_at_once(self):
        self.dev("wt", "open", "feat")
        self.log_of(self.wt("feat"), *((f"{n // 3600:02}:{n // 60 % 60:02}:{n % 60:02}", f"plot-{n:04}.txt", "claude", f"aaaaaaaa-{n % 5}", {}) for n in range(0, 80000, 40)))
        window = self.window()
        window.call("Performance.enable", timeDomain="threadTicks")  # Of the processor, which other tests leave alone.
        spent = lambda: next(m["value"] for m in window.call("Performance.getMetrics")["metrics"] if m["name"] == "TaskDuration")
        before = spent()
        window.click('#tree a[href$="/proj/feat/"]')
        window.until("document.querySelectorAll('.card').length === 2000")
        window.js("document.querySelector('.card').click()")
        window.until("!!$('reader')")
        time.sleep(0.5)
        self.assertLess(spent() - before, 4)

    @real_server
    def test_a_sender_is_named_only_by_what_is_known_of_it(self):
        self.dev("wt", "open", "feat")
        self.fake_program("opencode", "proj/feat", "OC | Write the release notes")
        here = {"pane": "1.0"}
        self.log_of(self.wt("feat"), ("01:00:00", "a.txt", "opencode", "4242", here), ("02:00:00", "b.txt", "opencode", "4343", here),
                    ("03:00:00", "c.txt", "opencode", "", here), ("04:00:00", "d.txt", "codex", "019b3c50-aaaa", {}), ("05:00:00", "e.txt", "me", "", {}),
                    ("06:00:00", "f.txt", "codex", "019b3c50-bbbb", {"agent": "f" * 16, "by": "proj-codex-its-last\nname"}),  # Anything can write the log.
                    ("07:00:00", "g.txt", "claude", "77", {"agent": "e" * 16}))
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.set').length === 7 && !!document.querySelector('.who')")
        window.until("document.querySelectorAll('.set h2 .cut')[4].innerText === 'Write the release notes'")  # Told no session.
        self.assertEqual(["Claude", "its-last name", "you", "Codex", "Write the release notes", "opencode, session B", "opencode, session A"], window.text(".set h2 .cut"))
        self.assertEqual("opencode, session B, session 4343, tmux pane 1.0", window.js("document.querySelectorAll('.set h2 .cut')[5].title"))

    @real_server
    def test_who_sent_a_file_follows_the_names_and_leaves_what_is_open_as_it_is(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "long.txt").write_text("line\n" * 300)
        agent = self.start_agent(self.pane_of("proj/feat"))
        say = lambda text: self.sh("herdr-core", "send", agent, text, env=self.hc_env())
        say(f"run {sys.executable} {self.program} web share long.txt")
        self.wait_for(lambda: (wt / ".dev/ran_0.txt").exists(), "the file")
        for n in range(30):  # Of a Codex that no name tells, so many that the list is scrolled.
            self.dev("web", "share", "long.txt", "--from", "codex", "--session", f"0000000{n:02}", cwd=wt)
        own = self.shared(wt)[0]["file"]
        opened, listed = self.window(f"proj/feat/#{own}"), self.window("proj/feat/")
        opened.until("!!document.querySelector('#stage .doc') && document.querySelector('.by .from').textContent === 'feat1'")
        listed.until("document.querySelectorAll('.from').length === 31")
        opened.js("window.held = $('stage').firstChild; $('stage').scrollTop = 700; $('close-file').focus()")
        listed.js("window.held = document.querySelector('.card'); $('view').scrollTop = 500")
        held = lambda: [opened.js("held.isConnected && $('stage').scrollTop === 700 && document.activeElement === $('close-file')"),
                        listed.js("held.isConnected && $('view').scrollTop === 500")]
        last = "[...document.querySelectorAll('.from')].at(-1).textContent"
        time.sleep(3)
        listed.js("window.asked = 0; window.every = document.querySelectorAll.bind(document); document.querySelectorAll = (s) => { asked += s === '[data-from]'; return every(s); }")
        time.sleep(5)
        self.assertEqual(0, listed.js("asked"))  # Nothing is new, so there is nothing to paint.
        self.assertEqual([True, True], held())
        say("title Fix the login")
        for window in (opened, listed):
            window.until(last + " === 'fix-the-login'")
        self.write(".codex/session_index.jsonl", {"id": "000000029", "thread_name": "Named later"})
        listed.until("document.querySelector('.from').textContent === 'Named later'")
        say("title Sort the parser")
        opened.until(last + " === 'sort-the-parser'")
        self.sh("herdr-core", "kill", agent, env=self.hc_env(), check=False)  # Ended, it is called the same.
        opened.js("window.seen = new Set(); setInterval(() => seen.add(document.querySelector('.by .from').textContent), 20)")
        opened.until("current().agents.length === 0")
        time.sleep(3)
        self.assertEqual(["sort-the-parser"], opened.js("[...seen]"))
        self.assertEqual("sort-the-parser", listed.js(last))
        self.assertEqual([True, True], held())
        self.no_errors()

    @real_server
    def test_a_file_shows_the_agent_it_is_for_by_the_name_it_has_now(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        agent = self.start_agent(self.pane_of("proj/feat"))
        own = self.hc_live()[0]["labels"]["dev.id"]
        self.log_of(self.wt("feat"), ("00:59:00", "d.txt", "claude", "", {"agent": own, "by": "x"}),
                    ("01:00:00", "a.txt", "me", "", {"to": own, "to_name": "proj-claude-before"}),
                    ("01:01:00", "b.txt", "me", "", {}), ("01:02:00", "c.txt", "me", "", {"to": "e" * 16, "to_name": "proj-codex-old\nwork"}))
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.set').length === 4")  # Those for one agent are not among those for all.
        window.until("document.querySelectorAll('.set h2')[2].innerText.replace(/\\s+/g, ' ').includes('feat 1')")
        self.assertIn("old work", window.js("document.querySelectorAll('.set h2')[0].innerText.replace(/\\s+/g, ' ')"))
        self.assertNotIn("for", window.js("document.querySelectorAll('.set h2')[1].innerText.replace(/\\s+/g, ' ')"))
        self.sh("herdr-core", "send", agent, "title Fix the login of the old web console", env=self.hc_env())
        window.until("document.querySelectorAll('.set h2')[2].innerText.replace(/\\s+/g, ' ').includes('fix-the-login-of-the')")
        window.click(".card")
        window.until("document.querySelector('.by')?.innerText.replace(/\\s+/g, ' ').includes('old work')")
        window.click("#close-file")
        self.dev("wt", "open", "other")  # For which the pages are served on.
        self.dev("wt", "close", "-f", "feat")  # Also once it ended it is found by its title, of which its name has the first words.
        window.until("!state.repos[0].worktrees.some(w => w.agents.length)")
        window.click("#open-sift")
        window.js("$('sought').value = 'web console'; $('sought').dispatchEvent(new Event('input'))")
        window.until("[...document.querySelectorAll('.card')].filter(c => c.checkVisibility()).map(c => c.querySelector('strong').innerText).sort().join() === 'a.txt,d.txt'")
        self.no_errors()

    @real_server
    def test_all_files_leaves_a_page_whatever_its_links_did(self):
        self.dev("wt", "open", "feat")
        self.share(self.wt("feat"), "toc.html", "<body>hi<script>setTimeout(() => { for (let n = 0; n < 5; n++) location.hash = 'x' + n; document.title = 'done'; }, 300)</script>")
        window = self.window("proj/feat/")
        window.click(".card")
        window.until("!!document.querySelector('#stage iframe')")
        time.sleep(1)
        window.click("#close-file")
        self.assertTrue(window.js("!location.hash && !$('reader') && !!$('feed')"))
        time.sleep(0.5)
        self.assertTrue(window.js("!location.hash && !$('reader') && !!$('feed')"))

    @real_server
    def test_sets_are_by_sender_and_copies_by_the_name_shared(self):
        self.dev("wt", "open", "feat")
        one, two = "aaaaaaaa-1", "bbbbbbbb-1"
        self.log_of(self.wt("feat"), *((clock, name, "claude", session, {}) for clock, name, session in (
            ("10:00:00", "a.txt", one), ("10:00:10", "b.txt", two), ("10:00:20", "c.txt", one), ("10:00:30", "d.txt", two),
            ("12:00:00", "late.txt", one), ("09:00:00", "back.txt", one), ("09:00:10", "x-1.csv", two), ("09:00:10", "x.csv", two))))
        self.share(self.wt("feat"), "y.csv", "1", "--from", "me")
        self.share(self.wt("feat"), "y.csv", "2", "--from", "me")  # Of the same second or not.
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.card').length === 10")
        self.assertEqual([["y.csv", "y.csv"], ["x-1.csv", "x.csv"], ["back.txt"], ["late.txt"], ["b.txt", "d.txt"], ["a.txt", "c.txt"]],
                         window.js("[...document.querySelectorAll('.set')].map(s => [...s.querySelectorAll('strong')].map(e => e.innerText))"))
        self.assertEqual([False, True], window.js("[...document.querySelectorAll('.card .pill')].map(e => e.classList.contains('plain'))"))

    @real_server
    def test_the_focus_and_a_snippet_outlast_redraws_and_odd_addresses_say_so(self):
        self.dev("wt", "open", "feat")
        files = [self.share(self.wt("feat"), f"{n}.txt", "x") for n in range(3)]
        window = self.window("proj/feat/")
        window.until("document.querySelectorAll('.card').length === 3")
        focused = "document.activeElement.dataset.file || document.activeElement.id"
        window.js(f"document.querySelector('[data-file=\"{files[1]}\"]').focus()")
        self.share(self.wt("feat"), "new.txt", "x")
        window.until("document.querySelectorAll('.card').length === 4")
        self.assertEqual(files[1], window.js(focused))
        window.js("document.activeElement.click()")
        window.until("!!$('reader')")
        self.assertEqual("close-file", window.js(focused))
        window.key("Escape")
        window.until("!!$('feed')")
        self.assertEqual(files[1], window.js(focused))
        # The snippet editor closed by mistake has the text still, and an attached one is not offered again.
        window.click("#open-tray")
        window.click("#snip")
        window.js("$('sbody').value = 'long typed text'; $('sname').value = 'n.txt'; 1")
        window.click("#scancel")
        window.until("!$('snippet').open")
        time.sleep(0.2)
        window.click("#snip")
        window.until("$('snippet').open")
        self.assertEqual(["n.txt", "long typed text"], window.js("[$('sname').value, $('sbody').value]"))
        window.click("#ssave")
        window.until("document.querySelector('.item .edit')?.innerText === 'n.txt'")
        time.sleep(0.2)
        window.click("#snip")
        window.until("$('snippet').open")
        self.assertEqual("", window.js("$('sbody').value"))
        other = self.window("%/")
        self.assertTrue(other.sees(".void .btn"))
        # A link to a file that is not there says so above the others; one to a file newer than the list opens it.
        window = self.window("proj/feat/#gone.txt")
        window.until("!!document.querySelector('#view > .band') && document.querySelectorAll('.card').length === 4")
        late = self.share(self.wt("feat"), "late.txt", "x")
        window.js(f"location.hash = {json.dumps(late)}")
        window.until("!!$('reader')")
        self.no_errors()

    @real_server
    def test_a_phone_says_on_the_list_too_that_the_server_is_gone(self):
        self.dev("wt", "open", "feat")
        window = self.window(width=390, height=700)
        self.assertFalse(window.sees("#side .lost"))
        self.stop_server()
        window.until("document.querySelector('#side .lost').checkVisibility()")

    @real_server
    def test_the_header_stays_low_with_many_agents(self):
        self.dev("wt", "open", "feat")
        for n, name in enumerate(("codex", "codex-b", "cursor-agent", "agy", "opencode", "grok", "codex-c")):
            self.fake_program(name, "proj/feat", f"A task with a rather long name, number {n}")
            if n < 4:  # A name is cut only where its row has no room left.
                for width in (1000, 1280, 1920):
                    window = self.window("proj/feat/", width=width)
                    window.click("#show-side")
                    window.until(f"document.querySelectorAll('.who').length === {n + 1}")
                    self.assertEqual([], window.js("""(() => { const all = [...document.querySelectorAll('#about .who')], end = $('about').getBoundingClientRect().right;
                        return all.filter(e => { const cut = e.querySelector('.cut'), row = all.filter(o => o.offsetTop === e.offsetTop);
                          return cut.scrollWidth > cut.clientWidth && end - Math.max(...row.map(o => o.getBoundingClientRect().right)) > 2; }).map(e => e.innerText); })()"""), (n, width))
                    self.assertLessEqual(window.js("$('about').getBoundingClientRect().height"), 45, (n, width))
                    window.shot(f"room_{n + 1}_agents_{width}")
            if n in (3, 6):
                for width in (390, 900, 1280):
                    window = self.window("proj/feat/", width=width)
                    window.until(f"document.querySelectorAll('.who').length === {n + 1}")
                    self.assertLessEqual(window.js("$('about').getBoundingClientRect().height"), 45, (n, width))
                    self.assertEqual([], window.fits())
                    window.shot(f"header_{n + 1}_agents_{width}")
                    # With a button to copy each one's name.
                    height = window.js("""(() => { current().agents.forEach((a, i) => { a.name = a.ref = 'dev-codex-' + i; a.short = 'a-task-with-a-long-name'; });
                        renderHead(here(), current()); return $('about').getBoundingClientRect().height; })()""")
                    self.assertEqual(n + 1, window.js("[...document.querySelectorAll('#about .copy-name')].filter(e => e.checkVisibility()).length"))
                    self.assertLessEqual(height, 70 if (n, width) == (6, 390) else 45, (n, width))
                    self.assertEqual([], window.fits())
                    window.shot(f"header_{n + 1}_named_agents_{width}")

    @real_server
    def test_an_agents_name_is_copied_from_the_header_and_the_sidebar(self):
        self.agent_setup()
        self.dev("wt", "open", "one")
        self.dev("wt", "open", "two")
        self.start_agent(self.pane_of("proj/one"))
        self.start_agent(self.pane_of("proj/two"))
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/two"), "title Move the gauge connector to the left side", "Enter")
        self.fake_program("codex", "proj/two", "Outside herdr-core")
        name = "proj-claude-move-the-gauge-connector-to"
        window = self.window("proj/two/")
        self.addCleanup(self.no_errors)
        # The one outside herdr-core has no name, so no button.
        window.until(f"document.querySelector('#about .copy-name')?.title.includes('{name}') && document.querySelectorAll('#about .who').length === 2")
        self.assertEqual(1, window.js("document.querySelectorAll('#about .copy-name').length"))
        self.started_by("dev-claude-2", "dev-claude-1")
        window.until("$('about').innerText.includes('started by proj-claude-one-1')")
        window.until("document.querySelector('#tree a[href$=\"/proj/two/\"] .named .cut').title.endsWith('started by proj-claude-one-1')")
        window.js("document.addEventListener('copy', () => { window.copied = document.activeElement.value; })")
        copies = lambda: window.js("[window.copied, $('toast').innerText, window.copied = '', location.pathname + location.hash].filter(x => x !== '')")
        window.click("#about .copy-name")
        window.until("$('toast').checkVisibility()")
        self.assertEqual([name, "Name copied", "/proj/two/"], copies())
        # In the sidebar it takes no room until its agent is pointed at or it has the focus, and does not follow the row's link.
        window.click("#show-side")
        two, one = ('#tree a[href$="/proj/%s/"] ' % which for which in ("two", "one"))
        width = lambda of: window.js(f"document.querySelector({json.dumps(of + '.copy-name')}).getBoundingClientRect().width")
        height = lambda: window.js(f"document.querySelector({json.dumps(two)}).getBoundingClientRect().height")
        before = height()
        self.assertEqual([0, 0], [width(two), width(one)])
        for row, copied in ((two + ".agent", name), (one + ".agent", "proj-claude-one-1")):
            x, y = window.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])(document.querySelector({json.dumps(row)}).getBoundingClientRect())")
            window.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
            window.until(f"document.querySelector({json.dumps(row + ' .copy-name')}).getBoundingClientRect().width > 15")
            x, y = window.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])(document.querySelector({json.dumps(row + ' .copy-name')}).getBoundingClientRect())")
            for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                window.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, **({"button": "left", "clickCount": 1} if kind != "mouseMoved" else {}))
            self.assertEqual([copied, "Name copied", "/proj/two/"], copies())
        self.assertEqual(before, height())
        window.shot("sidebar_copy_name")
        window.call("Input.dispatchMouseEvent", type="mouseMoved", x=800, y=600)
        self.assertEqual(0, width(two))
        window.js(f"document.querySelector({json.dumps(two + '.copy-name')}).focus({{ focusVisible: true }})")
        self.assertGreater(width(two), 15)
        # The tree drawn again leaves the focus in the header.
        window.js("(() => { document.querySelector('#about .copy-name').focus(); treeKey = ''; route(); })()")
        self.assertTrue(window.js("$('about').contains(document.activeElement) && document.activeElement.className === 'copy-name'"))
        # On a phone, and with so many agents that the header shows logos alone.
        for n in range(4):
            self.fake_program(f"codex-{n}", "proj/two", f"Task {n}")
        phone = self.window("proj/two/", width=390)
        phone.until("document.querySelectorAll('#about .who').length === 6")
        self.assertTrue(phone.sees("#about .copy-name"))
        self.assertGreater(phone.js("document.querySelector('#about .copy-name').getBoundingClientRect().width"), 30)
        # While herdr-core gives no answer the agents stay, with a word on it.
        self.silence_hc()
        window.until("document.querySelector('main .lost').checkVisibility() && document.querySelector('main .lost').textContent.includes('as last seen')")
        self.assertTrue(window.sees("#tree .agent"))
        self.assertEqual([], phone.fits())
        phone.shot("header_copy_name_phone")

    @real_server
    def test_a_shared_page_reaches_neither_dev_nor_the_page_around_it(self):
        self.dev("wt", "open", "feat")
        hostile = """<script>(async () => {
          const got = {}, tries = {
            parent: () => parent.document.title, top: () => { if (top === self) return 'alone'; top.location = 'about:blank'; return 'went'; },
            cookie: () => document.cookie, storage: () => localStorage.length,
            state: async () => (await fetch('/state')).status, absolute: async () => (await fetch('%sstate')).status,
            upload: async () => (await fetch('%sproj/feat/upload?name=evil', { method: 'POST', body: 'x', mode: 'no-cors' })).type,
            socket: () => new Promise((ok, no) => { const s = new WebSocket('%s'.replace('http', 'ws')); s.onopen = () => ok('open'); s.onerror = no; }),
            image: () => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok('loaded'); i.onerror = no; i.src = '%sstate'; }),
            form: () => { const f = document.createElement('form'); f.method = 'POST'; f.action = '%sproj/feat/upload?name=evil'; document.body.append(f); f.submit(); return 'submitted'; } };
          for (const k in tries) { try { got[k] = await tries[k](); } catch (e) { got[k] = 'refused'; } }
          document.title = JSON.stringify({ origin: self.origin, ...got }); parent.postMessage(document.title, '*');
        })();</script><body>hello""" % ((self.url,) * 5)
        kept = self.share(self.wt("feat"), "evil.html", hostile)
        window = self.window("proj/feat/")
        window.js("window.said = null; addEventListener('message', e => { said = e.data; })")
        window.click(".card")
        framed = json.loads(window.until("said"))
        opened = Window(self)  # Its address opened by itself.
        opened.call("Page.navigate", url=f"{self.url}proj/feat/files/{kept}")
        alone = json.loads(opened.until("document.title.startsWith('{') && document.title"))
        for got in (framed, alone):
            self.assertEqual("null", got["origin"])
            for what in ("cookie", "storage", "state", "absolute", "upload", "socket", "image"):
                self.assertEqual("refused", got[what], (what, got))
        self.assertEqual(("refused", "refused"), (framed["parent"], framed["top"]))
        time.sleep(1)
        self.assertEqual(1, len(self.shared(self.wt("feat"))))
        self.assertTrue(window.js("document.title").startswith("proj/feat"))

    @real_server
    def test_a_repository_with_nothing_open_is_folded_away_with_its_files(self):
        self.sh("git", "clone", "-q", "origin.git", "other")
        for name, cwd in (("feat", self.main), ("old", self.root / "other")):
            self.dev("wt", "open", name, cwd=cwd)
        old = self.home / ".local/share/dev-cli/worktrees/other/old"
        self.share(self.wt("feat"), "new.txt", "new")
        self.share(old, "old.txt", "old")
        window = self.window()
        window.until("document.querySelectorAll('#tree .repo').length === 2")
        self.dev("wt", "close", "old", cwd=self.root / "other")
        for name in [s[3:] for s in self.sessions() if s[3:] == "other"]:
            self.dev("wt", "close", "main", cwd=self.root / "other")
        window.until("document.querySelectorAll('#tree .repo').length === 1")
        self.assertEqual(["proj"], window.text("#tree .repo .cut"))
        window.click("#tree > div:last-child > .more")
        self.assertEqual(["proj", "other"], window.text("#tree .repo .cut"))
        window.click('#tree a[href$="/other/old/"]')
        window.until("document.querySelectorAll('.card').length === 1")
        window.click("#tree > div > .more[data-key='closed ']")
        self.assertEqual(["proj"], window.text("#tree .repo .cut"))
        self.assertEqual([], window.fits())
        self.no_errors()

    def my_terminal(self, name, size):
        """A terminal of (columns, rows) of your own on the session name, beside the browser's."""
        primary, tty = os.openpty()
        fcntl.ioctl(tty, termios.TIOCSWINSZ, struct.pack("HHHH", size[1], size[0], 0, 0))
        client = subprocess.Popen(["tmux", "attach", "-t", f"={self.full(name)}"], env=self.env, stdin=tty, stdout=tty, stderr=tty, start_new_session=True)
        os.close(tty)

        def drain():
            with contextlib.suppress(OSError):
                while os.read(primary, 1 << 16):
                    pass

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        self.addCleanup(os.close, primary)
        self.addCleanup(reader.join)
        self.addCleanup(client.wait)
        self.addCleanup(client.kill)
        self.wait_for(lambda: self.clients(name), "the terminal")

    def clients(self, name, form="#{window_index}"):
        """form of each client on the windows of the session name, by whether it is a browser's."""
        full, found = self.full(name), {}
        for line in self.sh("tmux", "list-clients", "-F", "#{session_name}\t#{session_group_list}\t" + form, check=False).stdout.splitlines():
            session, group, said = line.split("\t")
            if full and full in (session, *group.split(",")):
                found[session != full] = said
        return found

    ROWS = "document.querySelector('.xterm-rows')?.innerText.replaceAll('\\u00a0', ' ')"

    def typed(self, window, text):
        for i, line in enumerate(text.split("\r")):
            if i:
                for kind in ("keyDown", "keyUp"):
                    window.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
            if line:
                window.call("Input.insertText", text=line)

    @real_server
    def test_the_terminal_types_goes_to_an_agent_and_leaves_your_own_terminal_alone(self):
        self.agent_setup()
        self.dev("wt", "open", "one")
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/one')}:", "-c", str(self.wt("one"))).stdout.strip()
        self.start_agent(pane)
        self.my_terminal("proj/one", (150, 45))
        window = self.window()
        window.click('#tree a[href$="/proj/one/"]')
        window.click("#to-term")
        window.until(f"{self.ROWS}?.includes('$')")
        self.typed(window, "echo sum-$((40+2))\r")
        window.until(f"{self.ROWS}.includes('sum-42')")
        # The size stays your terminal's until the page asks for it.
        window.until("$('fit').checkVisibility()")
        self.assertEqual({False: "150"}, {k: v for k, v in self.clients("proj/one", "#{window_width}").items() if not k})
        window.click("#fit")
        self.wait_for(lambda: self.clients("proj/one", "#{window_width}")[False] != "150", "the browser's size")
        window.click("#fit")
        # An agent in the sidebar leads to its window, in this terminal alone.
        self.assertEqual({False: "0", True: "0"}, self.clients("proj/one"))
        window.click('#tree a[href$="/proj/one/#/terminal/1.0"] .logo')
        self.wait_for(lambda: self.clients("proj/one") == {False: "0", True: "1"}, "the agent's window")
        self.typed(window, "hello\r")
        window.until(f"{self.ROWS}.includes('got: hello')")
        self.assertEqual([], window.fits())
        window.click("#to-files")
        window.until("!$('term')")
        window.click('#tree a[href$="/proj/one/"] .said')
        window.until("!!$('term') && location.hash.endsWith('1.0')")
        # dev in a pane a browser is on too still knows its session.
        window.reload()
        self.wait_for(lambda: self.clients("proj/one").get(True) == "1", "the same window after a reload")
        window.click("#to-files")
        self.wait_for(lambda: True not in self.clients("proj/one"), "the browser's terminal to end")
        window.click("#to-term")
        self.wait_for(lambda: True in self.clients("proj/one"), "the terminal again")
        self.typed(window, f"cd {self.wt('one')}; PATH={self.root / 'bin'}:$PATH {sys.executable} {self.program} web url\r")
        window.until(f"{self.ROWS}.includes('/proj/one/')")
        # Closing ends the browser's session too, and with it every window.
        self.dev("wt", "close", "-f", "one")
        window.until("!$('shut').hidden && !$('term')")
        self.assertFalse([s for s in self.sessions() if s.startswith("web-")])
        self.no_errors()

    @real_server
    def test_a_file_pasted_in_the_terminal_is_shared_and_its_path_typed(self):
        self.dev("wt", "open", "one")
        window = self.window("proj/one/#/terminal")
        window.until(f"{self.ROWS}?.includes('$')")
        paste = """(() => { const d = new DataTransfer(); for (const [n, b, t] of %s) d.items.add(new File([b], n, { type: t })); if (%s) d.setData('text/plain', %s);
          document.querySelector('.xterm-helper-textarea').dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true })); })()"""
        window.js(paste % ("[]", "true", "'echo text-pasted'"))
        window.until(f"{self.ROWS}.includes('echo text-pasted')")
        self.typed(window, "\r")
        window.js(paste % ("[['image.png', 'x', 'image/png']]", "false", "''"))
        window.until(f"{self.ROWS}.replace(/\\n/g, '').includes('-image.png')")
        window.js(paste % ("[['cells.png', 'x', 'image/png']]", "true", "'a b'"))  # A spreadsheet's, with their picture.
        window.until(f"{self.ROWS}.includes('a b')")
        self.assertEqual(["image.png"], [e["file"][16:] for e in self.shared(self.wt("one"))])
        # One that arrived, its answer lost, is there all the same.
        window.js(self.LOSE_ANSWER)
        window.js(paste % ("[['lost.png', 'x', 'image/png']]", "false", "''"))
        window.until(f"{self.ROWS}.replace(/\\n/g, '').includes('-lost.png')")
        # One that did not waits in the tray with the reason.
        window.js("{ const send = XMLHttpRequest.prototype.send; XMLHttpRequest.prototype.send = function () { XMLHttpRequest.prototype.send = send; this.onerror(); }; }")
        window.js(paste % ("[['late.png', 'x', 'image/png']]", "false", "''"))
        window.until("!$('failed').hidden && !$('tray').hidden")
        window.click("#send")
        window.until("$('tray').hidden")
        self.assertEqual(["image.png", "lost.png", "late.png"], [e["file"][16:] for e in self.shared(self.wt("one"))])
        self.no_errors()

    @real_server
    def test_on_a_phone_the_terminal_has_the_keys_its_keyboard_lacks(self):
        self.dev("wt", "open", "one")
        window = self.window("proj/one/#/terminal", width=390, height=700)
        window.until(f"{self.ROWS}?.includes('$')")
        self.assertTrue(window.sees("#keys"))
        self.assertNotEqual("TEXTAREA", window.js("document.activeElement.tagName"))
        window.js("document.querySelector('.xterm-helper-textarea').focus()")
        self.typed(window, "sleep 300\r")
        self.wait_for(lambda: "sleep" in self.sh("tmux", "list-panes", "-a", "-F", "#{pane_current_command}").stdout, "sleep")
        window.click("#keys [title^=Control]")
        self.typed(window, "c")
        self.wait_for(lambda: "sleep" not in self.sh("tmux", "list-panes", "-a", "-F", "#{pane_current_command}").stdout, "Ctrl-C")
        self.typed(window, "echo one-more\r")
        window.until(f"{self.ROWS}.includes('one-more')")
        self.typed(window, "\r" * 60)
        window.click("#keys [title=Up]")
        self.assertEqual([], window.fits())
        window.shot("terminal_390")
        # A finger scrolls back.
        for kind, y in (("touchStart", 200), *(("touchMove", 200 + 20 * n) for n in range(1, 12)), ("touchEnd", None)):
            window.call("Input.dispatchTouchEvent", type=kind, touchPoints=[{"x": 180, "y": y}] if y else [])
        self.wait_for(lambda: "1" in self.sh("tmux", "list-panes", "-a", "-F", "#{pane_in_mode}").stdout, "tmux to scroll")
        self.no_errors()

    @real_server
    def test_a_terminal_that_ends_opens_again_and_one_cut_off_does_by_itself(self):
        self.dev("wt", "open", "one")
        window = self.window("proj/one/#/terminal")
        self.wait_for(lambda: True in self.clients("proj/one"), "the terminal")
        self.sh("tmux", "detach-client", "-s", next(s for s in self.sessions() if s.startswith("web-")))
        window.click(".say button")
        self.wait_for(lambda: True in self.clients("proj/one"), "the terminal again")
        self.stop_server()
        window.until("document.querySelector('.say')?.checkVisibility()")
        self.dev("wt", "open", "two")
        window.until("!document.querySelector('.say')?.checkVisibility()")
        self.typed(window, "echo back-$((1+1))\r")
        window.until(f"{self.ROWS}.includes('back-2')")

    @real_server
    def test_the_search_finds_worktrees_closed_ones_too(self):
        for name in ("rev3_layout", "rev2", "thermal"):
            self.dev("wt", "open", name)
        self.dev("wt", "close", "rev2")
        window = self.window()
        window.key("/")
        self.assertEqual("search", window.js("document.activeElement.id"))
        for text, names in (("rev", ["rev2", "rev3_layout"]), ("PROJ  therm", ["thermal"]), ("proj", ["main", "rev2", "rev3_layout", "thermal"]), ("zzz", [])):
            window.js(f"$('search').value = {json.dumps(text)}; $('search').dispatchEvent(new Event('input'))")
            self.assertEqual(names, sorted(window.text("#tree .name")), text)
        self.assertTrue(window.sees("#tree .none"))
        window.key("Escape")
        self.assertEqual(["rev3_layout", "thermal"], sorted(window.text("#tree .name")))
        window.key("/")
        window.call("Input.insertText", text="rev2")
        window.key("Enter")
        window.until("document.title.startsWith('proj/rev2')")
        self.assertEqual("", window.js("$('search').value"))
        self.assertEqual(["rev2"], window.text("#tree a[aria-current] .name"))
        self.assertEqual([], window.fits())
        self.no_errors()

    @real_server
    def test_another_web_site_can_neither_send_nor_read_nor_frame(self):
        self.dev("wt", "open", "feat")
        site = self.root / "site"
        site.mkdir()
        (site / "index.html").write_text("<title>other</title>")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = subprocess.Popen(["python3", "-m", "http.server", str(port), "-d", str(site)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        other = Window(self)
        self.wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", port)) == 0, "the other site")
        other.call("Page.navigate", url=f"http://localhost:{port}/")
        other.until("document.title === 'other'")
        got = other.js("""(async () => { const out = {}, dev = '%s';
          out.read = await fetch(dev + 'state').then(r => r.status, () => 'refused');
          await fetch(dev + 'proj/feat/upload?name=evil', { method: 'POST', body: 'x', mode: 'no-cors' }).catch(() => 0);
          const f = document.createElement('iframe'); f.name = 'f'; document.body.append(f);
          const form = Object.assign(document.createElement('form'), { method: 'POST', enctype: 'text/plain', target: 'f', action: dev + 'proj/feat/upload?name=evil' });
          document.body.append(form); form.submit();
          const g = document.createElement('iframe'); const loaded = new Promise(r => { g.onload = r; }); g.src = dev; document.body.append(g); await loaded;
          await new Promise(r => setTimeout(r, 1500)); return out; })()""" % self.url)
        self.assertEqual("refused", got["read"])
        self.assertFalse((self.wt("feat") / ".dev/share/log.jsonl").exists())
        said = [e["params"]["entry"]["text"] for e in self.browser.events if e["method"] == "Log.entryAdded"]
        self.assertTrue(any("frame" in text.lower() and "X-Frame-Options" in text or "frame-ancestors" in text for text in said), said)

    @real_server
    def test_the_page_fits_a_phone_a_tablet_and_a_desktop_in_light_and_dark(self):
        self.agent_setup()
        for name in ("checkout_flow", "search_index", "old_idea"):
            self.dev("wt", "open", name)
        self.start_agent(self.pane_of("proj/checkout_flow"))
        self.fake_program("codex", "proj/search_index", "\u280b Compare the ranking functions")
        self.fake_program("cursor-agent", "proj/search_index", "Write the index tests for the long queries")
        self.fake_program("agy", "proj/search_index", "")
        self.fake_program("opencode", "proj/search_index", "OC | Trim the tokenizer")
        self.fake_program("grok", "proj/search_index", "")
        wt = self.wt("search_index")
        for name, data, note in (("recall.png", png(900, 560, (40, 70, 110)), "Recall per query length"), ("ranking.csv", "query,before,after\nshort,0.71,0.78\nlong,0.52,0.69\n", ""),
                                 ("recall.png", png(900, 560, (47, 93, 58)), "After the fix for long queries"), ("report.html", "<h1>Ranking report</h1><p>Two functions compared.</p>", "")):
            self.share(wt, name, data, *(["-m", note] if note else []), "--from", "codex", "--session", "aaaaaaaa-1")
        self.dev("wt", "close", "old_idea")
        first = self.shared(wt)[0]["file"]
        for width, height in ((390, 844), (900, 1000), (1280, 800)):
            for dark in (False, True):
                window = self.window(width=width, height=height, dark=dark)
                tag = f"{width}_{'dark' if dark else 'light'}"
                window.until("document.querySelectorAll('.wt > .agent').length >= 5")
                self.assertEqual(width > 700, window.sees("main"))
                views = [("overview", None), ("shared", '#tree a[href$="/proj/search_index/"]')]
                for view, click in views:
                    if click:
                        window.click(click)
                        window.until("document.querySelectorAll('.card').length === 4")
                        # Two of a name, even from the same second.
                        self.assertEqual(2, window.text(".card strong").count("recall.png"))
                        self.assertEqual(2, len(window.text(".card .pill")))
                    self.assertEqual([], window.fits(), (tag, view))
                    window.shot(f"{view}_{tag}")
                self.assertEqual(width > 700, window.sees("#side"))
                window.click(f'[data-file="{first}"]')
                window.until("document.querySelector('#stage img')?.naturalWidth")
                self.assertEqual([], window.fits(), (tag, "file"))
                window.shot(f"file_{tag}")
                window.js("addFiles([new File(['x'], 'screenshot.png'), new File(['# plan'], 'plan.md')])")
                window.shot(f"send_{tag}")
                self.assertEqual([], window.fits(), (tag, "send"))
                if width < 700:
                    small = window.js("""[...document.querySelectorAll('button, a')].filter(e => e.checkVisibility() && e.getBoundingClientRect().height < 40 && !e.closest('.band')).map(e => e.outerHTML.slice(0, 90))""")
                    self.assertEqual([], small)
                    window.js("$('tray').hidden = true")
                    window.click("#back")
                    self.assertTrue(window.sees("#side"))
                    self.assertFalse(window.sees("main"))
                alone = self.window("proj/search_index/", width=width, height=height, dark=dark)
                alone.until("document.querySelectorAll('.card').length === 4")
                self.assertFalse(alone.sees("#side"))
                self.assertEqual(width > 700, alone.sees("#show-side"))
                self.assertEqual([], alone.fits(), (tag, "alone"))
                alone.shot(f"alone_{tag}")
        self.no_errors()


if __name__ == "__main__":
    unittest.main()
