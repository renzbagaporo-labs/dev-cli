"""The share server, src/web/, over HTTP: worktrees' pages, uploads, terminals and agents. No browser is needed."""

import fcntl
import gzip
import http.client
import json
import os
import re
import shutil
import signal
import socket
import sys
import threading
import time
import types
import unittest

from support import DEV, DevCase, but, fresh, real_server

sys.path.insert(0, str(DEV.parent))


class ServerTests(DevCase):
    def web_sessions(self):
        return [s for s in self.sessions() if s.startswith("web-")]

    @real_server
    def test_a_terminal_opens_only_for_the_page_on_an_open_session_and_unless_turned_off(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "shut")
        self.dev("wt", "close", "shut")
        own = f"http://127.0.0.1:{self.port}"
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": own, "Sec_Fetch_Site": "cross-site"}):
            with self.subTest(headers=headers):
                self.assertIn(" 403 ", self.terminal("/proj/feat/terminal", **headers)[0])
        self.assertIn(" 421 ", self.terminal("/proj/feat/terminal", Host="evil.example")[0])
        self.assertIn(" 409 ", self.terminal("/proj/shut/terminal", Origin=own)[0])
        self.assertIn(" 404 ", self.terminal("/proj/none/terminal", Origin=own)[0])
        self.assertEqual(426, self.request("GET", "/proj/feat/terminal")[0])
        self.assertEqual([], self.web_sessions())
        said, conn = self.terminal("/proj/feat/terminal", Origin=own)
        self.assertIn(" 101 ", said)
        self.assertIn("Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", said)  # RFC 6455's own example.
        self.wait_for(self.web_sessions, "the terminal")
        conn.close()
        self.wait_for(lambda: not self.web_sessions(), "the terminal to end with its page")
        config = self.home / ".config/dev-cli/share.json"
        config.write_text(json.dumps({"port": self.port, "terminal": False}))
        self.assertIn(" 403 ", self.terminal("/proj/feat/terminal", Origin=own)[0])
        self.wait_for(lambda: json.loads(self.request("GET", "/state")[2])["terminal"] is False, "the page to hear of it")

    @real_server
    def test_a_browsers_session_that_a_killed_server_left_ends_and_none_destroys_itself(self):
        self.dev("wt", "open", "feat")
        self.terminal("/proj/feat/terminal")
        self.wait_for(self.web_sessions, "the terminal")
        # tmux 3.5a can crash on destroy-unattached as a client detaches.
        shown = self.sh("tmux", "show-options", "-t", self.web_sessions()[0]).stdout
        self.assertNotIn("destroy-unattached", shown)
        os.kill(self.server_pid(), signal.SIGKILL)
        self.sh("tmux", "new-session", "-d", "-t", f"={self.full('proj/feat')}", "-s", "web-000000 proj/feat", ";",
                "set-option", "-t", "web-000000 proj/feat", "@dev-browser", "1")
        self.sh("tmux", "new-session", "-d", "-s", "yours", ";", "rename-session", "-t", "yours", "web-build")  # One of your own.
        self.wait_for(lambda: self.server_pid() is None, "the server to be gone")
        self.dev("wt", "open", "other")
        self.wait_for(lambda: self.web_sessions() == ["web-build"], "what it left to end, and nothing else")
        self.assertTrue(self.has_session("proj/feat"))

    @real_server
    def test_a_session_ends_with_the_browsers_on_it_and_a_client_that_talks_nonsense_is_dropped(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "other")
        for name in ("feat", "feat", "other"):
            self.terminal(f"/proj/{name}/terminal?size=90x30&at=0.0")
        self.wait_for(lambda: len(self.web_sessions()) == 3, "the terminals")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/other')}")  # By hand: the server ends the browser's.
        self.dev("wt", "close", "feat")
        self.assertEqual([], [s for s in self.web_sessions() if "feat" in s])
        self.wait_for(lambda: not self.web_sessions(), "the other terminal to end")
        self.wait_for(lambda: self.server_pid() is None, "the server to end")  # Else what connects may be cut off.
        self.dev("wt", "open", "feat")
        for nonsense in (b"\x82\x05hello", b"\x81\x82\0\0\0\0[]", b"\x81\x82\0\0\0\0{x", b"\x82\xff\x7f" + b"\xff" * 7):
            _, conn = self.terminal("/proj/feat/terminal")
            self.wait_for(self.web_sessions, "the terminal")
            conn.sendall(nonsense)
            self.wait_for(lambda: not self.web_sessions(), f"{nonsense} to end it")
        self.assertEqual(200, self.request("GET", "/state")[0])

    @real_server
    def test_a_server_starting_while_a_probe_holds_the_lock_still_starts(self):
        self.dev("wt", "open", "feat")
        self.stop_server()
        self.wait_for(lambda: self.server_pid() is None, "the server to stop")
        state = self.home / ".local/share/dev-cli/share/server.json"
        with state.open("a") as probe:
            # As a probe would, for longer than any does: the server waits it out.
            fcntl.flock(probe, fcntl.LOCK_EX)
            threading.Timer(0.3, lambda: fcntl.flock(probe, fcntl.LOCK_UN)).start()
            self.sh(sys.executable, str(DEV), "__serve", cwd="/")
        self.wait_for(lambda: self.server_pid() is not None, "the server to start")
        with socket.create_connection(("127.0.0.1", self.port), timeout=5):
            pass

    @real_server
    def test_share_follows_no_link(self):
        self.dev("wt", "open", "feat")
        share = self.wt("feat") / ".dev/share"
        share.mkdir()
        secret = self.root / "secret"
        secret.write_text("PRIVATE")
        (share / "leak.txt").symlink_to(secret)
        self.assertEqual(404, self.request("GET", "/proj/feat/files/leak.txt")[0])
        (share / "log.jsonl").symlink_to(secret)
        self.assertEqual(409, self.request("POST", "/proj/feat/upload?name=x.txt", body=b"x")[0])
        self.assertEqual("PRIVATE", secret.read_text())
        # A pipe holds up neither the page nor who shares.
        (share / "log.jsonl").unlink()
        os.mkfifo(share / "log.jsonl")
        self.assertEqual([200, 200], [self.request("GET", path)[0] for path in ("/state", "/proj/feat/log")])
        self.assertEqual(409, self.request("POST", "/proj/feat/upload?name=x.txt", body=b"x")[0])

    @real_server
    def test_share_answers_every_other_method_as_a_page_not_there(self):
        self.dev("wt", "open", "feat")
        for method in ("HEAD", "PUT", "OPTIONS", "DELETE", "FOO"):
            with self.subTest(method=method):
                status, headers, _ = self.request(method, "/proj/feat/")
                self.assertEqual(404, status)
                self.assertEqual("", headers.get("Server", ""))

    @real_server
    def test_share_serves_no_hidden_or_unsafe_name_and_limits_uploads(self):
        self.dev("wt", "open", "feat")
        share = self.wt("feat") / ".dev/share"
        share.mkdir()
        (share / ".secret").write_text("s")
        (share / "a b.txt").write_text("x")
        for name in (".secret", "a%20b.txt"):
            with self.subTest(name=name):
                self.assertEqual(404, self.request("GET", f"/proj/feat/files/{name}")[0])
        status = self.request("POST", "/proj/feat/upload?name=big",
                              headers={"Content-Length": str((1 << 30) + 1)})[0]
        self.assertEqual(413, status)

    @real_server
    def test_an_upload_after_dev_rm_took_dev_is_refused_and_makes_no_folder(self):
        self.dev("wt", "open", "feat")
        # As dev wt rm leaves it, between moving .dev to the archive and removing the worktree.
        shutil.move(str(self.wt("feat") / ".dev"), self.root / "archived")
        self.assertEqual(409, self.request("POST", "/proj/feat/upload?name=x.txt", body=b"x")[0])
        self.assertFalse((self.wt("feat") / ".dev").exists())
        # In the main checkout, whose .dev dev never makes, sharing makes it.
        self.dev("wt", "open", "main")
        (self.root / "note.txt").write_text("x")
        self.assertFalse((self.main / ".dev").exists())
        self.dev("web", "share", str(self.root / "note.txt"), env=self.SSH)
        self.assertEqual(1, len(list((self.main / ".dev/share").glob("*-note.txt"))))

    @real_server
    def test_the_share_server_starts_with_a_session_and_ends_with_the_last(self):
        self.assertIsNone(self.server_pid())
        self.dev("wt", "open", "feat")
        pid = self.server_pid()
        self.assertIsNotNone(pid)
        state = json.loads((self.home / ".local/share/dev-cli/share/server.json").read_text())
        self.assertEqual({"pid": pid, "port": self.port}, state)
        self.assertEqual(200, self.request("GET", "/")[0])
        # Outside any tmux session: no pane of dev's counts it busy, and dev wt close needs no -f.
        self.assertNotEqual(os.getpgid(0), os.getpgid(pid))
        self.assertNotEqual(os.getsid(0), os.getsid(pid))
        self.assertEqual("", self.ls()["proj/feat"]["state"])
        # One server however many sessions open.
        self.dev("wt", "open", "other")
        self.dev("wt", "open", "feat")
        self.assertEqual(pid, self.server_pid())
        self.dev("wt", "close", "feat")
        time.sleep(4)  # A look or more at the open sessions.
        self.assertEqual(pid, self.server_pid())
        self.dev("wt", "close", "other")
        self.wait_for(lambda: self.server_pid() is None, "the share server to end")
        self.wait_for(lambda: self.sh("ps", "-p", str(pid), check=False).returncode, "its process to end")

    @real_server
    def test_a_stale_server_file_and_a_taken_port(self):
        state = self.home / ".local/share/dev-cli/share/server.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"pid": 999999, "port": self.port}))
        self.dev("wt", "open", "feat")
        pid = self.server_pid()
        self.assertNotIn(pid, (None, 999999))
        self.stop_server()
        # A port something else holds: the session opens, with a note.
        with socket.socket() as taken:
            taken.bind(("0.0.0.0", self.port))
            taken.listen()
            out = self.dev("wt", "open", "other")
            self.assertIn(f"dev: the share server did not start: dev: cannot listen on port {self.port}", out)
            self.assertTrue(self.has_session("proj/other"))
            self.assertIsNone(self.server_pid())
        # dev web share starts it for an open session, as for one opened before dev had share.
        self.dev("web", "url", cwd=self.wt("other"))
        self.assertIsNotNone(self.server_pid())

    @real_server
    def test_an_upload_is_taken_from_the_page_and_curl_and_from_no_other_web_page(self):
        self.configure("https://share.example.test/dev")
        self.dev("wt", "open", "feat")
        own = f"127.0.0.1:{self.port}"
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "null"},
                        {"Origin": "https://evil.example"}, {"Origin": f"http://127.0.0.1:{self.port + 1}"},
                        {"Origin": f"http://evil.example:{self.port}"}, {"Origin": ""}):
            with self.subTest(headers=headers):
                self.assertEqual(403, self.request("POST", "/proj/feat/upload?name=x", headers=headers, body=b"x")[0])
        self.assertFalse((self.wt("feat") / ".dev/share").exists())
        for headers in ({}, {"Origin": f"http://{own}", "Sec-Fetch-Site": "same-origin"},
                        {"Origin": "https://share.example.test"}):
            with self.subTest(headers=headers):
                self.assertEqual(200, self.request("POST", "/proj/feat/upload?name=x", headers=headers, body=b"x")[0])

    @real_server
    def test_a_file_sent_again_is_kept_once_and_a_killed_servers_part_goes(self):
        self.dev("wt", "open", "feat")
        share = self.wt("feat") / ".dev/share"
        first = self.request("POST", "/proj/feat/upload?name=x.txt&id=abc", body=b"one")
        self.assertEqual(first[2], self.request("POST", "/proj/feat/upload?name=x.txt&id=abc", body=b"one")[2])
        self.request("POST", "/proj/feat/upload?name=x.txt&id=abd", body=b"two")
        self.assertEqual(2, len(self.shared(self.wt("feat"))))
        with socket.create_connection(("127.0.0.1", self.port)) as conn:
            conn.sendall(b"POST /proj/feat/upload?name=big.bin HTTP/1.1\r\nHost: x\r\nContent-Length: 9999999\r\n\r\n" + b"x" * 2000000)
            self.wait_for(lambda: list(share.glob(".*.part")), "the upload to begin")
            # One being written stays, however old.
            [part] = share.glob(".*.part")
            os.utime(part, (1, 1))
            self.request("POST", "/proj/feat/upload?name=y.txt", body=b"y")
            self.assertTrue(part.exists())
            os.kill(self.server_pid(), signal.SIGKILL)
            self.wait_for(lambda: self.server_pid() is None, "the server to end")
        self.assertTrue(part.exists())
        os.utime(part, (1, 1))
        self.dev("web", "url", cwd=self.wt("feat"))
        self.request("POST", "/proj/feat/upload?name=z.txt", body=b"z")
        self.assertEqual([], list(share.glob(".*.part")))
        self.assertEqual(5, len(list(share.iterdir())))  # The four and the log.

    @real_server
    def test_an_answer_not_changed_is_not_sent_again_and_a_file_can_be_had_in_part(self):
        self.dev("wt", "open", "feat")
        file = json.loads(self.request("POST", "/proj/feat/upload?name=a.mp4", body=b"0123456789")[2])["file"]
        for path in ("/state", "/proj/feat/log"):
            tag = self.request("GET", path)[1]["ETag"]
            self.assertEqual((304, b""), self.request("GET", path, headers={"If-None-Match": tag})[::2])
            self.assertEqual(200, self.request("GET", path, headers={"If-None-Match": '"other"'})[0])
        _, headers, body = self.request("GET", "/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual("gzip", headers["Content-Encoding"])
        self.assertIn(b"</html>", gzip.decompress(body))
        url = f"/proj/feat/files/{file}"
        self.assertIn("immutable", self.request("GET", url)[1]["Cache-Control"])
        for asked, status, got, where in (("bytes=2-4", 206, b"234", "bytes 2-4/10"), ("bytes=8-", 206, b"89", "bytes 8-9/10"),
                                          ("bytes=8-99", 206, b"89", "bytes 8-9/10"), ("bytes=10-", 416, b"", "bytes */10"),
                                          ("bytes=-2", 200, b"0123456789", None), ("lines=1-2", 200, b"0123456789", None)):
            with self.subTest(asked=asked):
                result = self.request("GET", url, headers={"Range": asked})
                self.assertEqual((status, got, where), (result[0], result[2], result[1].get("Content-Range")))

    @real_server
    def test_behind_a_reverse_proxy_the_configured_url_is_the_page_whatever_host_is_sent(self):
        self.configure("https://share.example.test")
        self.dev("wt", "open", "feat")
        name, upstream, upload = "share.example.test", f"127.0.0.1:{self.port}", "/proj/feat/upload?name=x"
        page = f"https://{name}"
        for headers, status in (
                # The proxy sends on the Host it was asked for, or puts dev's address there, with or without saying so.
                ({"Host": name, "Origin": page}, 200), ({"Host": f"{name}:443", "Origin": page}, 200),
                ({"Host": upstream, "Origin": page}, 200), ({"Host": upstream, "Origin": page + ":443"}, 200),
                ({"Host": upstream, "X-Forwarded-Host": name, "Origin": page}, 200),
                # Directly, past the proxy, as before one was there.
                ({"Host": upstream, "Origin": f"http://{upstream}"}, 200),
                ({"Host": name, "Origin": "https://evil.example"}, 403), ({"Host": upstream, "Origin": "https://evil.example"}, 403),
                ({"Host": upstream, "Origin": f"http://{name}"}, 403), ({"Host": upstream, "Origin": f"{page}:8443"}, 403),
                ({"Host": upstream, "Origin": f"{page}.evil.example"}, 403), ({"Host": name, "Origin": "null"}, 403),
                ({"Host": name, "Origin": "https://[bad"}, 403), ({"Host": name, "Origin": name}, 403),
                ({"Host": "evil.example", "Origin": "https://evil.example"}, 421),
                ({"Host": upstream, "X-Forwarded-Host": f"{name}, {upstream}", "Origin": page}, 200),
                ({"Host": upstream, "X-Forwarded-Host": f"{name}, evil.example", "Origin": page}, 421),
                ({"Host": upstream, "X-Forwarded-Host": "evil.example", "Origin": page}, 421)):
            with self.subTest(headers=headers):
                self.assertEqual(status, self.request("POST", upload, headers=headers, body=b"x")[0])
        self.assertEqual(200, self.request("GET", "/state", headers={"Host": name})[0])
        self.assertEqual(421, self.request("GET", "/state", headers={"Host": "other.example.test"})[0])
        self.assertTrue(self.dev("web", "url", cwd=self.wt("feat")).startswith(page + "/proj/feat/"))

    @real_server
    def test_the_server_answers_only_as_an_address_or_a_name_of_its_own(self):
        self.configure("https://share.example.test")
        self.dev("wt", "open", "feat")
        config = self.home / ".config/dev-cli/share.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "hosts": ["Dev.Example.org"]}))
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1.evil.example", "share.example.test.evil.example",
                     "ts.net.evil.example", "", "[::1", "a b.example"):
            with self.subTest(host=host):
                for method, path in (("GET", "/state"), ("GET", "/proj/feat/"), ("POST", "/proj/feat/upload?name=x")):
                    self.assertEqual(421 if host else 200, self.request(method, path, headers={"Host": host})[0])
        for host in (f"127.0.0.1:{self.port}", "192.0.2.7", f"[2001:db8::1]:{self.port}", "laptop", "laptop.local:80",
                     "laptop.tail1234.ts.net", "share.example.test", "dev.example.org", f"{socket.gethostname()}:{self.port}"):
            with self.subTest(host=host):
                self.assertEqual(200, self.request("GET", "/state", headers={"Host": host})[0])

    def tree(self):
        """The worktrees /state lists, by name."""
        status, headers, body = self.request("GET", "/state")
        self.assertEqual((200, "application/json"), (status, headers["Content-Type"]))
        return {w["name"]: w for r in json.loads(body)["repos"] for w in r["worktrees"]}

    @real_server
    def test_a_worktrees_page_is_there_while_its_folder_is_and_takes_files_while_its_session_is_open(self):
        self.dev("wt", "open", "feat")
        self.dev("wt", "open", "main")
        status, headers, body = self.request("GET", "/")
        self.assertEqual((200, "text/html; charset=utf-8"), (status, headers["Content-Type"]))
        nonce = re.search(r"script-src 'nonce-([\w-]+)';", headers["Content-Security-Policy"])[1]
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(4, body.count(f'<script nonce="{nonce}"'.encode()))
        self.assertNotIn(nonce, self.request("GET", "/")[1]["Content-Security-Policy"])
        self.assertNotIn("set-cookie", {name.lower() for name in headers})
        # Links are relative, for a reverse proxy that serves dev from a folder of its own.
        for path, title, root in (("/proj/", "proj", "../"), ("/proj/feat/", "proj/feat", "../../")):
            status, _, body = self.request("GET", path)
            self.assertEqual(200, status)
            self.assertIn(f"<title>{title} ".encode(), body)
            self.assertIn(f"new URL('{root}', location.href)".encode(), body)
        self.assertEqual((301, "feat/"), [(s, h["Location"]) for s, h, _ in [self.request("GET", "/proj/feat")]][0])
        self.request("POST", "/proj/feat/upload?name=a.txt", body=b"a")
        [entry] = json.loads(self.request("GET", "/proj/feat/log")[2])
        self.assertEqual({"name": "proj/feat", "label": "feat", "main": False, "open": True, "agents": []}, self.tree()["proj/feat"])
        self.assertEqual(["proj", "proj/feat"], list(self.tree()))
        self.assertEqual(("main", True), (self.tree()["proj"]["label"], self.tree()["proj"]["main"]))
        self.dev("wt", "close", "feat")
        self.wait_for(lambda: not self.tree()["proj/feat"]["open"], "the session to show closed")
        self.assertEqual(200, self.request("GET", "/proj/feat/")[0])
        self.assertEqual([entry], json.loads(self.request("GET", "/proj/feat/log")[2]))
        self.assertEqual(b"a", self.request("GET", f"/proj/feat/files/{entry['file']}")[2])
        self.assertEqual((409, b"the session proj/feat is closed"),
                         self.request("POST", "/proj/feat/upload?name=b.txt", body=b"b")[::2])
        self.assertEqual(1, len(self.shared(self.wt("feat"))))
        self.dev("wt", "rm", "-D", "feat")
        self.wait_for(lambda: "proj/feat" not in self.tree(), "the worktree to go")
        for path in ("/proj/feat/", "/proj/feat/log", f"/proj/feat/files/{entry['file']}", "/proj/nope/", "/nope/"):
            with self.subTest(path=path):
                self.assertEqual(404, self.request("GET", path)[0])

    @real_server
    def test_the_page_lists_every_named_repository_and_a_session_whose_worktree_went(self):
        self.dev("wt", "open", "feat/a-b")
        self.sh("git", "clone", "-q", "origin.git", "zoo")
        self.dev("wt", "open", "other", cwd=self.root / "zoo")
        self.dev("wt", "close", "other", cwd=self.root / "zoo")
        self.wait_for(lambda: "zoo" in self.tree(), "the other repository")
        self.assertEqual({"proj": ("main", False), "proj/feat_a_b": ("feat/a-b", True), "zoo": ("main", False),
                          "zoo/other": ("other", False)}, {n: (w["label"], w["open"]) for n, w in self.tree().items()})
        shutil.rmtree(self.wt("feat_a_b"))
        self.git("worktree", "remove", "-f", "-f", str(self.wt("feat_a_b")))
        self.wait_for(lambda: self.tree()["proj/feat_a_b"]["label"] == "feat_a_b", "the session alone")

    @real_server
    def test_the_page_lists_a_worktrees_agents_with_what_each_is_about(self):
        self.agent_setup()
        self.dev("wt", "open", "feat1")
        pane = self.pane_of("proj/feat1")
        self.start_agent(pane)
        agents = lambda: self.tree()["proj/feat1"]["agents"]
        claude = {"kind": "claude", "title": "", "state": "idle", "session": "", "pane": "0.0", "name": "proj-claude-feat1-1", "short": "feat1-1", "ref": "dev-claude-1", "by": {}}
        self.wait_for(lambda: agents(), "the agent")
        claude["id"] = agents()[0]["id"]
        self.assertRegex(claude["id"], "^[0-9a-f]{16}$")
        self.assertEqual([claude], agents())
        # What the agent records of its own process, when its title says nothing.
        [terminal] = self.hc_live()
        self.write(f".claude/sessions/{terminal['pid']}.json",
                   {"pid": terminal["pid"], "sessionId": "11111111-aaaa", "name": "a recorded task", "nameSource": "user"})
        claude |= {"session": "11111111-aaaa", "title": "a recorded task", "name": "proj-claude-a-recorded-task", "short": "a-recorded-task"}
        self.wait_for(lambda: agents() == [claude], "the recorded name")
        # One of another process is no one's.
        self.write(f".claude/sessions/{terminal['pid']}.json", {"pid": 1, "sessionId": "2" * 8, "name": "not this one"})
        self.wait_for(lambda: agents()[0]["title"] == "", "the name to go")
        # One dev did not start tells no state, and its title is its pane's.
        self.named_sleeper(self.root / "codex-linux")
        self.type_in_new_window("proj/feat1", f"{self.root}/codex-linux 300")
        codex = {"kind": "codex", "title": "", "state": "unknown", "session": "", "pane": "1.0", "name": "", "short": "", "ref": "", "id": "", "by": {}}
        self.wait_for(lambda: agents()[1:] == [codex], "the other agent")
        self.write(".codex/session_index.jsonl", {"id": "a", "thread_name": "<b>Sort</b> the parser"})
        self.sh("tmux", "select-pane", "-t", f"={self.full('proj/feat1')}:1.0", "-T", "\u280b <b>Sort</b> the parser | proj")
        self.wait_for(lambda: agents()[1:] == [{**codex, "title": "<b>Sort</b> the parser"}], "its title")
        # A command that only names an agent is none.
        (self.root / "codex").write_text("")
        self.type_in_new_window("proj/feat1", f"tail -f {self.root}/codex")
        time.sleep(2)
        self.assertEqual(2, len(agents()))
        # An agent outlives its pane.
        self.sh("tmux", "kill-pane", "-t", pane)
        self.wait_for(lambda: ("claude", "") in [(a["kind"], a["pane"]) for a in agents()], "the agent without a pane")
        # herdr-core runs and does not answer: the agents are those seen last, and the page is told so.
        unsure, seen = lambda: json.loads(self.request("GET", "/state")[2])["unsure"], agents()
        self.assertEqual("", unsure())
        self.silence_hc()
        self.wait_for(unsure, "the doubt")
        self.assertEqual(seen, agents())

    @real_server
    def test_an_agents_files_carry_the_title_its_session_has(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")
        for who, session in (("codex", "aaaaaaaa-1"), ("claude", "bbbbbbbb-2"), ("codex", "../../x"), ("cursor", "cccccccc-3")):
            self.dev("web", "share", "a.txt", "--from", who, "--session", session, cwd=wt)
        titles = lambda: [e.get("title") for e in json.loads(self.request("GET", "/proj/feat/log")[2])]
        self.assertEqual([None] * 4, titles())
        self.write(".codex/session_index.jsonl", {"id": "aaaaaaaa-1", "thread_name": "old"}, {"id": "aaaaaaaa-1", "thread_name": "new\x1b\u202e name"})
        folder = re.sub(r"[^A-Za-z0-9]", "-", str(wt))
        self.write(f".claude/projects/{folder}/bbbbbbbb-2.jsonl", {"type": "custom-title", "customTitle": "given"},
                   {"type": "user"}, {"type": "ai-title", "aiTitle": "made"})
        self.wait_for(lambda: titles() == ["new name", "given", None, None], "the titles")
        self.assertNotIn("title", self.shared(wt)[0])

    @real_server
    def test_an_agents_files_carry_the_name_it_has_now_or_had_last(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")
        name = self.start_agent(self.pane_of("proj/feat"))
        say = lambda text: self.sh("herdr-core", "send", name, text, env=self.hc_env())
        share = f"{sys.executable} {DEV} web share a.txt"
        say(f"run {share}; {share} --from reviewer")
        self.wait_for(lambda: (wt / ".dev/ran_0.txt").exists(), "both files")
        entry, other = self.shared(wt)
        self.assertEqual((self.hc_live()[0]["labels"]["dev.id"], "proj-claude-feat-1"), (entry["agent"], entry["by"]))
        self.assertNotIn("agent", other)
        names = lambda: [e.get("by") for e in json.loads(self.request("GET", "/proj/feat/log")[2])]
        self.log_of(wt, entry, {**entry, "agent": "f" * 16, "by": "proj-codex-of-another-machine"}, {**entry, "agent": ["x"]})
        say("title Sort the parser")
        self.wait_for(lambda: self.tree()["proj/feat"]["agents"][0]["title"], "the title")
        now = ["proj-claude-sort-the-parser", "proj-codex-of-another-machine", "proj-claude-feat-1"]
        self.assertEqual(now, names())
        self.assertEqual(["sort-the-parser", "proj-codex-of-another-machine", "feat-1"],
                         [e.get("by_short") for e in json.loads(self.request("GET", "/proj/feat/log")[2])])
        self.sh("herdr-core", "kill", name, env=self.hc_env(), check=False)
        self.wait_for(lambda: not self.hc_live(), "it to end")
        self.assertEqual(now, names())

    def test_a_file_has_the_name_its_agent_had_then_though_nothing_listed_the_agent(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")
        name = self.start_agent(self.pane_of("proj/feat"))
        for text in ("title Sort the parser", f"run {sys.executable} {DEV} web share a.txt"):
            self.sh("herdr-core", "send", name, text, env=self.hc_env())
        self.wait_for(lambda: (wt / ".dev/ran_0.txt").exists(), "the file")
        self.assertEqual("proj-claude-sort-the-parser", self.shared(wt)[0]["by"])
        self.sh("herdr-core", "kill", name, env=self.hc_env(), check=False)
        self.dev("wt", "ls", "-l")
        self.assertIn("proj-claude-sort-the-parser", (self.home / ".local/share/dev-cli/agents.jsonl").read_text())

    def test_a_terminal_title_is_read_for_the_task_it_names(self):
        sys.path.insert(0, str(DEV.parent))
        self.addCleanup(sys.path.remove, str(DEV.parent))
        from common.names import task_in
        for title, task in (
                ("\u2733 Fix the login", "Fix the login"), ("\u280b proj", ""), ("\u2733 Claude Code", ""),
                ("OC | Sort the parser", "Sort the parser"), ("\u2839 Review the plan | proj", "Review the plan"),
                ("[ ! ] Action Required | proj", ""), ("codex", ""), ("codex resume 0199-ab", ""), ("me@host: ~/x", ""),
                ("~/proj", ""), ("Port a - b - Claude", "Port a - b"), ("#12: broken link", "#12: broken link"),
                ("codex review of the API", "codex review of the API"), ("(draft) notes", "(draft) notes"),
                ("a\x07\u202e\nb", "a b"), ("x" * 500, "x" * 119 + "\u2026"), ("", ""), ("- | *", "")):
            with self.subTest(title=title):
                self.assertEqual(task, task_in(title, {"proj", "feat"}))

    def log_of(self, folder, *lines):
        """The folder's .dev/share/log.jsonl, of lines and of entries as JSON."""
        log = folder / ".dev/share/log.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join((line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines))

    @real_server
    def test_a_shared_file_named_part_stays_and_one_being_written_is_not_served(self):
        self.dev("wt", "open", "feat")
        share = self.wt("feat") / ".dev/share"
        (self.root / "data.part").write_text("precious")
        self.dev("web", "share", str(self.root / "data.part"), cwd=self.wt("feat"))
        [kept] = share.glob("*-data.part")
        os.utime(kept, (1, 1))
        left = share / f".{kept.name}.part"
        left.write_text("half")
        self.assertEqual(404, self.request("GET", f"/proj/feat/files/{left.name}")[0])
        os.utime(left, (1, 1))
        self.request("POST", "/proj/feat/upload?name=b.txt", body=b"b")
        self.assertEqual("precious", kept.read_text())
        self.assertFalse(left.exists())
        self.assertEqual(b"precious", self.request("GET", f"/proj/feat/files/{kept.name}")[2])

    @real_server
    def test_an_address_is_one_worktrees_whoever_else_has_its_folder_name(self):
        self.dev("wt", "open", "feat")
        other = self.root / "elsewhere/feat"
        self.git("worktree", "add", "-q", "-b", "other", str(other))
        entry = lambda name: {"file": name, "time": "2026-01-01T00:00:00+0000"}
        self.log_of(self.wt("feat"), entry("dev.txt"))
        self.log_of(other, entry("other.txt"))
        for name in ("my.app", "my-app"):
            self.sh("git", "clone", "-q", "origin.git", name)
            self.git("config", "dev.name", name, where=self.root / name)  # Which dev would not give the second.
            self.dev("wt", "open", "one", cwd=self.root / name)
            if name == "my.app":
                self.dev("wt", "close", "one", cwd=self.root / name)
        self.dev("wt", "open", "two", cwd=self.root / "my-app")
        # Listed again since: my-app/one is one worktree's, the open session's.
        self.wait_for(lambda: {"my-app", "my-app/one", "my-app/two"} <= set(self.tree()), "the repositories")

        def rows():
            repos = json.loads(self.request("GET", "/state")[2])["repos"]
            return [(w["name"], w["label"], w["open"]) for r in repos for w in r["worktrees"]]

        self.wait_for(lambda: ("my-app/one", "one", True) in rows(), "the branch of the open one")
        names = [name for name, _, _ in rows()]
        self.assertEqual(sorted(set(names)), sorted(names))
        self.assertEqual([("proj/feat", "feat", True)], [row for row in rows() if row[0] == "proj/feat"])
        self.assertNotIn("other", [label for _, label, _ in rows()])
        served = lambda: [e["file"] for e in json.loads(self.request("GET", "/proj/feat/log")[2])]
        self.assertEqual(["dev.txt"], served())
        self.dev("wt", "close", "feat")
        self.wait_for(lambda: ("proj/feat", "feat", False) in rows(), "the session to show closed")
        self.assertEqual(["dev.txt"], served())
        # A session of that name in another folder has the address, and the closed worktree is not shown as open.
        self.sh("tmux", "new-session", "-d", "-s", "dz proj/feat", "-c", str(other))
        self.wait_for(lambda: [row[2] for row in rows() if row[0] == "proj/feat"] == [True], "the other session")
        self.assertEqual(["other.txt"], served())

    @real_server
    def test_odd_lines_in_a_log_are_left_out_of_every_answer(self):
        self.dev("wt", "open", "feat")
        good = {"file": "good.txt", "time": "2026-01-01T00:00:00+0000", "from": "claude", "session": ["a"], "size": "x"}

        def strict(text):
            return json.loads(text, parse_constant=lambda name: self.fail(f"{name} is no JSON"))

        self.log_of(self.wt("feat"), {"file": "a.txt", "time": 5}, '{"file": NaN, "time": "x"}', "[" * 200000, "3", "null", "{",
                    '{"file": "b.txt", "time": "x", "size": NaN}', '{"file": "c.txt", "time": "x", "size": 1e999}',
                    '{"file": "d.txt", "time": "x", "size": -Infinity}', '{"time": "x"}', good, '{"a":' * 100000)
        self.wait_for(lambda: len(json.loads(self.request("GET", "/proj/feat/log")[2])) == 1, "the one entry to be counted")
        self.assertEqual([{**good, "gone": True}], strict(self.request("GET", "/proj/feat/log")[2]))
        # The agents' own files can be as odd.
        self.write(".codex/session_index.jsonl", {"id": ["x"], "thread_name": "a"}, {"id": "aaaaaaaa-1", "thread_name": 5})
        self.log_of(self.wt("feat"), {**good, "from": "codex", "session": "aaaaaaaa-1"})
        self.assertEqual(200, self.request("GET", "/proj/feat/log")[0])

    @real_server
    def test_a_git_that_hangs_keeps_no_page_waiting(self):
        self.dev("wt", "open", "feat")
        self.assertIn("proj/feat", self.tree())
        self.request("GET", "/proj/feat/log")
        git = self.root / "bin/git"
        git.write_text("#!/bin/sh\nexec sleep 60\n")
        git.chmod(0o755)
        time.sleep(10.5)  # Until the worktrees are to be listed again.
        pid, took = self.server_pid(), []
        for _ in range(3):
            for path in ("/state", "/proj/feat/log", "/state"):
                start = time.monotonic()
                self.assertEqual(200, self.request("GET", path)[0])
                took.append(time.monotonic() - start)
            time.sleep(1.6)
        self.assertLess(max(took), 1)
        self.assertEqual({"proj", "proj/feat"}, set(self.tree()))
        self.assertEqual(1, len(self.sh("pgrep", "-P", str(pid), "-f", "sleep 60").stdout.split()))
        git.unlink()
        self.sh("pkill", "-P", str(pid), "-f", "sleep 60")

    @real_server
    def test_a_share_folder_that_is_a_link_is_neither_served_nor_written(self):
        self.dev("wt", "open", "feat")
        secret = self.root / "secret"
        secret.mkdir()
        (secret / "key").write_text("KEY")
        (secret / "log.jsonl").write_text('{"file": "key", "time": "x"}\n')
        (self.wt("feat") / ".dev/share").symlink_to(secret)
        self.assertEqual(404, self.request("GET", "/proj/feat/files/key")[0])
        self.assertEqual(b"[]", self.request("GET", "/proj/feat/log")[2])
        self.assertEqual(409, self.request("POST", "/proj/feat/upload?name=x", body=b"x")[0])
        self.assertIn("is a link", self.dev("web", "share", str(secret / "key"), cwd=self.wt("feat"), ok=False))
        self.assertEqual({"key", "log.jsonl"}, {file.name for file in secret.iterdir()})

    @real_server
    def test_a_config_that_is_wrong_is_named_and_addresses_go_on_working(self):
        self.dev("wt", "open", "feat")
        config = self.home / ".config/dev-cli/share.json"
        for wrong, said in (("[]", "not an object"), ('{"url": 5}', "url"), ('{"url": "share.example.test"}', "url"),
                            ('{"url": "https://[bad"}', "url"), ('{"port": "x"}', "port"), ('{"port": 99999}', "port"),
                            ('{"port": true}', "port"), ('{"hosts": "a.example.test"}', "hosts"), ('{"hosts": [1]}', "hosts"), ("{", "Expecting")):
            with self.subTest(wrong=wrong):
                config.write_text(wrong)
                self.assertEqual(200, self.request("GET", "/state")[0])
                self.assertEqual(200, self.request("GET", "/state", headers={"Host": "laptop.local"})[0])
                self.assertEqual(421, self.request("GET", "/state", headers={"Host": "a.example.test"})[0])
                said_now = self.dev("web", "url", cwd=self.wt("feat"), ok=False)
                self.assertIn(said, said_now)
                self.assertIn("share.json", said_now)

    @real_server
    def test_a_dozen_pages_polling_at_once_are_answered_at_once(self):
        for name in ("a1", "b2", "c3"):
            self.dev("wt", "open", name)
        took, stop = [], time.monotonic() + 4

        def page(name):
            while time.monotonic() < stop:
                start = time.monotonic()
                for path in ("/state", f"/proj/{name}/log"):
                    self.assertEqual(200, self.request("GET", path)[0])
                took.append(time.monotonic() - start)
                time.sleep(0.2)  # Ten times as often as the page does.

        threads = [threading.Thread(target=page, args=(name,)) for name in ("a1", "b2", "c3") * 4]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertGreater(len(took), 36)
        self.assertLess(sorted(took)[len(took) // 2], 0.5)
        self.assertLess(max(took), 3)

    def sign_in(self, password, **headers):
        """(status, the cookie as a browser sends it back, the whole Set-Cookie) of signing in."""
        status, got, _ = self.request("POST", "/login", headers=headers, body=password.encode())
        cookie = got.get("Set-Cookie", "")
        return status, {"Cookie": cookie.partition(";")[0]}, cookie

    @real_server
    def test_with_a_password_nothing_is_had_without_signing_in(self):
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        (wt / "a.txt").write_text("a")
        file = self.dev("web", "share", "a.txt", cwd=wt).strip().rpartition("#")[2]
        self.assertEqual(200, self.request("GET", "/state")[0])
        self.login("correct horse")
        paths = ("/", "/state", "/proj/feat/", "/proj/feat", "/proj/feat/log", f"/proj/feat/files/{file}", "/proj/feat/terminal",
                 "/proj/gone/", "/nothing/at/all")
        for headers in ({}, {"Cookie": "dev_login="}, {"Cookie": "dev_login=9999999999."}, {"Cookie": "dev_login=\u00b2.x".encode().decode("latin-1")}):
            # The same for what is there and what is not.
            [(status, _)] = {self.request("GET", path, headers=headers)[::2] for path in paths}
            self.assertEqual(401, status)
        status, _, body = self.request("GET", "/proj/feat/", headers={"Accept": "text/html"})
        self.assertEqual((401, True), (status, b'type="password"' in body))
        self.assertEqual(401, self.request("POST", "/proj/feat/upload?name=x", body=b"x")[0])
        self.assertEqual(403, self.sign_in("wrong horse")[0])
        self.assertEqual(403, self.sign_in("correct horse", Origin="https://evil.example")[0])
        status, signed, cookie = self.sign_in("correct horse")
        self.assertEqual(200, status)
        self.assertRegex(cookie, r"^dev_login=\d+\.[0-9a-f]{64}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax$")
        self.assertEqual([200, 200, 200, 200], [self.request("GET", path, headers=signed)[0]
                                                for path in ("/", "/state", "/proj/feat/", f"/proj/feat/files/{file}")])
        # What it says of when it ends is under its seal.
        later = {"Cookie": re.sub(r"=\d+", lambda found: f"={int(found[0][1:]) + 9}", signed["Cookie"])}
        self.assertEqual(401, self.request("GET", "/", headers=later)[0])
        self.assertEqual(404, self.request("GET", "/nothing/at/all", headers=signed)[0])

    def test_few_wait_to_sign_in_and_one_address_leaves_room_for_the_others(self):
        looked, slept, said, go = [], [], [], threading.Event()

        def matches(given, found):
            looked.append(given)
            self.assertTrue(go.wait(20))
            return given == found

        def guess(given, address):
            thread = threading.Thread(target=lambda: said.append((given, guesses.right(given, "right", address))))
            thread.start()
            self.addCleanup(thread.join)
            return thread

        guesses = fresh("web.server", matches=matches, time=but(time, sleep=slept.append)).Guesses()
        self.addCleanup(go.set)
        waiting = [guess("wrong", address) for address in ["one"] * 3 + ["two"] * 3]
        self.wait_for(lambda: len(guesses.waiting) == 6, "six to wait")
        self.assertIsNone(guesses.right("right", "right", "one"))  # At once, right or not.
        waiting += [guess("right", "me"), guess("wrong", "three")]
        self.wait_for(lambda: len(guesses.waiting) == 8, "eight to wait")
        self.assertIsNone(guesses.right("right", "right", "four"))
        self.assertEqual(["wrong"], looked)  # One at a time.
        go.set()
        for thread in waiting:
            thread.join()
        self.assertEqual([("right", True), *[("wrong", False)] * 7], sorted(said))
        self.assertEqual(7, len(slept))
        self.assertTrue(guesses.right("right", "right", "one"))

    @real_server
    def test_who_signs_in_through_a_proxy_here_is_told_apart_by_what_it_adds(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")

        def flooded(header, me):
            """What signing in as me says while others do from elsewhere, header(n) what the proxy passes on of the nth."""
            stop, turned_away = threading.Event(), threading.Event()

            def wrong(n):
                while not stop.is_set():
                    if self.request("POST", "/login", headers=header(n), body=b"wrong horse")[0] == 429:
                        turned_away.set()
                    time.sleep(0.05)  # Else they take the processor from the server.

            many = [threading.Thread(target=wrong, args=(n,)) for n in range(8)]
            for thread in many:
                thread.start()
            try:
                self.assertTrue(turned_away.wait(20))
                return {self.sign_in("correct horse", **me)[0] for _ in range(6)}
            finally:
                stop.set()
                for thread in many:
                    thread.join()

        other = lambda n: {"X-Forwarded-For": f"203.0.113.{n}, 198.51.100.9"}
        self.assertEqual({200}, flooded(other, {"X-Forwarded-For": "198.51.100.9, 192.0.2.4"}))
        # What the client itself wrote stands before what the proxy added.
        self.assertIn(429, flooded(other, {"X-Forwarded-For": "192.0.2.4, 198.51.100.9"}))

    def test_what_is_said_of_an_address_counts_from_this_machine_alone(self):
        whose = fresh("web.server").Handler.whose
        for peer, own, said, counted in (
                ("127.0.0.1", "127.0.0.1", ["192.0.2.4"], "192.0.2.4"), ("198.51.100.1", "198.51.100.1", ["192.0.2.4"], "192.0.2.4"),
                ("127.0.0.1", "127.0.0.1", ["192.0.2.4, 192.0.2.5", "192.0.2.6,2001:db8::1"], "2001:db8::1"),
                ("127.0.0.1", "127.0.0.1", [], "127.0.0.1"), ("127.0.0.1", "127.0.0.1", ["192.0.2.4, unknown"], "127.0.0.1"),
                ("198.51.100.7", "198.51.100.1", ["192.0.2.4"], "198.51.100.7")):
            headers = http.client.HTTPMessage()
            for line in said:
                headers.add_header("X-Forwarded-For", line)
            asked = types.SimpleNamespace(client_address=(peer, 1), headers=headers, connection=types.SimpleNamespace(getsockname=lambda: (own, 2)))
            self.assertEqual(counted, whose(asked), said)

    @real_server
    def test_nothing_is_served_until_a_password_is_set_or_dev_login_off_says_to_go_without(self):
        file = self.home / ".config/dev-cli/password"
        file.unlink()
        self.configure(f"http://127.0.0.1:{self.port}")
        self.assertNotIn("login", self.dev("wt", "open", "feat"))  # Nor does it ask for anything.
        (self.wt("feat") / "a.txt").write_text("secret")
        says = "the pages are closed until dev web password, run in a terminal on this machine, sets a password; dev web password --off opens them without one"
        link, said = self.dev("web", "share", "a.txt", cwd=self.wt("feat")).splitlines()
        self.assertEqual(f"dev: {says}", said)
        self.assertIn(says, self.dev("wt", "ls", "-l"))
        self.assertIn(says, self.dev("web", "share", "--curl", cwd=self.wt("feat"), ok=False))
        self.assertEqual("dev: no device is approved\n", self.dev("web", "devices"))
        asked = f"/proj/feat/files/{link.partition('#')[2]}"
        socket_ = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "x", "Sec-WebSocket-Version": "13"}

        def closed():
            for path, headers in (("/", {}), ("/state", {}), ("/proj/feat/", {}), ("/proj/feat/log", {}), (asked, {}), ("/proj/feat/terminal", socket_)):
                status, _, body = self.request("GET", path, headers=headers)
                self.assertEqual((401, says), (status, body.decode()), path)
            self.assertEqual(401, self.request("POST", "/proj/feat/upload?name=x", body=b"x")[0])
            status, _, body = self.request("POST", "/login", body=b"")
            self.assertEqual((409, f"{says}."), (status, body.decode()))
            page = self.request("GET", "/", headers={"Accept": "text/html"})[2].decode()
            self.assertEqual((True, False), ("<h1>Closed</h1>" in page, "<form" in page))

        closed()
        server = self.server_pid()
        self.login("correct horse")
        self.assertEqual(401, self.request("GET", "/state")[0])
        signed = self.sign_in("correct horse")[1]
        self.assertEqual((200, b"secret"), self.request("GET", asked, headers=signed)[::2])
        self.assertNotIn("closed until", self.dev("web", "url", cwd=self.wt("feat")))
        file.unlink()
        closed()
        self.assertEqual(401, self.request("GET", "/state", headers=signed)[0])
        self.assertIn("anyone who can reach port", self.dev("web", "password", "--off"))
        self.assertEqual((200, b"secret"), self.request("GET", asked)[::2])
        self.terminal("/proj/feat/terminal")
        self.wait_for(self.web_sessions, "the terminal")
        file.unlink()
        self.wait_for(lambda: not self.web_sessions(), "the terminal to end")
        closed()
        self.assertEqual(server, self.server_pid())

    @real_server
    def test_wrong_passwords_at_once_are_turned_away(self):
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        got = []
        many = [threading.Thread(target=lambda: got.append(self.request("POST", "/login", body=b"wrong horse"))) for _ in range(20)]
        for thread in many:
            thread.start()
        for thread in many:
            thread.join()
        self.assertEqual({403, 429}, {status for status, _, _ in got})
        self.assertIn(b"Try again shortly", next(body for status, _, body in got if status == 429))
        self.assertEqual(200, self.sign_in("correct horse")[0])

    @real_server
    def test_another_password_signs_every_browser_out_and_the_same_none(self):
        self.dev("wt", "open", "feat")
        self.terminal("/proj/feat/terminal")
        self.wait_for(self.web_sessions, "the terminal")
        self.login("correct horse")
        self.wait_for(lambda: not self.web_sessions(), "a terminal opened without a password to end")
        signed = self.sign_in("correct horse")[1]
        self.login("correct horse")
        self.assertEqual(200, self.request("GET", "/", headers=signed)[0])
        self.login("another one")
        self.assertEqual(401, self.request("GET", "/", headers=signed)[0])
        self.assertEqual(403, self.sign_in("correct horse")[0])
        # A file that cannot be read lets nobody in, and says what puts it right.
        (self.home / ".config/dev-cli/password").write_text("")
        self.assertEqual(401, self.request("GET", "/")[0])
        status, _, body = self.request("POST", "/login", body=b"another one")
        self.assertEqual((409, True), (status, b"dev web password sets the password again" in body))
        self.dev("web", "password", "--off")
        self.assertEqual(200, self.request("GET", "/")[0])

    @unittest.skipUnless(shutil.which("curl"), "needs curl")
    @real_server
    def test_with_a_password_share_curl_has_a_key_that_only_sends(self):
        self.configure(f"http://127.0.0.1:{self.port}")
        self.dev("wt", "open", "feat")
        self.login("correct horse")
        wt = self.wt("feat")
        out = self.dev("web", "share", "--curl", cwd=wt)
        shot = self.root / "shot.png"
        shot.write_bytes(b"afar")
        self.sh("sh", "-c", out.replace("@FILE", f"@{shot}").replace("name=FILE", "name=shot.png"))
        self.assertEqual(["shot.png"], [entry["name"] for entry in self.shared(wt)])
        key = {"Authorization": re.search("Bearer [0-9a-f]{64}", out)[0]}
        self.assertEqual([401, 401], [self.request("GET", path, headers=key)[0] for path in ("/", "/proj/feat/terminal")])
        # Nor does it lead out of the worktree, by a .dev that is a link.
        (wt / ".dev").rename(wt / "kept")
        (outside := self.root / "outside").mkdir()
        (wt / ".dev").symlink_to(outside)
        self.assertEqual(409, self.request("POST", "/proj/feat/upload?name=x", headers=key, body=b"x")[0])
        self.assertEqual([], list(outside.iterdir()))
        (wt / ".dev").unlink()
        (wt / "kept").rename(wt / ".dev")
        self.login("another one")
        self.assertEqual(401, self.request("POST", "/proj/feat/upload?name=x", headers=key, body=b"x")[0])

    @unittest.skipUnless(shutil.which("curl"), "needs curl")
    @real_server
    def test_share_curl_prints_a_command_that_sends_a_file_as_me(self):
        self.configure(f"http://127.0.0.1:{self.port}")
        self.dev("wt", "open", "feat")
        wt = self.wt("feat")
        out = self.dev("web", "share", "--curl", cwd=wt)
        self.assertEqual("curl --data-binary @FILE \\\n"
                         f"  'http://127.0.0.1:{self.port}/proj/feat/upload?name=FILE'\n", out)
        laptop = self.root / "laptop shot.png"
        laptop.write_bytes(b"\x89PNG from afar")
        self.sh("sh", "-c", out.replace("@FILE", f"@'{laptop}'").replace("name=FILE", "name=shot.png"))
        [entry] = self.shared(wt)
        self.assertEqual("me", entry["from"])
        self.assertEqual(b"\x89PNG from afar", (wt / ".dev/share" / entry["file"]).read_bytes())

    @real_server
    def test_an_upload_lands_in_dev_share_and_tmux_names_it(self):
        self.dev("wt", "open", "main")
        self.dev("wt", "open", "feat")
        self.attach("proj/feat")
        wt = self.wt("feat")
        status, headers, body = self.request("POST", "/proj/feat/upload?name=shot%20one.png&note=look%20here",
                                             body=b"\x89PNG data")
        self.assertEqual(200, status, body)
        [entry] = self.shared(wt)
        self.assertEqual(json.loads(body), entry)
        self.assertEqual({"time", "from", "file", "name", "size", "note"}, set(entry))
        self.assertEqual(("me", 9, "look here"), (entry["from"], entry["size"], entry["note"]))
        self.assertRegex(entry["file"], r"^\d{8}-\d{6}-shot_one\.png$")
        self.assertEqual(b"\x89PNG data", (wt / ".dev/share" / entry["file"]).read_bytes())
        self.assertEqual([entry], json.loads(self.request("GET", "/proj/feat/log")[2]))
        # The client on the session is told where it went; one on another session would not be.
        client = self.sh("tmux", "list-clients", "-F", "#{client_name}").stdout.strip()
        self.wait_for(lambda: f"{client} message: dev: you sent .dev/share/{entry['file']}"
                      in self.sh("tmux", "show-messages").stdout, "the message")
        self.request("POST", "/proj/upload?name=main.txt", body=b"m")
        time.sleep(0.5)
        self.assertNotIn("main.txt", self.sh("tmux", "show-messages").stdout)
        self.assertEqual(1, len(list((self.main / ".dev/share").glob("*-main.txt"))))
        # The file, served so it cannot run script as the page; a PDF without the sandbox Chrome would refuse.
        status, headers, body = self.request("GET", f"/proj/feat/files/{entry['file']}")
        self.assertEqual((200, b"\x89PNG data", "image/png"), (status, body, headers["Content-Type"]))
        self.assertEqual(("sandbox", "nosniff"), (headers["Content-Security-Policy"], headers["X-Content-Type-Options"]))
        self.request("POST", "/proj/feat/upload?name=r.pdf", body=b"%PDF")
        pdf = self.shared(wt)[-1]["file"]
        headers = self.request("GET", f"/proj/feat/files/{pdf}")[1]
        self.assertEqual("application/pdf", headers["Content-Type"])
        self.assertNotIn("Content-Security-Policy", headers)
        # HTML runs script, sandboxed with no network but the CDNs.
        self.request("POST", "/proj/feat/upload?name=v.html", body=b"<p>")
        html = self.shared(wt)[-1]["file"]
        csp = self.request("GET", f"/proj/feat/files/{html}")[1]["Content-Security-Policy"]
        self.assertTrue(csp.startswith("sandbox allow-scripts; default-src 'none';"), csp)
        self.assertNotIn("allow-same-origin", csp)
        # Not the log, nothing outside .dev/share, nothing by a name it would not have given.
        (wt / ".dev/notes/secret.md").write_text("secret")
        for path in ("/proj/feat/files/log.jsonl", "/proj/feat/files/..%2Fnotes%2Fsecret.md",
                     "/proj/feat/files/%2E%2E", "/proj/feat/files/../notes/secret.md", "/proj%2Ffeat/",
                     "/proj%2Ffeat/log", "/proj/feat/files/", "/proj/feat/files/nope.png", "/proj/feat/upload"):
            with self.subTest(path=path):
                self.assertEqual(404, self.request("GET", path)[0])
        self.assertEqual(404, self.request("POST", "/proj%2Ffeat/upload?name=x", body=b"x")[0])
        # A body without its length is refused, and leaves nothing behind.
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.putrequest("POST", "/proj/feat/upload?name=x")
        connection.endheaders()
        self.assertEqual(411, connection.getresponse().status)
        connection.close()
        self.assertEqual(3, len(self.shared(wt)))
        self.assertEqual([], list((wt / ".dev/share").glob("*.part")))


if __name__ == "__main__":
    unittest.main()
