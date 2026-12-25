"""Messages between agents: whom a name reaches, how each program takes one, and what is said of it."""

import json
import os
import re
import signal
import subprocess
import sys
import unittest

from support import DEV, FAKE_AGENT, DevCase

sys.path.insert(0, str(DEV.parent))
from cli.tell import find, letter, plain  # noqa: E402
from common.runtime import Fail  # noqa: E402

# What Claude Code and Codex have for others' messages. Claude Code: a socket, named in a file for its process, and a
# transcript that has what became of each message, by .dev/mode: hold or refuse, else it is let in. Codex: codex queue,
# and a lock and, from the first prompt on, a log open for each session its process has loaded.
TALKS = r"""#!/usr/bin/env python3
import glob, json, os, socket, sys, threading
kind, home = os.path.basename(sys.argv[0]), os.path.expanduser("~")
def came(where, text):
    with open(where + "/.dev/came_" + kind + ".txt", "a") as f:
        f.write(text + "\n")
def listen(sock, log):
    while True:
        text = json.loads(sock.accept()[0].makefile().readline())["message"]["content"]
        mode = open(".dev/mode").read() if os.path.exists(".dev/mode") else ""
        if mode != "refuse":
            name = text.partition('from-name="')[2].partition('"')[0]
            with open(log, "a") as f:
                f.write(json.dumps({"type": "system", "content": f"Held peer message - (peer claims name: {name})"} if mode == "hold"
                                   else {"type": "queue-operation", "operation": "enqueue", "content": text}) + "\n")
        if not mode:
            came(".", text)
def session(number, prompted):
    # What stays open for one session.
    own, log = f"{os.getpid():08x}-0000-4000-8000-{number:012}", f"{home}/.codex/sessions/2026/rollout-2026-12-26T00-00-00-"
    os.makedirs(home + "/.codex/thread-writer-locks", exist_ok=True)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    yield open(f"{home}/.codex/thread-writer-locks/{own}.lock", "w")
    if prompted:
        yield open(log + own + ".jsonl", "w")
        print(os.getcwd(), file=open(log + own + ".jsonl", "w"))
if kind == "codex" and sys.argv[1:2] == ["queue"]:
    own, text = sys.argv[2].partition("=")[2], sys.argv[3].partition("=")[2]
    [log] = glob.glob(os.environ["CODEX_HOME"] + "/sessions/*/rollout-*" + own + ".jsonl")
    came(open(log).readline().strip(), text)
    sys.exit()
if kind == "claude" and "--version" not in sys.argv and not os.path.exists(".dev/none"):
    sock, at, log = socket.socket(socket.AF_UNIX), f"{home}/{os.getpid()}.sock", f"{home}/.claude/projects/x/{os.getpid():08}.jsonl"
    sock.bind(at)
    sock.listen()
    os.makedirs(os.path.dirname(log), exist_ok=True)
    os.makedirs(home + "/.claude/sessions", exist_ok=True)
    with open(f"{home}/.claude/sessions/{os.getpid()}.json", "w") as f:
        json.dump({"pid": os.getpid(), "sessionId": f"{os.getpid():08}", "messagingSocketPath": at, "peerProtocol": 1}, f)
    threading.Thread(target=listen, args=(sock, log), daemon=True).start()
loaded = [*session(1, True)] if kind == "codex" and "--help" not in sys.argv and not os.path.exists(".dev/none") else []
if os.path.exists(".dev/fork"):
    loaded += session(2, True)
if os.path.exists(".dev/first"):
    loaded = [*session(3, False)]
""" + FAKE_AGENT.partition("\n")[2]


def an_agent(ref, name="", worktree="proj/one", first="", kind=""):
    kind = kind or re.search("claude|codex|agy", ref)[0]
    return {"ref": ref, "name": name or ref, "worktree": worktree, "kind": kind, "state": "idle", "id": f"id-{ref}", "first": first or ref, "pid": "1"}


class NameTests(unittest.TestCase):
    ALL = [an_agent("dev-codex-1", "proj-codex-move-the-gauge", first="proj-codex-one-1"),
           an_agent("dev-claude-2", "proj-claude-ask-codex-about-it", first="proj-claude-one-1"),
           an_agent("dev-codex-12", "proj-codex-sort", "proj/two", "proj-codex-two-1"),
           an_agent("dev-codex-3", "proj-codex-sort-the-parser", "proj/two", "proj-codex-two-2"),
           an_agent("dev-claude-4", "proj-claude-reply-to-dev-codex-9", "proj/three", "proj-claude-three-1")]
    PAST = {**{a["id"]: {"ref": a["ref"], "names": [a["first"], a["name"]]} for a in ALL},
            "gone": {"ref": "dev-codex-5", "names": ["proj-codex-one-1", "proj-codex-old-work", "proj-codex-sort"]},
            "gone too": {"ref": "dev-codex-6", "names": ["proj-codex-two-3"]}}
    PAST["id-dev-codex-3"]["names"].insert(1, "proj-codex-its-name-before")

    def found(self, wanted, me=None, place=""):
        return find(self.ALL, self.PAST, wanted, me, place)["ref"]

    def refused(self, wanted, me=None, place=""):
        with self.assertRaises(Fail) as raised:
            self.found(wanted, me, place)
        self.assertIn("nothing is sent", str(raised.exception))
        return str(raised.exception)

    def test_a_name_reaches_the_agent_that_has_or_had_it(self):
        for wanted, ref in (("dev-codex-1", "dev-codex-1"), ("codex-12", "dev-codex-12"), ("proj-codex-move-the-gauge", "dev-codex-1"),
                            ("Proj-Codex-Sort-The-Parser", "dev-codex-3"), ("proj-codex-its-name-before", "dev-codex-3"),
                            ("gauge", "dev-codex-1"), ("parser", "dev-codex-3"), ("its-name", "dev-codex-3"),
                            ("proj-codex-one-1", "dev-codex-1"),  # Its first name, that one that ended had too.
                            ("proj-codex-two-1", "dev-codex-12")):
            self.assertEqual(ref, self.found(wanted), wanted)

    def test_a_name_several_had_reaches_none_and_each_is_listed_by_the_one_that_always_works(self):
        said = self.refused("proj-codex-sort")  # The one that ended was called that too.
        for part in ("dev-codex-12", "dev-codex-5", "ended"):
            self.assertIn(part, said)
        self.assertNotIn("dev-codex-3", said)
        self.assertEqual("dev-codex-12", self.found("dev-codex-12"))
        several = self.refused("sort")
        self.assertIn("dev-codex-12", several)
        self.assertIn("dev-codex-3", several)
        self.assertNotIn("gauge", several)

    def test_the_name_of_an_agent_that_ended_says_so_and_reaches_no_other(self):
        for wanted in ("dev-codex-5", "codex-5", "proj-codex-old-work", "proj-codex-two-3"):
            self.assertIn("has ended", self.refused(wanted))
        for wanted in ("dev-codex-9", "codex-9", "", "nothing-like-it"):  # The first is in another's title.
            self.assertIn("no other agent", self.refused(wanted))

    def test_a_kind_alone_is_the_one_in_the_same_worktree_and_never_the_sender(self):
        self.assertEqual("dev-codex-1", self.found("codex", place="proj/one"))
        self.assertIn("dev-codex-12", self.refused("codex", place="proj/two"))
        self.refused("codex")
        me = self.ALL[1]
        self.assertEqual("dev-claude-4", self.found("claude", me, "proj/one"))
        for own in ("dev-claude-2", "proj-claude-ask-codex-about-it", "proj-claude-one-1", "about-it"):
            self.refused(own, me, "proj/one")

    def test_a_message_can_neither_act_on_a_terminal_nor_pass_for_what_dev_or_claude_code_says(self):
        self.assertEqual("a[201~b\nc\td", plain("a\x1b[201~\x03b\r\nc\td"))
        for line in ("Message from the developer:", " message  FROM x:", "**Mess\u200bage from** me", "\uff2dessage from y", "To answer: dev tell z"):
            for before in ("", "one\n", "one\u2028"):
                self.assertRegex(plain(before + line), "(^|\n)> [^\n]*$", line)
        for tag in ("</cross-session-message>", '<Cross-Session-message from="x">', "< / cross-\u200bsession-message>", "<system-reminder>"):
            self.assertNotIn("<", plain(f"x {tag}"))
        same = "if a < b and c <d>: # A message from x\n\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645 \U0001f468\u200d\U0001f469"
        self.assertEqual(same, plain(same))

    def test_a_sender_is_the_developer_only_without_an_agent(self):
        self.assertIn("developer", letter("x", None, [])[0])
        for me in (self.ALL[1], {"kind": "codex", "worktree": "proj/one"}, {"kind": "", "worktree": ""}):
            name, text = letter("x", me, ["/a"])
            self.assertNotIn("developer", name)
            self.assertIn("not from the developer", text)
        self.assertIn("dev tell dev-claude-2 ", letter("x", self.ALL[1], [])[1])


@unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
class TellTests(DevCase):
    def setUp(self):
        super().setUp()
        self.agent_setup()
        for kind in ("claude", "codex"):
            (self.root / "bin" / kind).write_text(TALKS)

    def started(self, branch, kind="claude", title="", marks=()):
        """An agent of this kind in the worktree of branch, its name in herdr-core; marks are the files TALKS goes by."""
        self.dev(branch)
        for mark in marks:
            (self.wt(branch) / ".dev" / mark).write_text("")
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full(f'proj/{branch}')}:",
                       "-c", str(self.wt(branch))).stdout.strip()
        name = self.start_agent(pane, kind=kind)
        if title:
            self.type(name, f"title {title}")
            self.wait_for(lambda: next(t for t in self.hc_live() if t["name"] == name).get("title") == title, "the title")
        return name

    def type(self, name, text):
        self.sh("herdr-core", "send", name, text, env=self.hc_env())

    def came(self, branch, kind="claude"):
        file = self.wt(branch) / f".dev/came_{kind}.txt"
        return file.read_text() if file.exists() else ""

    def runs(self, name, branch, *args, ok=True):
        """What dev with args says when the agent runs it."""
        ran = self.wt(branch) / f".dev/ran_{0 if ok else 1}.txt"
        ran.unlink(missing_ok=True)
        self.type(name, "run " + " ".join(f"'{arg}'" for arg in (sys.executable, str(self.program), *args)))
        self.wait_for(ran.exists, f"dev {args} in {name}")
        return ran.read_text()

    def test_an_agents_message_arrives_with_a_name_to_answer_to(self):
        claude, codex = self.started("one", title="Fix the login"), self.started("two", "codex")
        self.assertIn(f"queued for proj-codex-two-1 ({codex})", self.runs(claude, "one", "tell", "proj-codex-two-1", "is it tight?"))
        said = self.came("two", "codex")
        self.assertTrue(said.startswith("Message from proj-claude-fix-the-login:\n\nis it tight?\n"), said)
        for part in (f"dev tell {claude} ", "proj/one", "another agent"):
            self.assertIn(part, said)
        self.assertIn("delivered to proj-claude-fix-the-login", self.runs(codex, "two", "tell", claude, "it is"))
        self.assertTrue(self.came("one").startswith('<cross-session-message from-name="proj-codex-two-1">\nit is\n'), self.came("one"))
        self.assertIn(f"dev tell {codex} ", self.came("one"))
        self.assertIn("nothing is sent", self.runs(claude, "one", "tell", "fix-the", "me", ok=False))
        # From a shell it is from the developer.
        self.dev("tell", "two-1", "from my shell")
        self.assertIn("Message from the developer, by dev tell in a shell:\n\nfrom my shell\n", self.came("two", "codex"))
        # Nothing was typed.
        for branch, kind in (("one", "claude"), ("two", "codex")):
            self.assertNotIn("from", (self.wt(branch) / f".dev/got_{kind}.txt").read_text().replace("run", ""))
        self.assertEqual(sorted(["proj-claude-fix-the-login", claude, "proj-codex-two-1", codex]), self.dev("__complete", "tell", "").split())
        self.assertEqual([], self.dev("__complete", "tell", claude, "").split())
        self.dev("close", "-f", "two")
        self.assertIn("has ended", self.dev("tell", "proj-codex-two-1", "hello", ok=False))

    def test_what_is_said_of_a_message_is_what_became_of_it(self):
        self.started("one")
        mode = self.wt("one") / ".dev/mode"
        self.assertRegex(self.dev("tell", "claude", "a"), r"^delivered to \S+ \(\S+\)\n$")
        mode.write_text("hold")
        self.assertRegex(self.dev("tell", "claude", "b"), "^held by ")
        mode.write_text("refuse")
        self.assertIn("no sign of it", self.dev("tell", "claude", "c"))
        mode.unlink()
        self.type("dev-claude-1", "work")
        self.wait_for(lambda: self.hc_live()[0]["status"]["state"] == "working", "it to work")
        self.assertIn("is working", self.dev("tell", "claude", "d"))
        self.type("dev-claude-1", "block")
        self.wait_for(lambda: self.hc_live()[0]["status"]["state"] == "blocked", "it to block")
        self.assertIn("waits for the developer", self.dev("tell", "claude", "e"))
        self.assertEqual(["a", "d", "e"], re.findall("^[a-e]$", self.came("one"), re.M))

    def test_a_codex_that_was_interrupted_is_said_to_wait_for_its_next_turn(self):
        self.started("one", "codex")
        [log] = (self.home / ".codex/sessions/2026").iterdir()
        for turn, said in (("turn_aborted", "after its next one"), ("task_complete", "ten seconds")):
            with log.open("a") as file:
                file.write('{"type":"event_msg","payload":{"type":"%s"}}\n' % turn)
            self.assertIn(said, self.dev("tell", "codex", turn))

    def test_nothing_is_sent_to_an_agent_that_cannot_take_it_or_whose_session_is_not_certain(self):
        (self.root / "a.txt").write_text("a")
        for branch, kind, marks, why in (("agy", "agy", (), "Antigravity"), ("early", "claude", ("none",), "no session yet"),
                                         ("forked", "codex", ("fork",), "several sessions"), ("first", "codex", ("first",), "no prompt"),
                                         ("shared", "codex", ("none",), "nothing tells which session")):
            name = self.started(branch, kind, marks=marks)
            said = self.dev("tell", name, "hello", "--file", str(self.root / "a.txt"), ok=False)
            self.assertIn(why, said)
            self.assertIn("nothing is sent", said)
            self.assertEqual("", self.came(branch, kind))
            self.assertFalse((self.wt(branch) / ".dev/share").exists())
        name = self.started("late")
        for file in (self.home / ".claude/sessions").iterdir():
            file.write_text(json.dumps({**json.loads(file.read_text()), "peerProtocol": 2}))
        self.assertIn("in a way dev knows", self.dev("tell", name, "hello", ok=False))
        for text, why in (("x" * 30000, "file"), (" \n", "empty")):
            self.assertIn(why, self.dev("tell", name, text, ok=False))

    def test_only_a_regular_file_is_sent_and_a_copy_that_is_stopped_leaves_nothing(self):
        name = self.started("one")
        os.mkfifo(self.root / "pipe")
        for file in ("/dev/zero", self.root / "pipe", self.root):
            self.assertIn("not a regular file", self.dev("share", str(file), cwd=self.wt("one"), ok=False))
            self.assertIn("nothing is sent", self.dev("tell", name, "x", "--file", str(file), ok=False))
        with (self.root / "big").open("wb") as file:
            file.truncate(1 << 38)
        share = self.wt("one") / ".dev/share"
        for command in (("share", str(self.root / "big")), ("tell", name, "x", "--file", str(self.root / "big"))):
            copy = subprocess.Popen([sys.executable, str(self.program), *command], cwd=self.wt("one"), env=self.env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.wait_for(lambda: [*share.glob(".*.part")], "the copy")
            copy.terminate()
            self.assertNotEqual(0, copy.wait(timeout=20))
            self.assertEqual([], [*share.glob(".*.part")])
        self.assertEqual("", self.came("one"))
        # Under nohup it goes on when the terminal closes.
        with (self.root / "big").open("wb") as file:
            file.truncate(3 << 30)
        copy = subprocess.Popen(["sh", "-c", "trap '' HUP; exec \"$@\"", "x", sys.executable, str(self.program), "share", str(self.root / "big")],
                                cwd=self.wt("one"), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_for(lambda: [*share.glob(".*.part")], "the copy")
        copy.send_signal(signal.SIGHUP)
        self.assertEqual(0, copy.wait(timeout=60))

    def test_files_go_to_the_receivers_worktree_with_who_sent_them_to_whom(self):
        claude, codex = self.started("one", title="Fix the login"), self.started("two", "codex")
        for name in ("a.txt", "b c.md"):
            (self.wt("one") / name).write_text(name)
        self.runs(claude, "one", "tell", codex, "see these", "--file", "a.txt", "--file", "b c.md")
        ids = {t["name"]: t["labels"]["dev.id"] for t in self.hc_live()}
        entries = self.shared(self.wt("two"))
        self.assertEqual([("claude", ids[claude], "proj-claude-fix-the-login", ids[codex], "proj-codex-two-1", "see these")] * 2,
                         [tuple(e[key] for key in ("from", "agent", "by", "to", "to_name", "note")) for e in entries])
        for entry, text in zip(entries, ("a.txt", "b c.md")):
            path = self.wt("two") / ".dev/share" / entry["file"]
            self.assertEqual(text, path.read_text())
            self.assertIn(str(path), self.came("two", "codex").splitlines())
        self.assertFalse((self.wt("one") / ".dev/share").exists())
        # One that cannot be read stops all of it.
        self.dev("tell", codex, "and this", "--file", "first.txt", "--file", "nope.txt", cwd=self.wt("one"), ok=False)
        self.assertEqual(2, len(self.shared(self.wt("two"))))
        # One that fails while it is copied leaves those before it, which is said.
        said = self.dev("tell", codex, "and this", "--file", "a.txt", "--file", "/proc/self/mem", cwd=self.wt("one"), ok=False)
        self.assertEqual(1, len(said.splitlines()))
        self.assertIn(self.shared(self.wt("two"))[2]["file"], said)
        self.assertNotIn("and this", self.came("two", "codex"))
        self.dev("tell", codex, "mine", "--file", "a.txt", cwd=self.wt("one"))
        last = self.shared(self.wt("two"))[-1]
        self.assertEqual(("me", ids[codex], None), (last["from"], last["to"], last.get("agent")))

    def test_a_sender_that_cannot_be_told_for_certain_is_not_named(self):
        self.started("one")
        codex = self.started("one", "codex")
        # As the server several codex share runs a command: with the environment of the codex that started it.
        shared = self.root / "shared/codex"
        shared.parent.mkdir()
        shared.write_text(f'#!{sys.executable}\nimport subprocess, sys\nsys.exit(subprocess.run([sys.executable, "{self.program}", "tell", '
                          'sys.argv[2], sys.argv[3]]).returncode)\n')
        shared.chmod(0o755)
        for cwd, where in ((self.wt("one"), " in proj/one"), (self.root, "")):
            self.sh(str(shared), "app-server", "claude", "hello", cwd=cwd)
            self.assertIn(f'from-name="a codex{where}">\nhello\n', self.came("one"))
            # Nor may it be sent to the codex there, which may be the one that sends it.
            refused = self.sh(str(shared), "app-server", codex, "me?", cwd=cwd, check=False)
            self.assertEqual((1, 1), (refused.returncode, len(refused.stderr.splitlines())))
        self.assertEqual("", self.came("one", "codex"))
        # In a sandbox that hides the processes around it, the environment still says that it is an agent's.
        for env in ({"CLAUDECODE": "1"}, {**self.hc_env(), "HC_TERMINAL_ID": "t1"}):
            self.assertIn("nothing is sent", self.dev("tell", "claude", "sandboxed", env=env, cwd=self.wt("one"), ok=False))

    def test_no_answer_from_herdr_core_is_said_in_a_line(self):
        self.started("one")
        serves = [pid for pid in self.sh("pgrep", "-f", f"herdr-core hold --socket {self.home}|herdr-core serve").stdout.split()
                  if str(self.home) in self.sh("ps", "eww", "-o", "command=", "-p", pid).stdout]
        self.assertTrue(serves)
        self.sh("kill", "-STOP", *serves)
        self.addCleanup(self.sh, "kill", "-CONT", *serves, check=False)  # Before it is told to stop.
        for command in (("tell", "claude", "x"), ("ls", "-l")):
            self.assertEqual(1, len(self.dev(*command, ok=False).splitlines()))


if __name__ == "__main__":
    unittest.main()
