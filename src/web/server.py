"""The server of dev's page: one per machine, its requests, and handing over to a newer release's."""

import base64
import contextlib
import fcntl
import functools
import gzip
import hashlib
import hmac
import html
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from common.agents import HcBarred, hc_agents, hc_stop
from common.login import (
    YEAR, approve, approved, device_ticket, matches, stored, ticket, upload_key, valid, valid_device,
)
from common.runtime import CONFIG, ENTRY, HERE, LINK, RELEASES, SHARE, WEB, Fail, tmux
from common.sessions import clients_of, dev_sessions, plain
from common.sharing import configured_sites, safe_name, share_config, share_file, site, terminal_on
from common.tree import Tree
from web.tailnet import Tailnet, tailnet_address
from web.terminal import Terminal

# dev in the browser: the worktrees with their agents, and the files that pass between them and you.

MAX_UPLOAD = 1 << 30
COOKIE = "dev_login"
POLL = 3  # seconds between the server's looks for an open dev session
CDNS = "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com"
# Script runs in the page only with the nonce of its own answer, so nothing a shared file brings along can; and no
# other page can frame it and have you click on it unseen.
PAGE_CSP = ("default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline' https://cdnjs.cloudflare.com "
            "https://cdn.jsdelivr.net; img-src 'self' data: blob:; media-src 'self'; frame-src 'self' data:; "
            "connect-src 'self'; form-action 'none'; "
            "base-uri 'none'; frame-ancestors 'none'")
HTML_CSP = (f"sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' {CDNS}; "
            f"style-src 'unsafe-inline' {CDNS} https://fonts.googleapis.com; "
            f"font-src data: {CDNS} https://fonts.gstatic.com; img-src data: blob:; media-src data: blob:; "
            "worker-src blob:; form-action 'none'; base-uri 'none'")
mimetypes.add_type("text/markdown", ".md")
mimetypes.add_type("text/plain", ".log")
mimetypes.add_type("text/tab-separated-values", ".tsv")


class Guesses:
    """Has the passwords given looked at one at a time, so that many at once guess no faster, and only a few wait for that:
    of one address no more than EACH, so that it leaves room for the others."""
    PLACES, EACH = 8, 3

    def __init__(self):
        self.turn, self.changing, self.waiting = threading.Lock(), threading.Lock(), []

    def right(self, given, found, address):
        """Whether given is the password found; None, at once, when too many wait."""
        with self.changing:
            if len(self.waiting) >= self.PLACES or self.waiting.count(address) >= self.EACH:
                return None
            self.waiting.append(address)
        try:
            with self.turn:
                right = matches(given, found)
                if not right:
                    time.sleep(0.5)
                return right
        finally:
            with self.changing:
                self.waiting.remove(address)


class ShareServer(ThreadingHTTPServer):
    """The pages' server, on port or on a listening socket handed to it. It counts the connections
    being answered, from their acceptance on, so that it can be replaced between them."""
    request_queue_size = 128  # Connections wait here while one release hands over to the next.

    def __init__(self, port, listening=None):
        super().__init__(("0.0.0.0", port), Handler, bind_and_activate=listening is None)
        if listening is not None:
            self.socket.close()
            self.socket = socket.socket(fileno=listening)
        self.connections, self.changed = 0, threading.Condition()
        self.tree = Tree()
        self.terminals = set()
        self.guesses = Guesses()
        self.tailnet = Tailnet()

    def start(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def count(self, change):
        with self.changed:
            self.connections += change
            self.changed.notify_all()

    def wait_idle(self, seconds):
        with self.changed:
            return self.changed.wait_for(lambda: not self.connections, seconds)

    def process_request(self, request, client_address):
        self.count(1)
        try:
            super().process_request(request, client_address)
        except BaseException:  # Its thread, which counts it out, did not start.
            self.count(-1)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.count(-1)


def serve(args):
    """dev __serve: bind, go to the background, serve while in_use.

    dev __serve <lock> <socket> serves on from another release's server, in its process, with the
    descriptors of the lock and the listening socket it held. dev __serve --check, which that server runs
    first, exits 0 when this release can."""
    if args == ["--check"]:
        page()
        message()
        return
    if args:
        lock, server = os.fdopen(int(args[0]), "a"), ShareServer(0, int(args[1]))
        for held_on in (lock, server):
            os.set_inheritable(held_on.fileno(), False)
    else:
        lock, server = start_serving()
    server.start()
    threading.Thread(target=watch, args=(server,), daemon=True).start()
    again = 0  # When to look for another release, later after one that could not take over.
    while in_use():
        try:
            if time.monotonic() >= again and (dev := other_release()) and server.wait_idle(POLL):
                hand_over(server, lock, dev)
        except Exception as error:  # Whatever is wrong with the other release, this one serves on.
            print(f"dev: still serving from {ENTRY}: {error}", file=sys.stderr, flush=True)
            again = time.monotonic() + 20 * POLL
        end_leftovers(server)
        time.sleep(POLL)
    # The port first, then the lock: a server that starts once the lock is free can bind. A session
    # opened meanwhile found this one running and started none, so look once more.
    server.shutdown()
    server.server_close()
    end_terminals(server)
    with contextlib.suppress(Exception):
        if not in_use():
            hc_stop()
    lock.close()
    if in_use():
        os.execv(sys.executable, [sys.executable, str(ENTRY), "__serve"])


def in_use():
    """Whether a dev session is open or an agent runs on without one, or may, as herdr-core does not say."""
    try:
        return bool(dev_sessions() or hc_agents())
    except HcBarred:
        return False
    except Fail:
        return True


def stands(admission):
    """Whether what a request got in by, as Handler.admission has it, still lets one in."""
    password, device = admission
    try:
        found = stored()
    except Fail:
        return False
    return found == password and (not device or approved(found).get(device["id"], {}).get("key") == device["key"])


def watch(server):
    """End the terminals whose password or device is no longer the one they were opened by, or whose device has gone from its
    address or may not be approved any more."""
    while True:
        time.sleep(1)
        try:
            end_terminals(server, lambda terminal: not stands(terminal.admission) or (device := terminal.admission[1])
                          and not server.tailnet.still(device, terminal.handler.visit))
        except Exception as error:
            print(f"dev: a terminal was not ended: {error!r}", file=sys.stderr, flush=True)


def end_terminals(server, which=lambda terminal: True):
    """End the terminals pages have open, with their tmux sessions, which would outlast this process."""
    for terminal in [t for t in list(server.terminals) if t.process and which(t)]:
        terminal.end()


def end_leftovers(server):
    """End the tmux sessions of browsers' terminals that a server which was killed left behind."""
    out = tmux("list-sessions", "-F", "#{session_attached}\t#{session_name}", check=False).stdout
    ours = {terminal.name for terminal in list(server.terminals)}
    for attached, _, name in (line.partition("\t") for line in out.splitlines()):
        if attached == "0" and name.startswith(WEB) and name not in ours:
            tmux("kill-session", "-t", f"={name}", check=False)


def start_serving():
    """(lock, server) in the background, in a process of its own; ends this one, also when a server runs."""
    lock = open(SHARE / "server.json", "a")
    # A probe holds the lock for an instant, as server_running() does; only a server holds it for long.
    deadline = time.monotonic() + 1
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() > deadline:
                sys.exit()  # Another one runs.
            time.sleep(0.01)
    port = share_config()[1]
    try:
        server = ShareServer(port)
    except OSError as error:
        raise Fail(f"cannot listen on port {port}: {error.strerror}")
    child = os.fork()
    if child:
        # Written before dev, waiting on this parent, carries on; the child keeps the lock and the socket.
        lock.truncate(0)
        lock.write(json.dumps({"pid": child, "port": port}) + "\n")
        lock.flush()
        os._exit(0)
    log = os.open(SHARE / "server.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(log, 1)
    os.dup2(log, 2)
    return lock, server


def other_release():
    """The installed release's dev when that is not this one, else None; None too when this dev is in no
    release folder, as one run from a checkout."""
    own, installed = (Path(os.path.realpath(path)) for path in (ENTRY, LINK))
    releases = Path(os.path.realpath(RELEASES))
    return installed if own != installed and own.parent.parent == installed.parent.parent == releases else None


def hand_over(server, lock, dev):
    """Turn this process into the server of another release, dev its script, on the same lock and socket: to
    everyone else the server never stops, and a connection made meanwhile waits. Returns when a connection
    came in the way, after which this one serves on, as it does when the release fails its check."""
    python = sys.executable if os.access(sys.executable, os.X_OK) else shutil.which("python3")
    check = subprocess.run([python, str(dev), "__serve", "--check"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=30)
    if check.returncode:
        raise Fail(f"{dev} cannot take over: {check.stderr.strip()}")
    held_on = (lock.fileno(), server.fileno())
    server.shutdown()
    try:
        # What was accepted before the shutdown is answered first.
        if server.wait_idle(1):
            end_terminals(server)  # Their pages connect again, to the release that takes over.
            for fd in held_on:
                os.set_inheritable(fd, True)
            os.execv(python, [python, str(dev), "__serve", *map(str, held_on)])
    finally:
        for fd in held_on:
            os.set_inheritable(fd, False)
        server.start()


def with_style(name):
    return (HERE / "web" / name).read_text().replace("{{style}}\n", (HERE / "web/style.css").read_text())


def message():
    """The page that says one thing, or asks for the password."""
    return with_style("message.html")


def page():
    """The page, in one piece: web/index.html with its style and script in it."""
    return with_style("index.html").replace("{{script}}\n", (HERE / "web/app.js").read_text())


def own_host(host):
    """Whether host, a request's Host header, can be this server's. A web site can have its own name resolve to this
    machine, and its script then read the pages as that site's; no site is asked for by an address, or by a name that
    cannot be registered."""
    try:
        name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
    except ValueError:
        return False
    with contextlib.suppress(ValueError):
        return bool(ipaddress.ip_address(name))
    if "." not in name or name.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa", ".ts.net")):
        return True
    url, hosts = configured_sites()
    return name in {socket.gethostname().lower(), urlsplit(url).hostname, *(h.lower() for h in hosts)}


SIGN_IN = """<h1>Sign in</h1>
<form class="grow" style="display: grid; gap: 14px">
<input type="text" name="username" value="dev-cli" autocomplete="username" hidden>
<input class="field" type="password" name="password" aria-label="Password" placeholder="Password" autocomplete="current-password" required autofocus>
{{device}}<button class="btn primary">Sign in</button>
<p id="said" role="alert"></p>
</form>"""
TICK = """<label class="tick"><input type="checkbox" name="device"><span>Don't ask again on this device ({{name}})</span></label>
"""
# What a proxy adds to a request it passes on. Nobody can tell then which device it comes from.
PASSED_ON = re.compile(r"(x-forwarded|tailscale)-.*|forwarded|via|x-real-ip", re.I)


class Handler(BaseHTTPRequestHandler):
    """The page, at / and at each worktree's address, and what it asks for."""
    cookie = None  # What the answer has the browser keep.
    timeout = 120  # A client gone silent mid-upload, a dropped mosh link say, frees its thread and .part.

    def version_string(self):
        return ""  # No Server header naming what answers on 0.0.0.0.

    def __getattr__(self, name):
        # HEAD, PUT, OPTIONS and every other method get what a page that is not there gets.
        if name.startswith("do_"):
            return lambda: self.send(404, b"not found")
        raise AttributeError(name)

    def log_request(self, code="-", size="-"):
        pass  # An open page asks every 2 s; errors are still logged.

    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=(), cache="no-store"):
        if len(body) > 1000 and "gzip" in self.headers.get("Accept-Encoding", ""):
            body, headers = gzip.compress(body, 6, mtime=0), [*headers, ("Content-Encoding", "gzip")]
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        if self.cookie:
            # Lax: a link followed from another site, a chat say, arrives signed in.
            secure = "; Secure" if self.headers.get("Origin", "").startswith("https://") else ""
            self.send_header("Set-Cookie", f"{COOKIE}={self.cookie}; Max-Age={YEAR}; Path=/; HttpOnly; SameSite=Lax{secure}")
        super().end_headers()

    def send_json(self, value):
        """value, or 304 alone when it is what the browser has: a page asks every 2 s, maybe over a slow link."""
        body = json.dumps(value).encode()
        tag = f'"{hashlib.sha256(body).hexdigest()[:20]}"'
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            return self.end_headers()
        self.send(200, body, "application/json", [("ETag", tag)])

    def parse_request(self):
        if not super().parse_request():
            return False
        # What a reverse proxy was asked for too, where it says so: it may have put its own name for dev in Host.
        # One proxy behind another makes that a list.
        forwarded = self.headers.get("X-Forwarded-Host")
        asked = [self.headers.get("Host") or "", *(forwarded.split(",") if forwarded else [])]
        host = next((host for host in asked if not own_host(host.strip())), None)
        if host is None:
            return True
        self.send(421, f"this server does not answer as {ascii(host)}: add it to hosts in {CONFIG / 'share.json'}\n".encode())
        return False

    def from_own_page(self):
        """Whether this request is from the page, or from no browser, as curl's: a browser names the origin of the
        page it is from on every POST, "null" for a shared file's sandbox."""
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        # Behind a reverse proxy the page is at the configured URL, whatever Host the proxy sends. The Host has no
        # scheme, and this server's own is not the browser's when the proxy speaks HTTPS, so the origin's stands for it.
        ours = [site(configured_sites()[0]), site(f"{origin.partition('://')[0]}://{self.headers.get('Host', '')}")]
        return site(origin) is not None and site(origin) in ours

    def admission(self):
        """What this request gets in by: (the password as stored, the approved device it is from or None), when its browser shows
        that it gave the password or is on such a device; (None, None) while there is no password; else None."""
        try:
            found = stored()
        except Fail:
            return None
        if not found:
            return None, None
        for name, _, value in (part.strip().partition("=") for part in self.headers.get("Cookie", "").split(";")):
            if name == COOKIE and valid(found, value):
                return found, None
            if name == COOKIE and self.visit and (device := valid_device(found, value, self.visit[0])) \
                    and self.server.tailnet.still(device, self.visit):
                return found, device
        return None

    @functools.cached_property
    def visit(self):
        """(address, port, this PC's address) of a visit straight from one Tailscale address to another, asked for by that
        address; None for any other. By a name it is none: another site's can be made to lead here, and its script would then
        be let in as the page's. What the headers say of where it comes from counts for nothing."""
        if any(PASSED_ON.fullmatch(name) for name in self.headers) or len(self.headers.get_all("Host", [])) != 1:
            return None
        try:
            (peer, port), local = self.connection.getpeername()[:2], self.connection.getsockname()[0]
            asked = ipaddress.ip_address(urlsplit(f"//{self.headers['Host']}").hostname or "")
        except (OSError, ValueError):
            return None
        peer, local = tailnet_address(peer), tailnet_address(local)
        return (peer, port, local) if peer and local and asked == local != peer else None

    def device(self):
        """The device this visit is from, as Tailscale has it, {id, user, name}; None when it is no visit or in any doubt."""
        return self.visit and self.server.tailnet.device(*self.visit)

    def opens_page(self):
        """Whether a browser asks for one of the pages in a window of its own, not a script or another page for a part of
        it. A browser says so with Sec-Fetch, or, as those are not sent over plain HTTP, with a header that no script can
        send without asking this server first."""
        if not re.fullmatch(r"/([^/]+/){0,2}", urlsplit(self.path).path) or "Origin" in self.headers \
                or "text/html" not in self.headers.get("Accept", ""):
            return False
        said = self.headers.get("Sec-Fetch-Mode"), self.headers.get("Sec-Fetch-Dest")
        return said == ("navigate", "document") or said == (None, None) and self.headers.get("Upgrade-Insecure-Requests") == "1"

    def approved_device(self):
        """The admission of a page opened on an approved device without the cookie, which the answer then brings; else None."""
        with contextlib.suppress(Fail):
            if self.opens_page() and (known := approved(found := stored())) and (device := self.device()):
                kept = known.get(device["id"])
                if kept and kept["user"] == device["user"]:
                    self.cookie = device_ticket(found, kept, self.visit[0])
                    return found, kept
        return None

    def may_upload(self):
        """Whether this request has the key in the command of dev share --curl."""
        with contextlib.suppress(Fail):
            found = stored()
            given = self.headers.get("Authorization", "").encode()
            return bool(found) and hmac.compare_digest(given, f"Bearer {upload_key(found)}".encode())
        return False

    def whose(self):
        """The address whose sign-ins are counted together: for a proxy on this machine that of whom it says it passes on, the
        last it added. This is for counting alone, as anybody can write the header; from another machine it is not looked at."""
        peer, forwarded = self.client_address[0], self.headers.get_all("X-Forwarded-For")
        with contextlib.suppress(OSError, ValueError):
            if forwarded and (ipaddress.ip_address(peer).is_loopback or peer == self.connection.getsockname()[0]):
                return str(ipaddress.ip_address(forwarded[-1].rpartition(",")[2].strip()))
        return peer

    def sign_in(self, approving):
        """POST /login, the password its body: the answer has the cookie every other request shows. approving: also approve
        the device this comes from."""
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > 4096:
            return self.send(413, b"That is no password.")
        given = self.rfile.read(int(length)).decode(errors="replace")
        try:
            found = stored()
        except Fail as error:
            return self.send(409, f"{error}.".encode())
        if not found:
            return self.send(200)
        right = self.server.guesses.right(given, found, self.whose())
        if right is None:
            return self.send(429, b"Too many are signing in. Try again shortly.")
        if not right:
            return self.send(403, b"That is not the password.")
        kept = approving and (device := self.device()) and approve(found, device)
        self.cookie = device_ticket(found, kept, self.visit[0]) if kept else ticket(found)
        self.send(200, b"This browser is signed in, but the device could not be approved: another browser on it is asked."
                  if approving and not kept else b"")

    def target(self):
        """(full, folder, name, rest) for the worktree the path starts with and the path after it, full None when
        its session is closed, and rest [] when the page's slash is missing; or None."""
        segs = [unquote(s) for s in urlsplit(self.path).path.split("/")[1:]]
        if any("/" in s for s in segs):
            return None
        sessions = {name: (full, Path(path)) for full, name, path in dev_sessions()}
        # The longer name first, unless what follows is no part of a page: /proj/log is the log of proj's
        # page, even with a worktree of proj named log.
        for n in (2, 1):
            name, rest = "/".join(segs[:n]), segs[n:]
            if rest in ([""], ["log"], ["upload"], ["terminal"]) or len(rest) == 2 and rest[0] == "files":
                found = sessions.get(name) or (None, self.server.tree.folder(name))
                if found[1]:
                    return (*found, name, rest)
        name = "/".join(segs)
        found = sessions.get(name) or (None, self.server.tree.folder(name))
        return (*found, name, []) if found[1] else None

    def send_page(self, code, title, depth):
        """The page, at an address depth folders below its root, which its links are relative to."""
        nonce = secrets.token_urlsafe(16)
        body = page().replace("{{title}}", html.escape(title)).replace("{{root}}", "../" * depth or "./")
        self.send_html(code, body, nonce)

    def send_html(self, code, body, nonce):
        self.send(code, body.replace("{{nonce}}", nonce).encode(), "text/html; charset=utf-8", [
            ("Content-Security-Policy", PAGE_CSP.format(nonce=nonce)), ("Referrer-Policy", "no-referrer"),
            ("X-Content-Type-Options", "nosniff")])

    def send_message(self, code, title, body, text):
        """body, HTML, on a page of its own where a person opened the address, else text."""
        if "text/html" not in self.headers.get("Accept", ""):
            return self.send(code, text.encode())
        root = "../" * (urlsplit(self.path).path.count("/") - 1) or "./"
        self.send_html(code, message().replace("{{title}}", title).replace("{{body}}", body).replace("{{root}}", root),
                       secrets.token_urlsafe(16))

    def missing(self, what, link="All worktrees", to="{{root}}"):
        self.send_message(404, "Not here", f"<h1>Not here</h1><p>{html.escape(what)}</p>"
                          f'<a class="btn" href="{to}">{link}</a>', what)

    def do_GET(self):
        admission = self.admission() or self.approved_device()
        if not admission:  # The same whether or not there is something at the address.
            device = "text/html" in self.headers.get("Accept", "") and self.device()
            tick = TICK.replace("{{name}}", html.escape(device["name"])) if device else ""
            return self.send_message(401, "Sign in", SIGN_IN.replace("{{device}}", tick), "sign in on this server's page first")
        path = urlsplit(self.path).path
        if path == "/":
            return self.send_page(200, "dev-cli", 0)
        if path == "/state":
            return self.send_json(self.server.tree.look())
        found = self.target()
        if not found and re.fullmatch(r"/[^/]+(/[^/]+)?/", path):  # A link to a worktree that is gone: the page says so.
            return self.send_page(404, "dev-cli", path.count("/") - 1)
        if not found or found[3] == ["upload"]:
            return self.missing("There is no worktree or page at this address.")
        _, folder, name, rest = found
        share = folder / ".dev/share"
        if rest == []:  # The page's links are relative, so it needs its slash.
            return self.send(301, headers=[("Location", name.rpartition("/")[2] + "/")])
        if rest == [""]:
            return self.send_page(200, f"{name} \N{MIDDLE DOT} dev-cli", name.count("/") + 1)
        if rest == ["log"]:
            return self.send_json(self.server.tree.entries(name, folder))
        if rest == ["terminal"]:
            return self.open_terminal(found[0], folder, admission)
        self.send_file(share, rest[1])

    def open_terminal(self, full, folder, admission):
        """A WebSocket to a terminal on the session full. Binary messages are its input and output; Terminal says what
        the others, JSON, hold."""
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            return self.send(426, b"a WebSocket")
        if not self.from_own_page():
            return self.send(403, b"not taken from another web page")
        if not terminal_on():
            return self.send(403, f"turned off in {CONFIG / 'share.json'}".encode())
        if not full:
            return self.send(409, b"the session is closed")
        query = parse_qs(urlsplit(self.path).query)
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        self.close_connection = True
        self.connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        # A terminal lasts for hours: it does not count as a connection to be answered before another release takes over.
        self.server.count(-1)
        try:
            Terminal(self, full, folder, admission).run(query.get("size", [""])[0], query.get("at", [""])[0])
        finally:
            self.server.count(1)

    def send_file(self, share, name):
        path = share / name
        if name != safe_name(name) or name == "log.jsonl" or share.is_symlink() or path.is_symlink() or not path.is_file():
            return self.missing(f"{name} is not among this worktree's shared files.", "Shared files", "../")
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        # One range, as a player asks for to seek; anything else gets the whole file.
        size, asked = path.stat().st_size, re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        first = int(asked[1]) if asked else 0
        last = min(int(asked[2]) if asked and asked[2] else size - 1, size - 1)
        if asked and first > last:
            return self.send(416, headers=[("Content-Range", f"bytes */{size}")])
        self.send_response(206 if asked else 200)
        if asked:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")  # Its name is never another file's.
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(last - first + 1))
        self.send_header("Content-Disposition", f"inline; filename=\"{name}\"")
        self.send_header("X-Content-Type-Options", "nosniff")
        # A shared file never runs script with the page's origin; Chrome shows no
        # PDF under a sandbox, so PDFs skip it. HTML runs script in an origin of
        # its own, which fetches nothing but the CDNs' files;
        # it can still navigate itself away, with its own content.
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy", HTML_CSP)
        elif ctype != "application/pdf":
            self.send_header("Content-Security-Policy", "sandbox")
        self.end_headers()
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            f.seek(first)
            shutil.copyfileobj(Limited(f, last - first + 1), self.wfile, 1 << 20)

    def do_POST(self):
        if not self.from_own_page():
            return self.send(403, b"not taken from another web page")
        if self.path in ("/login", "/login?device=1"):
            return self.sign_in(self.path != "/login")
        signed_in = self.admission() is not None  # Once, as the password can change meanwhile.
        if not signed_in and not self.may_upload():
            return self.send(401, b"sign in on this server's page first; for curl, dev share --curl prints a command with a key")
        found = self.target()
        if not found or found[3] != ["upload"]:
            return self.send(404, b"not found")
        full, folder, name, _ = found
        if not full:
            return self.send(409, f"the session {name} is closed".encode())
        try:
            length = int(self.headers["Content-Length"])
        except (TypeError, ValueError):
            length = -1
        if length < 0:
            return self.send(411, b"Content-Length required")
        if length > MAX_UPLOAD:
            return self.send(413, f"larger than {MAX_UPLOAD} bytes".encode())
        query = parse_qs(urlsplit(self.path).query)
        name = query.get("name", ["file"])[0]
        note = query.get("note", [""])[0]
        upload = query.get("id", [""])[0][:64]  # The page's, the same for a file it sends again.
        try:
            entry = share_file(folder, Limited(self.rfile, length), name, note, "me", upload=upload,
                               linked=signed_in)  # The key for curl does not lead out of the worktree.
        except Fail as e:
            return self.send(409, str(e).encode())
        except (ConnectionError, TimeoutError) as e:  # The client is gone; share_file dropped the .part.
            return self.log_error("upload of %r interrupted: %s", name, e)
        except OSError as e:  # A full disk, say.
            return self.send(500, f"not stored: {e.strerror or e}".encode())
        # To each client on the session: without -c, tmux picks a client, maybe one on another session.
        for client in clients_of(full):
            tmux("display-message", "-c", client, plain(f"dev share: you sent .dev/share/{entry['file']}"),
                 check=False)
        self.send(200, json.dumps(entry).encode(), "application/json")


class Limited:
    """The first n bytes of a stream, so a request body ends at its Content-Length."""

    def __init__(self, stream, n):
        self.stream, self.left = stream, n

    def read(self, size=-1):
        size = self.left if size < 0 else min(size, self.left)
        data = self.stream.read(size) if size else b""
        if size and not data:
            raise ConnectionError("request body ended early")  # So share_file drops the .part.
        self.left -= len(data)
        return data
