"""What dev keeps on disk of the conversation each agent is in."""

import fcntl
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
import unittest

from support import DEV, DevCase, but, fresh

sys.path.insert(0, str(DEV.parent))

ONE, TWO, SIDE = (f"01a2cb69-c82{n}-75d0-87e1-3f28bda4325{n}" for n in range(3))
CUT = lambda own: own[:29] + "..."  # As Codex's title has it.
YOU = {"type": "user", "message": {"role": "user", "content": "fix the login"}}
# What Claude Code writes of /clear in the conversation that begins with it.
CLEAR = ({"type": "user", "isMeta": True, "message": {"content": "<local-command-caveat>The command below"}},
         {"type": "user", "message": {"content": "<command-name>/clear</command-name>"}})


class ConversationTests(DevCase):
    def setUp(self):
        super().setUp()
        self.agent_setup()

    def start(self, kind="claude", args=""):
        self.dev("wt", "open", "one")
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/one')}:", "-c",
                       str(self.wt("one"))).stdout.strip()
        name = self.start_agent(pane, kind=f"{kind} {args}")
        [self.terminal] = [terminal for terminal in self.hc_live() if terminal["name"] == name]
        self.pid, self.pane = self.terminal["pid"], pane

    def files(self):
        return sorted((self.home / ".local/share/dev-cli/conversations").glob("*"))

    def saved(self):
        return json.loads(self.files()[0].read_text()) if self.files() else {}

    def is_saved(self, **what):
        """Wait until the file has these."""
        self.wait_for(lambda: self.files() and {key: self.saved().get(key) for key in what} == what, f"{what}, not {self.saved()}")

    def last(self, own):
        self.wait_for(lambda: (self.saved().get("last") or {}).get("session") == own, f"{own} to be offered, not {self.saved()}")

    def claude(self, session, pid=0, **more):
        """Claude Code's record of its process, put in place at once as it does."""
        file = self.write(f".claude/sessions/{pid or self.pid}.new", {"pid": pid or self.pid, "sessionId": session,
                          "startedAt": self.terminal["created_ms"] + 9, "kind": "interactive", **more})
        file.replace(file.with_suffix(".json"))

    def said(self, session, *entries):
        self.write(f".claude/projects/-one/{session}.jsonl", {"type": "mode", "sessionId": session}, *entries)

    def title(self, *fields):
        self.sh("herdr-core", "send", self.terminal["name"], f"title {' | '.join(fields)}", env=self.hc_env())

    def codex_has(self, session, **meta):
        """A session of Codex with its lock and, when meta says what it is, its log."""
        self.write(f".codex/thread-writer-locks/{session}.lock")
        if meta:
            self.write(f".codex/sessions/2026/12/31/rollout-2026-12-31T09-00-00-{session}.jsonl",
                       {"type": "session_meta", "payload": {"id": session, "source": "cli", **meta}})

    def test_the_conversation_claude_code_is_in_is_saved_once_something_is_said_there(self):
        self.start(args="--model opus 'a prompt nobody else is to read'")
        self.is_saved(session=None, why="starting")
        self.claude(ONE)
        self.is_saved(session="", why="", kind="claude", worktree="proj/one", folder=str(self.wt("one")), ended=None,
                      args=["--model", "opus"], ref="dev-claude-1", id=self.terminal["labels"]["dev.id"])
        self.said(ONE)  # Which it can write before the first prompt.
        time.sleep(1.5)
        self.is_saved(session="")
        self.said(ONE, YOU)
        self.is_saved(session=ONE)
        self.said(TWO, *CLEAR)
        self.claude(TWO)
        self.is_saved(session="", last=None)
        self.said(TWO, *CLEAR, YOU)
        self.is_saved(session=TWO)
        self.assertEqual([0o600, 0o700], [os.stat(path).st_mode & 0o777 for path in (self.files()[0], self.files()[0].parent)])
        self.assertEqual(1, len(self.files()))

    def test_what_is_not_certain_is_said_with_the_last_that_was(self):
        self.start(args="--fork-session")
        self.claude(ONE)
        self.is_saved(session=None, why="fork")
        self.said(ONE, YOU)
        self.claude(ONE)
        self.is_saved(session=ONE)
        self.claude(ONE, parkedJobId="4de0a4b6")
        self.is_saved(session=None, why="background")
        self.last(ONE)
        # Until something is said in the one it goes on as, that is not on disk.
        self.write(".claude/jobs/4de0a4b6/state.json", {"sessionId": TWO, "movedFromSessionId": ONE})
        time.sleep(1.5)
        self.last(ONE)
        self.said(TWO, YOU)
        self.last(TWO)
        # The process that has it knows better, as after a /clear there; that of another job does not count.
        after = f"{TWO[:-1]}2"
        self.said(after, YOU)
        self.said(f"{TWO[:-1]}3", YOU)
        jobs = [subprocess.Popen(["claude", "99"], executable=shutil.which("sleep")) for _ in range(2)]
        for job in jobs:
            self.addCleanup(job.wait)
            self.addCleanup(job.kill)
        self.claude(f"{TWO[:-1]}3", pid=jobs[0].pid, kind="bg", jobId="99999999")
        self.claude(after, pid=jobs[1].pid, kind="bg", jobId="4de0a4b6", unwatched=True)
        self.last(after)
        self.is_saved(session=None)

    def test_a_claude_that_shows_a_session_in_the_background_offers_that(self):
        self.write(".claude/jobs/4de0a4b6/state.json", {"sessionId": TWO})
        self.said(TWO, YOU)
        self.start(args="attach 4de0a4b6")
        self.is_saved(session=None, why="background", args=["attach", "4de0a4b6"])
        self.last(TWO)

    def test_a_record_a_killed_process_of_the_same_number_left_is_not_taken(self):
        self.start()
        self.said(ONE, YOU)
        self.claude(ONE, startedAt=self.terminal["created_ms"] - 60_000)
        time.sleep(1.5)
        self.is_saved(session=None, why="starting")
        self.claude(ONE)
        self.is_saved(session=ONE)

    def test_the_conversation_of_an_agent_that_is_ended_stays_and_of_one_you_quit_goes(self):
        self.start()
        self.said(ONE, YOU)
        self.claude(ONE)
        self.is_saved(session=ONE)
        (self.home / f".claude/sessions/{self.pid}.json").unlink()  # As it does before it ends.
        self.title("x")
        time.sleep(1.5)
        os.kill(self.pid, signal.SIGTERM)
        self.wait_for(lambda: self.saved().get("ended"), "the end")
        self.is_saved(session=ONE, last=None)
        self.assertEqual(["exited", None, 15], [self.saved()["ended"][key] for key in ("reason", "exit_code", "signal")])
        [first] = self.files()
        self.start()
        self.wait_for(lambda: len(self.files()) == 2, "a file of its own")
        self.sh("tmux", "send-keys", "-t", self.pane, "C-d")
        self.wait_for(lambda: self.files() == [first], "none of the one that was quit")

    def test_an_agent_that_ended_as_herdr_core_was_replaced_was_not_quit(self):
        self.start()
        self.said(ONE, YOU)
        self.claude(ONE)
        self.is_saved(session=ONE)
        [first] = self.files()
        self.sh("tmux", "send-keys", "-t", self.pane, "C-d")
        self.wait_for(lambda: self.saved().get("ended"), "the end")
        time.sleep(1)  # For dev __quit to have seen which herdr-core it is.
        status = self.hc_said("server.status")
        for pid in (one["pid"] for one in (status, *status["holders"])):
            os.kill(pid, signal.SIGKILL)
        self.start()
        self.wait_for(lambda: len(self.files()) == 2, "the next agent's")
        time.sleep(6)
        self.assertIn(first, self.files())

    def test_what_dev_close_ends_stays(self):
        self.start()
        self.said(ONE, YOU)
        self.claude(ONE)
        self.is_saved(session=ONE)
        self.dev("wt", "close", "-f", "one")
        self.assertEqual([], self.hc_live())
        self.is_saved(session=ONE, args=[])

    def test_an_agent_whose_pane_was_closed_is_followed_again_from_another(self):
        self.start(args="--verbose")
        self.said(ONE, YOU)
        self.claude(ONE)
        self.is_saved(session=ONE)
        self.sh("tmux", "kill-pane", "-t", self.pane)
        time.sleep(0.5)
        self.is_saved(session=ONE, ended=None)
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/one')}:").stdout.strip()
        self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {self.program} __attach dev-claude-1", "Enter")
        self.said(TWO, YOU)
        self.claude(TWO)
        self.is_saved(session=TWO, args=["--verbose"])

    def test_codexs_conversation_is_the_one_whose_id_its_title_has(self):
        self.start("codex", "-s read-only")
        self.assertEqual(["--no-daemon", "-c", 'tui.terminal_title=["activity", "thread-name", "project-name", "thread-id"]',
                          "-s", "read-only"], self.terminal["argv"][1:])
        self.codex_has(ONE)
        self.title("proj", CUT(ONE))
        self.is_saved(session="", kind="codex", args=["-s", "read-only"])
        self.codex_has(ONE, thread_source="user")
        self.title("Fix it", "proj", CUT(ONE))
        self.is_saved(session=ONE)
        self.codex_has(SIDE, thread_source="tui_side_chat", forked_from_id=ONE)
        self.codex_has(TWO, thread_source="user", forked_from_id=ONE)
        self.title("Fix it", "proj", CUT(TWO))
        self.is_saved(session=TWO)
        self.title("Ask", "proj", CUT(SIDE))
        self.is_saved(session=ONE)
        self.title("Fix it", "proj")
        self.is_saved(session=None, why="title")
        self.last(ONE)

    def test_a_kind_dev_cannot_read_is_said_to_be_unknown(self):
        self.start("grok")
        self.is_saved(session=None, why="unknown", last=None)

    def agy_opens(self, *files):
        for file in files:
            (self.home / ".gemini/antigravity-cli" / file).parent.mkdir(parents=True, exist_ok=True)
            (self.home / ".gemini/antigravity-cli" / file).touch()
            self.sh("herdr-core", "send", self.terminal["name"], f"open {self.home}/.gemini/antigravity-cli/{file}", env=self.hc_env())

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
    def test_antigravitys_is_the_one_whose_lock_it_holds_whatever_else_it_has_loaded(self):
        self.start("agy", "--mode plan -i 'a prompt nobody else is to read'")
        self.is_saved(session=None, why="starting", args=["--mode", "plan"])  # Nothing shows that this is Antigravity itself.
        self.agy_opens("conversation_summaries.db")
        self.is_saved(session="", why="")
        self.agy_opens(f"conversations/{TWO}.db")  # As it does when another Antigravity has that one open.
        self.is_saved(session=None, why="elsewhere")
        self.last(TWO)
        self.agy_opens(f"conversations/{ONE}.db", f"presence/{ONE}.lock")
        self.is_saved(session=ONE, why="")
        os.kill(self.pid, signal.SIGTERM)
        self.wait_for(lambda: self.saved().get("ended"), "its end")
        self.is_saved(session=ONE, why="")

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
    def test_one_that_was_to_go_on_with_a_conversation_is_not_said_to_have_none(self):
        self.start("agy", f"--conversation {ONE}")
        self.is_saved(session=None, why="starting")
        time.sleep(1.5)
        self.is_saved(session=None, why="starting")

    def test_opencodes_is_the_one_its_plugin_reports_and_without_that_unknown(self):
        looks = fresh("common.conversations", ENDING=0).looks
        reports = lambda **said: {"status": {"state": "idle", **said}}
        shown = [reports(msg="no session"), reports(msg="ses_a1"), reports(msg="ses_b2"), {"status": None}, reports(msg="no session")]
        look = looks("opencode")
        self.assertEqual([("", ""), ("ses_a1", ""), ("ses_b2", ""), (None, "starting"), ("", "")], [look(one, [])[:2] for one in shown])
        look = looks("opencode")
        self.assertEqual([(None, "starting"), ("ses_a1", "")], [look(one, ["-s", "ses_a1"])[:2] for one in shown[:2]])
        self.assertEqual((None, "plugin", ""), looks("opencode")({"status": None}, []))
        self.assertEqual((None, "starting", ""), looks("opencode")(reports(msg="anything else"), []))

    @unittest.skipUnless(os.path.exists("/proc/locks"), "needs /proc/locks")
    def test_codex_that_shows_what_another_has_open_is_not_certain(self):
        self.start("codex")
        self.codex_has(ONE, thread_source="user")
        with (self.home / f".codex/thread-writer-locks/{ONE}.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.title("proj", CUT(ONE))
            self.is_saved(session=None, why="elsewhere")
            self.last(ONE)
        self.is_saved(session=ONE)

    def test_that_nothing_was_said_is_not_taken_from_a_conversation_dev_does_not_see(self):
        module = fresh("common.conversations")
        new = lambda: module.Judge({"session": None, "why": "starting"})
        nothing, idle = ("", "", ""), {"status": {"state": "idle"}, "turn": 0}
        self.assertEqual(nothing, new()(idle, nothing))
        for terminal in ({"status": {"state": "working"}, "turn": 0}, {"status": {"state": "idle"}, "turn": 1}):
            self.assertEqual((None, "unseen", ""), new()(terminal, nothing))
        judge = new()
        judge(idle, (ONE, "", ""))
        self.assertEqual(nothing, judge({"status": {"state": "done"}, "turn": 3}, nothing))  # As after /clear.
        # What was certain holds for as long as no turn was made that dev did not see.
        before = {"session": "", "why": "", "turn": 2}
        self.assertEqual(["", None, None], [module.Judge(before)(terminal, nothing)[0] for terminal in (
            {"turn": 2, "status": {"state": "done"}}, {"turn": 3}, {"turn": 2, "status": {"state": "working"}})])
        judge = module.Judge({"session": None, "why": "list"})
        self.assertEqual((None, "list", ""), judge(idle, nothing))
        judge(idle, (ONE, "", ""))
        self.assertEqual(nothing, judge(idle, nothing))

    def test_an_agent_is_followed_again_when_herdr_core_was_slow_or_let_go(self):
        shown = {"dev.id": "x", "dev.kind": "opencode", "dev.session": "p/o"}
        snapshot = lambda own: {"type": "snapshot", "data": {"pid": 1, "cwd": "/", "labels": shown, "status": {"state": "idle", "msg": own}}}
        rounds, files = [[{}, {}, snapshot("ses_a")], [], [{}, snapshot("ses_b")], ValueError], {}

        def events(name, every):
            if not rounds:
                time.sleep(0.1)
                return
            if (now := rounds.pop(0)) is ValueError:
                raise ValueError
            yield from now

        module = fresh("common.conversations", hc_events=events, ENDING=1.5, write=lambda entry: files.update({entry["id"]: entry}),
                       read=lambda own: files.get(own, {}), OPEN=types.SimpleNamespace(glob=lambda _: [types.SimpleNamespace(stem=own) for own in files]))
        with module.followed("n", []):
            self.wait_for(lambda: files.get("x", {}).get("session") == "ses_b", "it to be followed again")
            self.wait_for(lambda: files["x"]["session"] is None, "that nobody follows it to be said")
            self.assertEqual(("lost", "ses_b"), (files["x"]["why"], files["x"]["last"]["session"]))

    def test_what_an_agent_did_last_is_what_it_said_before_it_was_idle_as_it_ended(self):
        shown = {"dev.id": "x", "dev.kind": "opencode", "dev.session": "p/o"}
        status = lambda state: {"type": "status", "data": {"status": {"state": state, "msg": "ses_a"}}}
        for states, last in ((("working", "idle"), "working"), (("blocked", "idle"), "blocked"), (("blocked",), "blocked"), (("working", "blocked"), "blocked"),
                             (("blocked", "working"), "working")):
            files = {}
            events = [{"type": "snapshot", "data": {"pid": 1, "cwd": "/", "labels": shown, "status": {"state": "idle", "msg": "ses_a"}}},
                      *map(status, states), {"type": "finished", "data": {"reason": "signaled", "signal": 9}}]
            module = fresh("common.conversations", hc_events=lambda name, every: iter(events), write=lambda entry: files.update({entry["id"]: entry}),
                           read=lambda own: files.get(own, {}))
            module.follow("n", [], threading.Event())
            self.assertEqual(last, files["x"]["state"], states)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
    def test_a_script_that_runs_antigravity_is_not_taken_for_it(self):
        (self.root / "real").mkdir()
        real = (self.root / "bin/agy").rename(self.root / "real/agy")
        (self.root / "bin/agy").write_text(f'#!/bin/sh\n{sys.executable} {real} "$@"\nexit 0\n')
        (self.root / "bin/agy").chmod(0o755)
        home = self.home / ".gemini/antigravity-cli"
        (self.root / "gemini/antigravity-cli/presence").mkdir(parents=True)
        (self.home / ".gemini").symlink_to(self.root / "gemini")  # As where you keep it elsewhere.
        self.start("agy")
        self.is_saved(session=None, why="starting")
        self.agy_opens("conversation_summaries.db")
        self.is_saved(session="", why="")
        self.agy_opens(f"conversations/{ONE}.db", f"presence/{ONE}.lock")
        self.is_saved(session=ONE, why="")

    def test_what_says_the_files_a_process_has_open_without_proc(self):
        home = os.path.realpath(self.home)
        lines = f"p12\nfcwd\nn/tmp\nf8\nn{home}/.gemini/antigravity-cli/conversation_summaries.db\nf9\nn{home}/.gemini/antigravity-cli/presence/{ONE}.lock\nf10\nn{home}/.gemini/antigravity-cli/conversations/{TWO}.db\n"
        names = fresh("common.names", run=lambda *_, **__: types.SimpleNamespace(stdout=lines),
                      os=but(os, path=but(os.path, isdir=lambda path: False)))
        names.Titles.AGY = self.home / ".gemini/antigravity-cli"
        self.assertEqual((True, {ONE}, {ONE, TWO}), names.agy_open(12))

    def test_the_codex_title_you_set_stays_and_gets_the_id(self):
        conversations = fresh("common.conversations", codex_home=lambda: self.home / ".codex")
        with_id = lambda *items: ["-c", f"tui.terminal_title={json.dumps([*items, 'thread-id'])}"]
        for config, args, more in (
                (None, "", with_id("activity", "thread-name", "project-name")),
                ("[tui]\n# terminal_title = []\n", "", with_id("activity", "thread-name", "project-name")),
                ("[tui]\nterminal_title = [\n  'model', # x\n  \"thread-id\",\n]\n", "", with_id("model")),
                ('tui.terminal_title = ["model"]\n', "-m gpt", with_id("model")),
                ("[tui]\nterminal_title = []\n", "", []), ("tui = {terminal_title = ['model']}\n", "", []),
                ('[tui]\nterminal_title = ["model"]\n', "-p work", with_id("branch")),
                ("", "-c 'tui.terminal_title=[\"model\"]'", [])):
            with self.subTest(config=config, args=args):
                (self.home / ".codex").mkdir(exist_ok=True)
                (self.home / ".codex/config.toml").unlink(missing_ok=True)
                (self.home / ".codex/work.config.toml").write_text('[tui]\nterminal_title = ["branch"]\n')
                if config is not None:
                    (self.home / ".codex/config.toml").write_text(config)
                self.assertEqual(more, conversations.title_with_id(shlex.split(args)))


if __name__ == "__main__":
    unittest.main()
