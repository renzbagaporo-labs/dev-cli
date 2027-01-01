"""Devices approved on the sign-in page, which are not asked for the password again: src/web/tailnet.py and dev web password.

There is no Tailscale here: a stand-in answers for it, and the server under test is made to see the loopback addresses
127.100.0.x, as Tailscale's 100.100.0.x. This PC is 100.100.0.1. Linux has all of 127 on its loopback; macOS only what is
added to it, as .github/workflows/ci.yml does, and without that the tests that need more are skipped."""

import concurrent.futures
import copy
import http.client
import ipaddress
import json
import os
import re
import signal
import socket
import sys
import threading
import time
import unittest

import test_page
from support import DEV, DevCase, but, fresh, real_server

sys.path.insert(0, str(DEV.parent))
from web.tailnet import DOUBTS, device_of, of_this_pc, tailnet_address  # noqa: E402

PC, LAPTOP, PHONE = "100.100.0.1", "100.100.0.5", "100.100.0.6"
# What the tests come from and go to besides 127.0.0.1.
LOOPBACK = "127.0.0.9", *(f"127.100.0.{n}" for n in (1, 5, 6, 7, 8, *range(20, 28)))
# Read by every Python the test starts, before its program.
SEEN = """import os, socket, time
def later(real=time.monotonic):  # The file later has the seconds that seem to have passed.
    try:
        return real() + float(open(os.environ["HOME"] + "/later").read() or 0)
    except (OSError, KeyError):
        return real()
time.monotonic = later
def seen(real, of):
    def name(self):
        host, *rest = real(self)
        # Chromium leaves its source address to the OS. Linux uses localhost, macOS the destination alias.
        if (of == "peer" and os.environ.get("DEV_TEST_BROWSER_LAPTOP") == "1"
                and host in ("127.0.0.1", "127.100.0.1") and self.getsockname()[0] == "100.100.0.1"):
            host = "100.100.0.5"
        return (host.replace("127.100.", "100.100."), *rest)
    return name
socket.socket.getpeername = seen(socket.socket.getpeername, "peer")
socket.socket.getsockname = seen(socket.socket.getsockname, "own")
"""
# whois answers with whois/<address>, and each thing asked is noted.
TAILSCALE = """#!/bin/sh
echo "$*" >> "{root}/asked"
[ -e "{root}/silent" ] && sleep 30
[ "$1" = status ] && exec cat "{root}/status"
address=${{3%:*}}
[ -e "{root}/whois/$address" ] || {{ echo "Peer not found" >&2; exit 1; }}
exec cat "{root}/whois/$address"
"""
STATUS = {"BackendState": "Running", "Self": {"ID": "nPC", "TailscaleIPs": [PC, "fd7a:115c:a1e0::1"]}}


def whois(address, name, **node):
    own = [f"{address}/32", f"fd7a:115c:a1e0::{address.rpartition('.')[2]}/128"]
    return {"Node": {"ID": 5, "StableID": f"n{name}CNTRL", "Name": f"{name}.tail1.ts.net.", "User": 7, "Key": "nodekey:0",
                     "KeyExpiry": "2999-01-01T00:00:00Z", "Addresses": own, "AllowedIPs": own, "ComputedName": name,
                     "Hostinfo": {"OS": "linux", "Hostname": name}, **node},
            "UserProfile": {"ID": 7, "LoginName": "me@example.invalid", "DisplayName": "Me"}, "CapMap": None}


class Whois(unittest.TestCase):
    """What Tailscale says, without a server."""

    def test_only_one_known_device_that_stands_for_itself_is_a_device(self):
        good = whois(LAPTOP, "laptop")
        ask = lambda said=good, status=STATUS, peer=LAPTOP, local=PC: device_of(said, status, tailnet_address(peer), tailnet_address(local))
        self.assertEqual({"id": "nlaptopCNTRL", "user": 7, "name": "laptop"}, ask())
        self.assertEqual("laptop", ask(peer=f"::ffff:{LAPTOP}")["name"])
        self.assertEqual("laptop", ask(peer="fd7a:115c:a1e0::5", local="fd7a:115c:a1e0::1")["name"])
        never = whois(LAPTOP, "laptop", KeyExpiry="0001-01-01T00:00:00Z")
        self.assertEqual("laptop", ask(never)["name"])
        del never["Node"]["KeyExpiry"]
        self.assertEqual("laptop", ask(never)["name"])
        own = good["Node"]["Addresses"]
        for why, node in {"a subnet router": {"AllowedIPs": [*own, "192.168.1.0/24"]}, "an exit node": {"AllowedIPs": [*own, "0.0.0.0/0"]},
                          "no routes known": {"AllowedIPs": None}, "none at all": {"AllowedIPs": []}, "a range as its own": {
                              "Addresses": ["100.64.0.0/10"], "AllowedIPs": ["100.64.0.0/10"]},
                          "tagged": {"Tags": ["tag:server"]}, "shared in": {"Sharer": 9}, "shared to": {"Hostinfo": {"ShareeNode": True}},
                          "expired": {"KeyExpiry": "2020-01-01T00:00:00.5Z"}, "expired by its mark": {"Expired": True},
                          "an unknown time": {"KeyExpiry": "soon"}, "another's address": {"Addresses": [f"{PHONE}/32"]},
                          "this PC by its id": {"StableID": "nPC"}, "this PC by its addresses": {"Addresses": [f"{PC}/32", *own]},
                          "an id that is none": {"StableID": "a.b;c"}, "no id": {"StableID": ""}, "no user": {"User": None}}.items():
            with self.subTest(why):
                self.refused(lambda: ask(whois(LAPTOP, "laptop", **node)))
        for why, status in {"stopped": {**STATUS, "BackendState": "Stopped"}, "an address not this PC's": {
                **STATUS, "Self": {"ID": "nPC", "TailscaleIPs": ["100.100.0.2"]}}, "signed out": {
                "BackendState": "NeedsLogin", "Self": {"ID": "", "TailscaleIPs": None}}, "nothing": {}, "a list": []}.items():
            with self.subTest(why):
                self.refused(lambda: ask(status=status))
        nobodys = copy.deepcopy(good)
        nobodys["UserProfile"]["LoginName"] = "tagged-devices"
        for said in (nobodys, {}, [], None, "no", {"Node": None}, {"Node": good["Node"]}):
            self.refused(lambda: ask(said))
        # An address that can be bound to is this PC's, whatever Tailscale says; every one is in this test's place of 127.
        ours = fresh("web.tailnet", of_this_pc=lambda address: True)
        self.refused(lambda: ours.device_of(good, STATUS, tailnet_address(LAPTOP), tailnet_address(PC)))

    def refused(self, ask):
        try:
            self.assertIsNone(ask())
        except DOUBTS:
            pass

    def test_only_tailscales_addresses_are_asked_about(self):
        for address in ("100.63.255.255", "100.128.0.1", "192.168.1.5", "127.0.0.1", "::1", "fd7a:115c:a1e1::1", "::ffff:10.0.0.1", "x", ""):
            self.assertIsNone(tailnet_address(address))
        self.assertEqual("100.64.0.1", str(tailnet_address("::ffff:100.64.0.1")))


class Recheck(unittest.TestCase):
    """Tailnet, whose answers and time are a test's own."""
    LAPTOP = {"id": "nlaptop", "user": 7, "name": "laptop"}

    def setUp(self):
        self.now, self.answer, self.asked = 1000.0, self.LAPTOP, 0
        self.between = lambda: None

        def monotonic():
            between, self.between = self.between, lambda: None
            between()
            return self.now

        def ask(*visit):
            self.asked += 1
            return self.answer

        self.tailnet = fresh("web.tailnet", time=but(time, monotonic=monotonic)).Tailnet()
        self.tailnet.ask = ask

    def still(self, n=5):
        return self.tailnet.still(self.LAPTOP, (f"100.100.0.{n}", 1, PC))

    def settle(self):
        """Wait for the thread that asks again."""
        until = time.monotonic() + 10
        while any(one.asking for one in self.tailnet.seen.values()) and time.monotonic() < until:
            time.sleep(0.01)

    def test_a_clear_no_is_not_written_over_by_the_yes_before_it(self):
        self.assertTrue(self.still())
        self.now += 70

        def no():  # As told to another thread, at the moment this one has read the last answer.
            self.answer = False
            other = threading.Thread(target=self.tailnet.device, args=("100.100.0.5", 1, PC))
            other.start()
            other.join(0.5)
            self.addCleanup(other.join)

        self.between = no
        self.still()
        self.settle()
        self.answer = None  # From here on it tells nothing.
        for _ in range(3):
            self.assertFalse(self.still())
            self.now += 70
            self.settle()

    def test_without_a_clear_answer_nobody_is_let_in_and_with_one_it_lasts(self):
        self.answer = None
        self.assertFalse(self.still())
        self.assertFalse(self.still())
        self.assertEqual(1, self.asked)  # No request after the first waits for the same.
        self.now += 11
        self.answer = self.LAPTOP
        self.assertTrue(self.still())
        self.answer = None
        for passed in (70, 130, 500, 190):
            self.now += passed
            self.assertTrue(self.still())
            self.settle()
        self.now += 20
        self.assertFalse(self.still())  # A quarter of an hour is as long as it counts.
        self.now += 20
        self.answer = self.LAPTOP
        self.assertTrue(self.still())

    def test_at_the_end_of_its_time_a_device_is_asked_about_once_more(self):
        self.assertTrue(self.still())
        self.answer = None
        self.now += 895
        self.assertTrue(self.still())
        self.now += 6
        self.answer = self.LAPTOP
        self.assertTrue(self.still())
        self.answer = None
        self.now += 901
        self.assertFalse(self.still())
        self.now += 1
        asked = self.asked
        self.assertFalse(self.still())
        self.assertEqual(asked, self.asked)

    def test_a_look_that_did_not_take_place_puts_off_no_other(self):
        self.assertTrue(self.still())
        self.now += 70
        self.answer = False
        self.tailnet.PATIENCE = 0.01
        with self.tailnet.asking:  # Another visit's takes too long.
            self.assertTrue(self.still())
            self.settle()
        self.assertEqual(1, self.asked)
        self.now += 1
        self.still()
        self.settle()
        self.assertFalse(self.still())

    def test_what_is_dropped_for_room_is_no_clear_no_and_nobody_who_is_in(self):
        self.assertTrue(self.still(5))
        self.answer = False
        self.assertFalse(self.still(6))
        self.answer = self.LAPTOP
        for n in range(1000):
            if n % 50 == 0:
                self.now += 50
                self.assertTrue(self.still(5))  # As for an open terminal, each second.
                self.settle()
            self.tailnet.device(f"100.101.{n // 250}.{n % 250}", 1, PC)
        self.answer = None
        self.assertEqual((True, False), (self.still(5), self.still(6)))
        self.assertLess(len(self.tailnet.seen), 200)


class DeviceTests(DevCase):
    def setUp(self):
        if missing := [address for address in LOOPBACK if not of_this_pc(ipaddress.ip_address(address))]:
            self.skipTest(f"needs {' '.join(missing)} on the loopback: sudo ifconfig lo0 alias <address>")
        super().setUp()
        (self.root / "seen").mkdir()
        (self.root / "seen/sitecustomize.py").write_text(SEEN)
        self.env["PYTHONPATH"] = str(self.root / "seen")
        (self.root / "whois").mkdir()
        self.asked = self.root / "asked"
        self.say(LAPTOP, whois(LAPTOP, "laptop"))
        self.say(PHONE, whois(PHONE, "phone"))
        (self.root / "status").write_text(json.dumps(STATUS))
        program = self.root / "bin/tailscale"
        program.write_text(TAILSCALE.format(root=self.root))
        program.chmod(0o755)
        self.file = self.home / ".config/dev-cli/devices"

    def say(self, address, said):
        (self.root / "whois" / address).write_text(said if isinstance(said, str) else json.dumps(said))

    PAGE = {"Accept": "text/html,*/*", "Upgrade-Insecure-Requests": "1"}

    def ask(self, method, path, headers=None, body=None, peer=LAPTOP, local=PC, host=None):
        """(status, headers, body) of a request from peer to this PC's address local, asked for by it or by host."""
        connection = http.client.HTTPConnection(local.replace("100.100.", "127.100."), self.port, timeout=20,
                                                source_address=(peer.replace("100.100.", "127.100."), 0))
        connection.request(method, path, body=body, headers={"Host": f"{host or local}:{self.port}", **(headers or {})})
        response = connection.getresponse()
        result = response.status, response.headers, response.read()
        connection.close()
        return result

    def cookie(self, got):
        found = got.get("Set-Cookie", "").partition(";")[0]
        return {"Cookie": found} if found else {}

    def sign_in(self, tick=True, password="correct horse", **given):
        status, got, body = self.ask("POST", "/login" + "?device=1" * tick, body=password, **given)
        self.assertEqual(200, status, body)
        return self.cookie(got)

    def approved(self):
        return [line.split()[0] for line in self.dev("web", "devices").splitlines() if "since" in line]

    def terminal(self, cookie, peer=LAPTOP):
        """The socket of a terminal on proj/feat, or None when refused."""
        conn = socket.create_connection((PC.replace("100.100.", "127.100."), self.port), 20, (peer.replace("100.100.", "127.100."), 0))
        self.addCleanup(conn.close)
        lines = {"Host": f"{PC}:{self.port}", "Origin": f"http://{PC}:{self.port}", "Upgrade": "websocket", "Connection": "Upgrade",
                 "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", **cookie}
        conn.sendall(("GET /proj/feat/terminal HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in lines.items()) + "\r\n").encode())
        return conn if b" 101 " in conn.recv(4096).splitlines()[0] else None

    def web_sessions(self):
        return [s for s in self.sessions() if s.startswith("web-")]

    @real_server
    def test_an_approved_device_gets_in_by_opening_a_page_and_by_nothing_else(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")
        file = self.dev("web", "share", "a.txt", cwd=wt).strip().rpartition("#")[2]
        self.assertEqual("dev: no device is approved\n", self.dev("web", "devices"))
        self.login("correct horse")
        status, got, body = self.ask("GET", "/proj/feat/", self.PAGE)
        self.assertEqual((401, None), (status, got["Set-Cookie"]))
        self.assertIn(b"Don't ask again on this device (laptop)", body)
        self.assertEqual([], self.approved())
        first = self.sign_in()
        self.assertEqual(["laptop"], self.approved())
        self.assertEqual(0o600, self.file.stat().st_mode & 0o777)
        self.assertEqual(200, self.ask("GET", "/state", first)[0])
        # Another browser on it: a page opens, and brings the cookie for everything else.
        status, got, body = self.ask("GET", "/proj/feat/", self.PAGE)
        self.assertEqual((200, False), (status, b'type="password"' in body))
        self.assertRegex(got["Set-Cookie"], r"^dev_login=\d+\.nlaptopCNTRL\.[0-9a-f]{64}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax$")
        second = self.cookie(got)
        self.assertEqual([200, 200], [self.ask("GET", path, second)[0] for path in ("/state", f"/proj/feat/files/{file}")])
        self.assertIsNone(self.ask("GET", "/proj/feat/", {**self.PAGE, **second})[1]["Set-Cookie"])
        # Without the cookie nothing but a page is had, and a page only by a browser that opens it in a window.
        paths = "/state", "/proj/feat/log", f"/proj/feat/files/{file}", "/proj/feat/terminal", "/proj/feat"
        self.assertEqual({401}, {self.ask("GET", path, self.PAGE)[0] for path in paths})
        self.assertEqual(401, self.ask("POST", "/proj/feat/upload?name=x", self.PAGE, b"x")[0])
        self.assertIsNone(self.terminal({}))
        navigates = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        self.assertEqual(200, self.ask("GET", "/", {"Accept": "text/html", **navigates})[0])
        for why, headers in {"a script": {"Accept": "text/html"}, "a frame": {**self.PAGE, **navigates, "Sec-Fetch-Dest": "iframe"},
                             "a fetch": {**self.PAGE, "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "empty"},
                             "half of it": {**self.PAGE, "Sec-Fetch-Mode": "navigate"}, "a request with an origin": {
                                 **self.PAGE, "Origin": f"http://{PC}:{self.port}"}, "no page": {**self.PAGE, "Accept": "*/*"}}.items():
            with self.subTest(why):
                status, got, _ = self.ask("GET", "/", headers)
                self.assertEqual((401, None), (status, got["Set-Cookie"]))
        # Nor does another device get in, nor by the first one's cookie.
        self.assertEqual(401, self.ask("GET", "/", self.PAGE, peer=PHONE)[0])
        for given in ({"peer": PHONE}, {"peer": "127.0.0.1", "local": "127.0.0.1"}):
            self.assertEqual(401, self.ask("GET", "/state", second, **given)[0])

    @real_server
    def test_a_name_a_proxy_and_an_address_that_is_not_tailscales_get_neither_tick_nor_pass(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        signed = self.sign_in()
        # A site that has its name lead here, once its page is open on the device, asks as that site: DNS rebinding.
        status, got, body = self.ask("GET", "/", self.PAGE, host="evil.example")
        self.assertEqual((421, None, False), (status, got["Set-Cookie"], b"laptop" in body))
        asked = self.asked.read_text()
        cases = {"a name of no site": {"host": "devbox.lan"}, "a name in Tailscale": {"host": "pc.tail1.ts.net"}, "one word": {"host": "devbox"},
                 "another address": {"host": "192.168.1.5"}, "the machine itself": {"peer": "127.0.0.1", "local": "127.0.0.1"},
                 "this PC over Tailscale": {"peer": PC}, "one that is not Tailscale's": {"peer": "127.0.0.9"}, "to one that is not":
                 {"local": "127.0.0.1"}, **{name: {"headers": {name: LAPTOP}} for name in (
                     "X-Forwarded-For", "X-Forwarded-Proto", "Forwarded", "Via", "X-Real-IP", "Tailscale-User-Login")}}
        for why, given in cases.items():
            with self.subTest(why):
                given = dict(given)
                more = given.pop("headers", {})
                status, got, body = self.ask("GET", "/", {**self.PAGE, **more}, **given)
                self.assertEqual((401, None, True, False), (status, got["Set-Cookie"], b'type="password"' in body, b"Don't ask" in body))
                self.assertEqual(401, self.ask("GET", "/state", {**signed, **more}, **given)[0])
                # The tick sent all the same signs the browser in, says so, and approves nothing.
                status, got, body = self.ask("POST", "/login?device=1", more, "correct horse", **given)
                self.assertEqual((200, True), (status, b"could not be approved" in body))
                self.assertRegex(got["Set-Cookie"], r"^dev_login=\d+\.[0-9a-f]{64};")
        self.assertEqual(asked, self.asked.read_text())  # Tailscale is asked about none of them.
        self.assertEqual(["laptop"], self.approved())

    @real_server
    def test_a_device_in_doubt_is_asked_and_not_approved(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        self.sign_in()
        good = whois(LAPTOP, "laptop")
        cases = {"a subnet router": whois(LAPTOP, "laptop", AllowedIPs=[*good["Node"]["Addresses"], "10.0.0.0/8"]), "no JSON": "{",
                 "another device at its address": whois(LAPTOP, "newer"), "another's now": whois(LAPTOP, "laptop", User=8)}
        for n, (why, said) in enumerate(cases.items()):
            with self.subTest(why):
                self.restart()  # Which asks Tailscale anew.
                self.say(LAPTOP, said)
                self.assertEqual(401, self.ask("GET", "/", self.PAGE)[0])
        self.restart()
        (self.root / "whois" / LAPTOP).unlink()  # peer not found.
        self.assertNotIn(b"Don't ask", self.ask("GET", "/", self.PAGE)[2])
        self.restart()
        self.say(LAPTOP, good)
        (self.root / "bin/tailscale").unlink()
        self.assertEqual((401, False), (lambda got: (got[0], b"Don't ask" in got[2]))(self.ask("GET", "/", self.PAGE)))
        self.assertTrue(self.sign_in(tick=False))

    def later(self, seconds):
        """Have the server take it that so much time passed, and more than before."""
        file = self.home / "later"
        file.write_text(str(seconds + float(file.read_text() if file.exists() else 0)))

    @real_server
    def test_a_device_that_is_no_longer_the_one_approved_is_out_and_one_in_doubt_stays(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        signed, by_password = self.sign_in(), self.sign_in(tick=False)
        state = lambda: self.ask("GET", "/state", signed)[0]
        good = whois(LAPTOP, "laptop")
        no_answer = {"no JSON": lambda: self.say(LAPTOP, "{"), "silent": (self.root / "silent").touch, "stopped": lambda: (
            self.say(LAPTOP, whois(LAPTOP, "newer")), (self.root / "status").write_text(json.dumps({**STATUS, "BackendState": "Stopped"})))}
        told = {"another device": lambda: self.say(LAPTOP, whois(LAPTOP, "newer")), "another's": lambda: self.say(LAPTOP, whois(LAPTOP, "laptop", User=8)),
                "tagged": lambda: self.say(LAPTOP, whois(LAPTOP, "laptop", Tags=["tag:x"])), "shared": lambda: self.say(LAPTOP, whois(LAPTOP, "laptop", Sharer=9)),
                "expired": lambda: self.say(LAPTOP, whois(LAPTOP, "laptop", KeyExpiry="2020-01-01T00:00:00Z")),
                "gone": (self.root / "whois" / LAPTOP).unlink}
        for why, happens in {**no_answer, **told}.items():
            with self.subTest(why):
                (self.root / "silent").unlink(missing_ok=True)
                (self.root / "status").write_text(json.dumps(STATUS))
                self.say(LAPTOP, good)
                self.later(200)
                self.assertEqual(200, state())
                opened = self.terminal(signed), self.terminal(by_password)
                self.assertNotIn(None, opened)
                self.wait_for(lambda: len(self.web_sessions()) == 2, "the terminals")
                self.asked.unlink(missing_ok=True)
                happens()
                self.assertEqual(200, state())  # Asked about a minute after the last time, and no request waits for it.
                self.assertFalse(self.asked.exists())
                self.later(70)
                self.wait_for(self.asked.exists, "Tailscale to be asked")
                if why in told:
                    self.wait_for(lambda: len(self.web_sessions()) == 1, "the device's terminal to end")
                    self.assertEqual([401, 401], [state(), self.ask("GET", "/", {**self.PAGE, **signed})[0]])
                else:
                    time.sleep(3.5)
                    self.assertEqual((2, 200), (len(self.web_sessions()), state()))
                self.assertLessEqual(len(self.asked.read_text().splitlines()), 4)
                self.assertEqual(200, self.ask("GET", "/state", by_password)[0])
                for terminal in opened:
                    terminal.close()
                self.wait_for(lambda: not self.web_sessions(), "the terminals to end")
        # After a while without a visit, or a restart, the first request waits for the answer.
        self.say(LAPTOP, good)
        self.later(200)
        self.assertEqual(200, state())
        self.say(LAPTOP, whois(LAPTOP, "newer"))
        self.later(200)
        self.assertEqual(401, state())
        self.restart()
        self.assertEqual(401, state())
        # A server that has just started and is told nothing asks for the password, and lets in once it is told.
        (self.root / "silent").touch()
        self.say(LAPTOP, good)
        self.restart()
        self.assertEqual([401, 200], [state(), self.ask("GET", "/state", by_password)[0]])
        (self.root / "silent").unlink()
        self.later(15)
        self.assertEqual(200, state())

    def restart(self):
        self.stop_server()
        self.dev("wt", "open", "feat")

    @real_server
    def test_a_silent_tailscale_holds_nobody_up_and_visitors_start_few_of_it(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        (self.root / "silent").touch()
        with concurrent.futures.ThreadPoolExecutor(13) as pool:
            before = time.monotonic()
            got = [pool.submit(self.ask, "GET", "/", self.PAGE, peer=peer) for peer in (LAPTOP, PHONE) * 6]
            elsewhere = pool.submit(self.ask, "GET", "/", self.PAGE, peer="127.0.0.1", local="127.0.0.1").result()
            self.assertTrue(any(not one.done() for one in got))  # Who does not come over Tailscale waits for none of it.
            self.assertEqual({401}, {elsewhere[0], *(one.result()[0] for one in got)})
        self.assertLess(time.monotonic() - before, 10)
        self.assertLessEqual(len(self.asked.read_text().splitlines()), 4)
        (self.root / "silent").unlink()
        self.restart()
        self.asked.unlink()
        for _ in range(20):
            self.assertIn(b"(laptop)", self.ask("GET", "/", self.PAGE)[2])
        self.assertLessEqual(len(self.asked.read_text().splitlines()), 4)  # Two for an answer, and once more were it slow here.
        # A wrong password with the tick asks nothing and approves nothing.
        self.asked.unlink()
        self.assertEqual(403, self.ask("POST", "/login?device=1", body="wrong horse", peer=PHONE)[0])
        self.assertFalse(self.asked.exists() or self.file.exists())

    @real_server
    def test_forgetting_a_device_ends_its_terminals_and_the_other_stays(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        laptop, phone = self.sign_in(), self.sign_in(peer=PHONE)
        plain = self.sign_in(tick=False)
        self.assertEqual(["laptop", "phone"], self.approved())
        self.assertEqual("laptop\nphone\n", self.dev("__complete", "web", "devices", "forget", ""))
        open_ = [self.terminal(laptop), self.terminal(phone, PHONE), self.terminal(plain)]
        self.assertNotIn(None, open_)
        self.wait_for(lambda: len(self.web_sessions()) == 3, "the terminals")
        self.assertIn("no approved device is called desk", self.dev("web", "devices", "forget", "desk", ok=False))
        self.assertIn("laptop is forgotten", self.dev("web", "devices", "forget", "Laptop"))
        self.wait_for(lambda: len(self.web_sessions()) == 2, "its terminal to end")
        self.assertEqual(401, self.ask("GET", "/state", laptop)[0])
        self.assertIsNone(self.terminal(laptop))
        self.assertEqual(401, self.ask("GET", "/", self.PAGE)[0])
        self.assertEqual([200, 200], [self.ask("GET", "/state", phone, peer=PHONE)[0], self.ask("GET", "/state", plain)[0]])
        # Approved again, it has nothing of before.
        self.sign_in()
        self.assertEqual(401, self.ask("GET", "/state", laptop)[0])
        # Two of one name are told apart by their ids.
        self.say("100.100.0.7", whois("100.100.0.7", "laptop", StableID="nOther"))
        self.sign_in(peer="100.100.0.7")
        self.assertIn("nOther", self.dev("web", "devices", "forget", "laptop", ok=False))
        self.dev("web", "devices", "forget", "nOther")
        self.assertEqual(["laptop", "phone"], self.approved())
        # Whoever names a device writes no HTML, and nothing a terminal acts on.
        self.say("100.100.0.8", whois("100.100.0.8", "x", ComputedName="<b>\x1b[2J{{nonce}}"))
        self.assertIn(b"(&lt;b&gt;[2J", self.ask("GET", "/", self.PAGE, peer="100.100.0.8")[2])

    @real_server
    def test_a_restart_keeps_the_devices_and_another_password_clears_them(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        signed = self.sign_in()
        os.kill(self.server_pid(), signal.SIGKILL)
        self.wait_for(lambda: self.server_pid() is None, "the server to be gone")
        self.dev("wt", "open", "feat")
        self.assertEqual(200, self.ask("GET", "/state", signed)[0])
        self.assertEqual(200, self.ask("GET", "/", self.PAGE)[0])
        self.login("correct horse")
        self.assertEqual(["laptop"], self.approved())
        self.assertIsNotNone(self.terminal(signed))
        self.wait_for(self.web_sessions, "the terminal")
        kept = self.file.read_text()
        self.login("another one")
        self.wait_for(lambda: not self.web_sessions(), "the terminal to end")
        self.assertEqual([], self.approved())
        # As one written while the password changed is, the list of another password is worth nothing.
        self.file.write_text(kept)
        self.assertEqual([], self.approved())
        self.assertEqual([401, 401], [self.ask("GET", "/", self.PAGE)[0], self.ask("GET", "/state", signed)[0]])
        # A list that cannot be read has nobody.
        self.sign_in(password="another one")
        for broken in ("", "[]", json.dumps({**json.loads(self.file.read_text()), "devices": [{"id": "nlaptopCNTRL"}]})):
            self.file.write_text(broken)
            self.assertEqual(401, self.ask("GET", "/", self.PAGE)[0])
            self.assertIn("cannot be read", self.dev("web", "devices", ok=False))
        self.sign_in(password="another one")
        self.dev("web", "password", "--off")
        self.assertFalse(self.file.exists())
        self.assertIn("no device", self.dev("web", "devices"))
        self.assertEqual(200, self.ask("GET", "/state")[0])

    @real_server
    def test_devices_approved_at_once_are_all_kept(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        many = [f"100.100.0.{n}" for n in range(20, 28)]
        for address in many:
            self.say(address, whois(address, "d" + address.rpartition(".")[2]))
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda peer: self.sign_in(peer=peer), many))
        self.assertEqual([f"d{n}" for n in range(20, 28)], self.approved())

    @unittest.skipUnless(test_page.CHROMIUM, "needs chromium")
    @real_server
    def test_the_tick_in_a_browser_and_then_another_browser_on_the_device(self):
        self.env["DEV_TEST_BROWSER_LAPTOP"] = "1"
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        browsers = []
        for n in range(2):
            browsers.append(test_page.Browser(self.root / f"chromium{n}", {**self.env, "PATH": os.environ["PATH"]}, [(PC, "127.100.0.1")]))
            self.addCleanup(browsers[-1].close)
        url = f"http://{PC}:{self.port}/proj/feat/"
        page = lambda: test_page.Window(self)
        self.browser = browsers[0]
        window = page()
        for name, address, width, height in (("without-tick", f"http://devbox:{self.port}/", 1280, 800), ("with-tick", url, 1280, 800),
                                             ("without-tick-phone", f"http://devbox:{self.port}/", 390, 800), ("with-tick-phone", url, 390, 800)):
            window.size(width, height)
            window.call("Page.navigate", url=address)
            window.until(f"location.href === {json.dumps(address)} && document.activeElement?.name === 'password'")
            self.assertEqual(["Don't ask again on this device (laptop)"] if address == url else [], window.text(".tick"))
            self.assertEqual([], window.fits())
            window.shot(f"sign-in-{name}")
        window.click(".tick")
        window.js("document.querySelector('[name=password]').value = 'correct horse'")
        window.click("button")
        there = "typeof state !== 'undefined' && !!state && document.title.startsWith('proj/feat')"
        window.until(there)
        self.assertEqual(["laptop"], self.approved())
        self.browser = browsers[1]
        other = page()
        other.call("Page.navigate", url=url)
        other.until(there)
        # Forgotten, both are asked.
        self.dev("web", "devices", "forget", "nlaptopCNTRL")
        for one in (window, other):
            one.until("!!document.querySelector('[name=password]')")


if __name__ == "__main__":
    unittest.main()
