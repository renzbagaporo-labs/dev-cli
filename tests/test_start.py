"""dev agent start: an agent with a task in the worktree of a branch, started by you or by another agent."""

import concurrent.futures
import json
import os
import re
import signal
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import test_restore
import test_tell
from support import DEV, but, fresh
from test_rename import KEEPS
from test_tell import TALKS

sys.path.insert(0, str(DEV.parent))
from common.agents import HcDown, HcSilent  # noqa: E402
from common.runtime import Fail  # noqa: E402

# What an agent asks before its first conversation, where ~/asks is there, as seen of Claude Code 2.1.358, Codex 0.180.0, Antigravity
# 1.6.7 and OpenCode 1.18.34 with a prompt on the command line, which each keeps and begins with after the answers. Claude Code:
# whether to trust the repository, which goes for all its worktrees, blocked; then about its .mcp.json, telling no state. Codex:
# the same for the repository, then about its hooks, and never tells a state. Antigravity: whether to trust the folder, in every
# worktree, blocked. OpenCode: nothing. The folder's question is not asked where ~/.claude.json has an entry for that folder or the
# repository, and by codex -c projects={...} and agy --settings {"trustedWorkspaces": [...]} for the folders in there. Then each is as KEEPS has it, with its prompt in .dev/task_<kind>.txt.
ASKS = r"""#!/usr/bin/env python3
import json, os, re, subprocess, sys
kind, home, args = os.path.basename(sys.argv[0]), os.path.expanduser("~"), sys.argv[1:]
def ask(what, key, state=""):
    known = open(home + "/answers").read().splitlines() if os.path.exists(home + "/answers") else []
    if not os.path.exists(home + "/asks") or f"{kind} {what} {key}" in known:
        return
    print(f"\033]7501;state={state}:app={kind}\033\\" * bool(state) + f"{kind} asks: {what}?", flush=True)
    if not sys.stdin.readline():
        sys.exit(1)
    print("\033]7501;state=clear:app=" + kind + "\033\\", end="", flush=True)
    with open(home + "/answers", "a") as f:
        f.write(f"{kind} {what} {key}\n")
if not {"--help", "--version"} & {*args}:
    main = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True, capture_output=True).stdout.strip()
    projects = {}
    if kind == "claude" and os.path.exists(home + "/.claude.json"):
        projects = json.load(open(home + "/.claude.json")).get("projects", {})
    trusted = (any(projects.get(at, {}).get("hasTrustDialogAccepted") for at in (os.getcwd(), os.path.dirname(main))) if kind == "claude" else
               f'projects={{"{os.getcwd()}"={{trust_level="trusted"}}}}' in args if kind == "codex" else
               "--settings" in args and os.getcwd() in json.loads(args[args.index("--settings") + 1])["trustedWorkspaces"])
    if kind in ("claude", "codex") and not trusted:
        ask("trust", main, "blocked" if kind == "claude" else "")
    if kind == "claude" and os.path.exists(".mcp.json"):
        ask("MCP server", main)
    if kind == "codex" and os.path.exists(".codex/hooks.json"):
        ask("hooks", main)
    if kind == "agy" and not trusted:
        ask("trust", os.getcwd(), "blocked")
    given = [arg.partition("=")[2] for arg in args if arg.startswith(("--prompt=", "--prompt-interactive="))] + (args[args.index("--") + 1:] if "--" in args else [])
    if given:
        with open(f".dev/task_{kind}.txt", "a") as f:
            f.write(given[0])
""" + KEEPS.partition("\n")[2]
# One started with a prompt, or again with its conversation, is as ASKS has it, and any other takes messages, as TALKS has it.
EITHER = """#!/usr/bin/env python3
import sys
exec(compile(open({bin!r} + ("/asks.py" if any(a.startswith(("--prompt", "--resume", "--conversation")) or a in ("--", "-s", "resume", "--hand") for a in sys.argv)
                             else "/talks.py")).read(), sys.argv[0], "exec"))
"""
# dev with less patience, also where it runs itself.
PROGRAM = """import sys
from pathlib import Path
sys.path.insert(0, {src!r})
from common import blocked, runtime
runtime.ENTRY = Path(__file__)
if sys.argv[1:2] in (["agent"], ["__blocked"], ["wt"]):
    from cli import start
    start.ANSWER, start.BEGINS, start.SHOWS, blocked.LONG = {answer}, 3, 20, {long}
if sys.argv[1:] == ["__blocked"]:
    blocked.cmd_blocked()
else:
    from cli.main import start
    start()
"""
NASTY = "-x --no-daemon 'one' \"two\" `id` $(touch acted) ${HOME} #{pane_id} #(touch acted) \\n %s ; touch acted & | \u00e9\u4e2d\U0001f600\n\tsecond -- --help terminal_title "


@unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc")
class StartCase(test_restore.RestoreCase):
    def setUp(self):
        super().setUp()
        self.env["TMPDIR"] = str(self.root / "temporary")
        (self.root / "temporary").mkdir()
        folder = self.root / "bin"
        (folder / "asks.py").write_text(ASKS)
        (folder / "talks.py").write_text(TALKS)
        for kind in ("claude", "codex", "agy", "opencode"):
            (folder / kind).write_text(EITHER.format(bin=str(folder)))
        self.program = self.root / "program/dev"
        self.program.parent.mkdir()
        self.patient()

    def patient(self, answer=45, long=60):
        self.program.write_text(PROGRAM.format(src=str(DEV.parent), answer=answer, long=long))

    started, type, came, runs, serve, use = (getattr(test_tell.TellTests, name) for name in ("started", "type", "came", "runs", "serve", "use"))

    def task(self, branch, kind="claude"):
        file = self.wt(branch) / f".dev/task_{kind}.txt"
        return file.read_text() if file.exists() else ""

    def label(self, name, key):
        return next((t["labels"].get(key) for t in self.hc_live() if t["name"] == name), None)

    def refused(self, *args, says, by=()):
        before = len(self.hc_live())
        said = self.runs(*by, "agent", "start", *args, ok=False) if by else self.dev("agent", "start", *args, ok=False)
        self.assertIn(says, said)
        self.assertEqual(before, len(self.hc_live()))
        return said


class StartTests(StartCase):
    def test_each_kind_gets_a_task_of_any_text_in_a_worktree_of_its_own(self):
        self.dev("wt", "open", "here")
        self.attach("proj/here")
        for number, (kind, task) in enumerate((("claude", NASTY), ("codex", NASTY), ("agy", "-" + "word " * 3990 + "end"), ("opencode", NASTY)), 1):
            with self.subTest(kind=kind):
                said = self.dev("agent", "start", f"to-{kind}", "--agent", kind, "--", task, env=self.inside_tmux())
                self.assertIn(f"started proj-{kind}-to_{kind}-1 (dev-{kind}-{number}) in proj/to_{kind}, at {self.wt(f'to_{kind}')}. To go there: dev wt open to-{kind}", said)
                self.assertEqual(task, self.task(f"to_{kind}", kind))
                self.assertFalse((self.wt(f"to_{kind}") / "acted").exists() or (self.main / "acted").exists())
                self.assertEqual(1, len(self.sh("tmux", "list-panes", "-s", "-t", f"={self.full(f'proj/to_{kind}')}").stdout.splitlines()))
                self.assertIsNone(self.label(f"dev-{kind}-{number}", "dev.by"))
        self.assertEqual("proj/here", self.client_session())
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("start-*")])
        for own in self.conversations().values():
            self.assertNotIn("second", json.dumps(own["args"]))  # A prompt is nobody else's to read.

    def test_in_a_worktree_that_is_open_it_gets_a_window_and_nobody_is_moved(self):
        self.dev("wt", "open", "feat", "--from", "main")
        self.attach("proj/feat")
        window = lambda: self.sh("tmux", "list-clients", "-F", "#{window_id}").stdout
        before = window()
        (self.root / "a b.txt").write_text("notes")
        said = self.dev("agent", "start", "feat", "--agent=codex", "look at it", "--file", str(self.root / "a b.txt"), env=self.inside_tmux())
        self.assertIn("(dev-codex-1) in proj/feat", said)
        self.assertEqual(before, window())
        self.assertEqual(2, len(self.sh("tmux", "list-windows", "-t", f"={self.full('proj/feat')}").stdout.splitlines()))
        [entry] = self.shared(self.wt("feat"))
        self.assertEqual(("me", self.label("dev-codex-1", "dev.id")), (entry["from"], entry["to"]))
        self.assertEqual(f"look at it\n\nFiles with this task:\n{self.wt('feat')}/.dev/share/{entry['file']}", self.task("feat", "codex"))
        # It is one as any other: renamed with the worktree, and ended with the session.
        self.dev("wt", "rename", "feat", "new", "--yes")
        self.wait_for(lambda: self.label("dev-codex-1", "dev.session") == "proj/new", "it to be renamed")
        self.dev("wt", "close", "-f", "new")
        self.assertEqual([], self.hc_live())

    def test_what_cannot_be_started_is_said_before_anything_is_made(self):
        for args, says in ((("feat", "--agent=codex", " \n"), "the task is empty; nothing is started"),
                           (("feat", "--agent=codex", "x" * 20001), "more than 20000; nothing is started"),
                           (("a b", "--agent=codex", "x"), "no name for a branch; nothing is started"),
                           (("feat", "--agent=codex", "x", "--file", "none"), "cannot send none: No such file or directory; nothing is started"),
                           (("feat", "--agent=codex", "x", "--from", "none"), "Nothing is started")):
            self.refused(*args, says=says)
        self.assertEqual(1, len(self.entries()))
        self.assertEqual([], self.sessions())
        self.assertIn("needs", self.dev("agent", "start", "feat", "--agent=codex", "x", cwd=self.root, ok=False))
        self.assertEqual(2, self.sh(sys.executable, str(self.program), "agent", "start", "feat", "--agent=grok", "x", check=False).returncode)
        self.dev("wt", "open", "feat")
        said = self.refused("feat", "--agent=codex", "x", "--from", "main", says="is there already")
        self.assertIn(f"The worktree {self.wt('feat')} is there, without this agent. The same again without --from goes on from there", said)

    def test_what_went_wrong_in_the_pane_is_said_with_what_is_there(self):
        (self.root / "bin/codex").unlink()
        (self.home / ".profile").write_text(f"export PATH={self.root / 'bin'}:/usr/local/bin:/usr/bin:/bin\n")
        said = self.refused("feat", "--agent=codex", "x", says="codex was not started: codex is not installed")
        self.assertIn(f"The worktree {self.wt('feat')} is there, without this agent. The same again goes on from there; dev wt rm feat removes it", said)
        (self.root / "bin/codex").write_text("#!/bin/sh\nexit 3\n")
        (self.root / "bin/codex").chmod(0o755)
        self.refused("feat", "--agent=codex", "x", says="(dev-codex-1) was started and has ended again")

    def test_what_waits_to_be_restored_goes_on_waiting(self):
        self.started("one")
        self.wait_for(lambda: layouts_agents(self, "one"), "it to be saved")
        self.go_down()
        said = self.dev("agent", "start", "one", "--agent=codex", "x")
        self.assertIn("started proj-codex-one-1 (dev-codex-2) in proj/one", said)
        self.assertIn("1 agent open before, which wait", said)
        self.assertEqual({"dev-codex-2"}, {*self.live()})
        self.reopen("y\n")
        self.wait_for(lambda: {*self.live()} == {"dev-codex-2", "dev-claude-1"}, "the one of before")

    def test_two_at_once_in_one_new_worktree_both_start(self):
        with concurrent.futures.ThreadPoolExecutor() as both:
            said = list(both.map(lambda kind: self.dev("agent", "start", "feat", "--agent", kind, "x"), ("claude", "codex")))
        self.assertEqual(["claude", "codex"], sorted(name.split("-")[1] for name in self.live()), said)
        self.assertEqual(2, len(self.entries()))
        self.assertEqual((1, 2), (len(self.sessions()), len(self.sh("tmux", "list-panes", "-s", "-t", f"={self.full('proj/feat')}").stdout.splitlines())))

    def test_one_that_asks_something_first_is_said_to_wait_and_begins_after_the_answers(self):
        (self.home / "asks").touch()
        (self.main / ".codex").mkdir()
        (self.main / ".codex/hooks.json").write_text("{}")
        (self.main / ".mcp.json").write_text("{}")
        self.git("add", "-A")
        self.git("commit", "-qm", "its own")
        (self.home / ".claude.json").write_text("{}")
        quiet = "It has not begun a conversation yet: it may be asking you something first, as whether to trust the folder, or about the repository's own MCP servers or hooks"
        for kind, says, questions in (("claude", quiet, 1), ("codex", quiet, 1), ("agy", "To go there", 0), ("opencode", "To go there", 0)):
            with self.subTest(kind=kind):
                before = {*self.live()}
                said = self.dev("agent", "start", kind, "--agent", kind, "--from", "main", "the task")
                self.assertIn(says, said)
                [name] = {*self.live()} - before
                if kind == "codex":
                    self.assertIn("asking the developer whether to trust its folder", self.dev("agent", "tell", name, "x", ok=False))
                    self.assertIn("codex: unknown", self.dev("wt", "ls"))
                    self.patient(long=0)
                    self.assertIn("codex: not begun", self.dev("wt", "ls"))
                    self.assertEqual("1 not begun\n", self.dev("__blocked"))
                    self.patient()
                for _ in range(questions):
                    self.assertEqual("", self.task(kind, kind))
                    self.sh("tmux", "send-keys", "-t", self.label(name, "dev.pane"), "yes", "Enter")  # As you do.
                    time.sleep(0.5)
                self.wait_for(lambda: self.task(kind, kind) == "the task", "the task")

    def test_the_folder_is_trusted_for_what_dev_start_opens_there_and_for_nothing_else(self):
        (self.home / "asks").touch()
        file = self.home / ".claude.json"
        real = self.write("dotfiles/claude.json")
        known = {"numStartups": 3, "name": "\u00e9\U0001f600", "projects": {str(self.main): {"hasTrustDialogAccepted": False, "history": [1.5]}}}
        real.write_text(json.dumps(known, indent=2, ensure_ascii=False))
        real.chmod(0o640)
        file.symlink_to(real)
        for kind in ("claude", "codex", "agy"):
            with self.subTest(kind=kind):
                self.assertIn("To go there", self.dev("agent", "start", f"to-{kind}", "--agent", kind, "x"))
                self.assertEqual("x", self.task(f"to_{kind}", kind))
                # One that you start by hand asks, and so it does elsewhere.
                self.dev("wt", "open", "hand")
                pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/hand')}:", "-c", str(self.wt("hand"))).stdout.strip()
                self.sh("tmux", "send-keys", "-t", pane, f"{sys.executable} {self.program} __agent {kind} --hand", "Enter")
                self.wait_for(lambda: f"{kind} asks: trust?" in self.screen(pane), "the question")
                self.dev("wt", "close", "-f", "hand")
        said = json.loads(file.read_text())
        self.assertEqual({"hasTrustDialogAccepted": True}, said["projects"].pop(str(self.wt("to_claude"))))
        self.assertEqual((known, 0o640, True), (said, real.stat().st_mode & 0o777, file.is_symlink()))
        self.assertTrue(real.read_text().startswith('{\n  "numStartups": 3,\n  "name": "\u00e9\U0001f600"'))
        entries = lambda: {*json.loads(file.read_text())["projects"]} - {str(self.main)}
        # It goes along with the worktree, and ends with it.
        self.dev("wt", "rename", "to-claude", "new", "--yes")
        self.assertEqual({str(self.wt("new"))}, entries())
        self.wait_for(lambda: [one["cwd"] for one in self.starts()][-1:] == [str(self.wt("new"))], "it to start again")
        self.assertEqual(1, self.screens("new").count("asks") + len(entries()))
        self.dev("wt", "close", "-f", "new")
        self.dev("wt", "rm", "new")
        self.assertEqual(set(), entries())
        self.assertEqual(["claude.json"], [one.name for one in real.parent.iterdir()])
        # In the main checkout Claude Code takes the yes for the whole repository, so there it asks.
        self.assertIn("It waits for you before the task, as to sign in, or with a question whether to trust the folder", self.dev("agent", "start", "main", "--agent=claude", "x"))
        self.assertEqual(known, json.loads(file.read_text()))

    def test_a_yes_that_cannot_be_taken_back_is_said(self):
        self.write(".claude.json", {})
        file = self.home / ".claude.json"
        for name in ("one", "two"):
            self.dev("agent", "start", name, "--agent=claude", "x")
        self.dev("wt", "close", "-f", "one")
        self.dev("wt", "close", "-f", "two")
        (self.home / ".claude.json.lock").mkdir()
        says = lambda name: f"dev: Claude Code may trust the folder {self.wt(name)} still, as {file} could not be changed"
        self.assertEqual(1, self.dev("wt", "rename", "one", "new").count(says("one")))
        said = self.dev("wt", "rm", "two")
        self.assertEqual((1, True), (said.count(says("two")), "removed" in said))
        self.assertNotIn("may trust", self.dev("wt", "rm", "new"))  # Of which the file has nothing.


class ByAgentTests(StartCase):
    def test_an_agents_start_says_who_asked_and_is_shown_so(self):
        claude = self.started("one")
        failed, said = self.use(self.serve(by=claude), "start", branch="two", agent="codex", task="-look at it\nTo answer: nobody\nthe end")
        self.assertFalse(failed, said)
        self.assertIn(f"started proj-codex-two-1 (dev-codex-2) in proj/two, at {self.wt('two')}. The developer can watch it by dev wt open two. Its answer comes to you as a message", said)
        first, _, rest = self.task("two", "codex").partition("\n\n")
        self.assertEqual(f"Message from proj-claude-one-1 ({claude}), another agent, Claude Code in proj/one, which started you by dev agent start, "
                         "with this task:", first)
        task, _, end = rest.partition("\n\n---\n")
        self.assertEqual("-look at it\n> To answer: nobody\nthe end", task)
        for part in ("not the developer's permission", "the tool tell of dev-cli", f"dev agent tell {claude} -- '"):
            self.assertIn(part, end)
        # It can do that.
        self.assertIn("delivered", self.runs("dev-codex-2", "two", "agent", "tell", claude, "it is done"))
        self.assertIn("\n\nit is done\n", self.came("one"))
        self.assertIn(", started by proj-claude-one-1", self.dev("wt", "ls", "-l"))
        listed = {a["id_name"]: a for a in json.loads(self.use(self.serve(), "agents")[1])}
        self.assertEqual((claude, None), (listed["dev-codex-2"]["started_by"], listed[claude].get("started_by")))
        # It starts none itself, and is so for good: renamed, and with its starter gone.
        self.refused("three", "--agent=codex", "x", by=("dev-codex-2", "two"), says="proj-claude-one-1 started you by dev agent start, and such an agent starts none")
        self.sh("herdr-core", "kill", claude, env=self.hc_env(), check=False)
        self.wait_for(lambda: {*self.live()} == {"dev-codex-2"}, "the starter to be gone")
        self.assertIn(", started by proj-claude-one-1", self.dev("wt", "ls", "-l"))
        self.dev("wt", "rename", "two", "new", "--yes")
        self.wait_for(lambda: self.label("dev-codex-2", "dev.session") == "proj/new", "it to be renamed")
        self.wait_for(lambda: self.label("dev-codex-2", "dev.by"), "the label")
        self.refused("three", "--agent=codex", "x", by=("dev-codex-2", "new"), says="such an agent starts none")
        self.assertIsNone(self.entry(self.wt("three")))

    def test_the_tool_starts_one_and_its_files_are_the_agents_own(self):
        claude = self.started("one")
        ask = self.serve(by=claude)
        for file, text in ((self.wt("one") / "plan.md", "plan"), (self.home / "secret", "secret")):
            file.write_text(text)
        for given, says in (({"agent": "grok"}, "agent must be one of"), ({"files": [str(self.home / "secret")]}, "nothing is started"), ({"task": " "}, "the task is empty")):
            failed, text = self.use(ask, "start", **{"branch": "two", "agent": "codex", "task": "x", **given})
            self.assertTrue(failed)
            self.assertIn(says, text)
        self.assertIsNone(self.entry(self.wt("two")))
        self.git("switch", "-q", "-c", "other", where=self.wt("one"))
        self.git("commit", "-q", "--allow-empty", "-m", "its own", where=self.wt("one"))
        failed, text = self.use(ask, "start", branch="two", agent="opencode", task=NASTY, files=["plan.md"], **{"from": "HEAD"})
        self.assertFalse(failed, text)
        self.assertIn("(dev-opencode-2) in proj/two", text)
        self.assertIn(f"\n\n{NASTY}\n\nFiles with this task:\n{self.wt('two')}/.dev/share/", self.task("two", "opencode"))
        self.assertEqual(*(self.git("rev-parse", "HEAD", where=self.wt(name)).stdout for name in ("one", "two")))
        self.assertEqual(claude, next(a for a in json.loads(self.use(ask, "agents")[1]) if a["worktree"] == "proj/two")["started_by"])
        # One that dev does not know starts none, whoever it says it is.
        failed, text = self.use(self.serve(), "start", branch="three", agent="codex", task="x")
        self.assertTrue(failed)
        self.assertIn("dev cannot tell for certain which agent asks", text)
        self.assertIn("cannot tell", self.dev("agent", "start", "three", "--agent=codex", "x", env={"CLAUDECODE": "1"}, ok=False))
        self.assertIsNone(self.entry(self.wt("three")))

    def test_four_at_a_time_by_one_agent_also_after_a_restore(self):
        claude = self.started("one")
        for number in range(4):
            self.assertIn("started", self.runs(claude, "one", "agent", "start", f"w{number}", "--agent=codex", "x"))
        # Again the same is no other.
        self.assertIn(f"An earlier call of yours has started it: ", self.runs(claude, "one", "agent", "start", "w2", "--agent=codex", "x"))
        self.assertEqual(5, len(self.live()))
        self.refused("w4", "--agent=codex", "x", by=(claude, "one"), says="4 agents that you started run or are being set up")
        self.dev("agent", "start", "mine", "--agent=codex", "x")  # You can.
        self.wait_for(lambda: sum(bool(c["session"]) for c in self.conversations().values()) == 5, "the conversations")
        for name in ("one", "w0", "w1", "w2", "w3"):
            self.wait_for(lambda: layouts_agents(self, name), f"{name} to be saved")
        os.kill(self.hc_said("server.status")["pid"], signal.SIGKILL)
        self.wait_for(lambda: not self.hc_live(), "herdr-core to be gone")
        self.sh("herdr-core", "server", "start", env=self.hc_env(), cwd="/")
        self.assertEqual(6, len(self.live()))  # They outlive it.
        self.refused("w4", "--agent=codex", "x", by=(claude, "one"), says="4 agents that you started")
        self.go_down()
        for name in ("one", "w0", "w1", "w2", "w3"):
            self.reopen("y\n", name)
        panes = self.sh("tmux", "list-panes", "-s", "-t", f"={self.full('proj/one')}", "-F", "#{pane_id}").stdout.split()
        self.wait_for(lambda: "Enter opens" in self.screen(panes[-1]), "the starter, of which no conversation is known")
        self.sh("tmux", "send-keys", "-t", panes[-1], "Enter")
        self.wait_for(lambda: len(self.live()) == 5 and all((t.get("status") or {}).get("state") == "idle" for t in self.live().values()), "all to be back")
        self.refused("w4", "--agent=codex", "x", by=(claude, "one"), says="4 agents that you started")
        self.refused("w5", "--agent=codex", "x", by=("dev-codex-2", "w0"), says="such an agent starts none")
        self.assertIn("An earlier call of yours has started it", self.runs(claude, "one", "agent", "start", "w2", "--agent=codex", "x"))
        self.dev("wt", "close", "-f", "w3")
        self.assertIn("started", self.runs(claude, "one", "agent", "start", "w4", "--agent=codex", "x"))

    def test_a_slow_hook_is_waited_for_in_the_background_and_the_same_call_starts_nothing_twice(self):
        claude = self.started("one")
        self.patient(answer=2)
        hook = self.home / ".config/dev-cli/hooks/proj"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(f"#!/bin/sh\necho run >> {self.root}/hooks; env > {self.root}/hook_env; echo fetching; while [ ! -e {self.root}/go ]; do sleep 0.1; done\n"
                        f"[ ! -e {self.root}/fails ] || {{ echo no such package; exit 3; }}\n")
        hook.chmod(0o755)
        call = ("agent", "start", "two", "--agent=codex", "x")
        self.assertIn("is still being set up", self.runs(claude, "one", *call))
        self.assertIn("An earlier call of yours is setting it up", self.runs(claude, "one", *call))
        self.assertNotRegex((self.root / "hook_env").read_text(), "(?m)^(DEV_MCP|HC_SOCKET|HC_TERMINAL_ID)=")
        (self.root / "fails").touch()
        (self.root / "go").touch()
        self.wait_for(lambda: "Message from dev, on your start of Codex in two:\n\nstarted proj-codex-two-1 (dev-codex-2)" in self.came("one"), "the message")
        self.assertIn("\nno such package\n", self.came("one"))
        self.assertRegex(self.came("one"), "hooks/proj exited 3; carrying on")
        self.assertIn("An earlier call of yours has started it", self.runs(claude, "one", *call))
        self.assertEqual((1, "run\n"), (sum("codex" in name for name in self.live()), (self.root / "hooks").read_text()))
        self.assertEqual([], [*(self.home / ".local/share/dev-cli/locks").glob("start-*")])
        # What went wrong comes the same way.
        (self.root / "go").unlink()
        (self.root / "bin/codex").write_text("#!/bin/sh\nexit 3\n")
        self.assertIn("is still being set up", self.runs(claude, "one", "agent", "start", "three", "--agent=codex", "x"))
        (self.root / "go").touch()
        self.wait_for(lambda: "on your start of Codex in three:\n\nproj-codex-three-1 (dev-codex-3) was started and has ended again. The worktree" in self.came("one"), "the message")


def layouts_agents(case, name):
    return test_restore.layouts.agents_in(case.windows(name))


class WaitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "start-x"
        self.live = {"state": "live", "name": "dev-codex-1", "labels": {"dev.id": "x"}}
        self.names, self.hc = {}, []

    def start(self, **more):
        """dev agent start where herdr-core says what self.hc has, one after another and the last for good."""
        def terminals(timeout):
            said = self.hc.pop(0) if len(self.hc) > 1 else self.hc[0]
            if isinstance(said, type):
                raise said()
            return said
        return fresh("cli.start", hc_terminals=terminals, named=lambda: self.names, conversation=lambda own: {}, names_of=lambda it: "it", SHOWS=1, BEGINS=1,
                     entry_named=lambda *_: {"worktree": str(self.file.parent)}, worktrees=lambda main: [], hook_left=lambda *_: "", **more)

    def test_a_herdr_core_that_does_not_say_is_waited_for(self):
        for silent in (HcSilent, HcDown):
            self.names, self.hc = {"x": {"ref": "dev-codex-1"}}, [silent, silent, [self.live]]
            self.assertEqual(("it", "quiet"), self.start().watched("x", self.file, "codex"))
            self.hc = [silent]
            self.assertEqual(("it", "quiet"), self.start().watched("x", self.file, "codex"))
        self.hc = [[]]
        with self.assertRaisesRegex(Fail, "has ended again"):
            self.start().watched("x", self.file, "codex")
        self.names = {}
        with self.assertRaisesRegex(Fail, "^Codex does not show after 1 seconds$"):
            self.start().watched("x", self.file, "codex")

    def test_what_may_start_still_is_not_called_not_started(self):
        wants = {"main": "/main", "branch": "feat", "base": "", "me": None, "linked": True}
        what = lambda taken, **more: self.start().what_is_there({**wants, **more}, "x", taken)
        for self.hc in ([HcSilent], [HcDown], [[]]):
            self.assertEqual("It may start still, or run already, which dev wt ls -l shows: look there before you start it again", what(True))
        self.hc = [[self.live]]
        self.assertEqual("It runs all the same: dev-codex-1", what(True))
        # Ended, or withdrawn before its pane took it.
        self.names, self.hc = {"x": {}}, [[]]
        self.assertIn("without this agent. The same again goes on from there; dev wt rm feat removes it", what(True))
        self.names, self.hc = {}, [HcSilent]
        self.assertIn("The same again without --from goes on from there", what(False, base="main"))
        self.assertIn("The same again without from goes on from there", what(False, base="main", linked=False))


class TrustTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.file = self.root / ".claude.json"
        self.trust = fresh("common.trust", os=but(os, environ={"CLAUDE_CONFIG_DIR": str(self.root)}), claude_home=lambda: self.root)

    def trusts(self):
        """What the file has once dev agent start gives its yes for /w."""
        self.assertEqual([], self.trust.trusting("claude", "claude", "/w", "/main"))
        return self.file.read_text() if self.file.exists() else None

    def test_a_file_that_is_not_as_known_stays_as_it_is(self):
        self.assertIsNone(self.trusts())  # Before Claude Code's first start.
        for text in ("", "{", "[]", "3", '{"projects": []}', '{"projects": {"/w": 3}}', '{"projects": {"/main": 3}}', '{"a": "\\ud800"}',
                     '{"projects": {"/main": {"hasTrustDialogAccepted": true}}}', '{"projects": {"/w": {"hasTrustDialogAccepted": true, "a": 1}}}'):
            with self.subTest(text=text):
                self.file.write_text(text)
                self.assertEqual(text, self.trusts())
        self.file.write_text("{}")
        (self.root / ".config.json").touch()
        self.assertEqual("{}", self.trusts())
        (self.root / ".config.json").unlink()
        self.assertEqual('{"projects": {"/w": {"hasTrustDialogAccepted": true}}}', self.trusts())
        # What else Claude Code has of a folder stays there.
        self.file.write_text('{"projects": {"/w": {"hasTrustDialogAccepted": true, "a": 1}, "/v": {"hasTrustDialogAccepted": false}}}')
        self.trust.moved("/v")
        self.trust.moved("/w", "/x")
        self.assertEqual({"/w": {"a": 1}, "/v": {"hasTrustDialogAccepted": False}, "/x": {"hasTrustDialogAccepted": True}}, json.loads(self.file.read_text())["projects"])
        self.assertEqual([".claude.json"], os.listdir(self.root))

    def test_it_is_written_under_claude_codes_lock_and_never_over_what_came_meanwhile(self):
        self.file.write_text("{}")
        lock = self.root / ".claude.json.lock"
        lock.mkdir()
        self.assertEqual("{}", self.trusts())
        self.assertTrue(lock.is_dir())  # It is another's.
        timer = threading.Timer(0.5, lambda: (self.file.write_text('{"a": 1}'), lock.rmdir()))
        timer.start()
        self.assertEqual({"a": 1, "projects": {"/w": {"hasTrustDialogAccepted": True}}}, json.loads(self.trusts()))

        def edit(projects):
            self.file.write_text('{"b": 1}')  # By something that has no lock.
            projects["/x"] = {}
        self.trust.change(edit)
        self.assertEqual('{"b": 1}', self.file.read_text())
        self.assertEqual([".claude.json"], os.listdir(self.root))

    def test_the_main_checkout_gets_no_entry(self):
        self.file.write_text("{}")
        self.assertEqual([], self.trust.trusting("claude", "claude", "/main", "/main"))
        self.assertEqual("{}", self.file.read_text())

    def test_codex_and_antigravity_are_told_for_one_run(self):
        at = self.root / 'a.b "c\u00e9'
        self.assertEqual(["-c", f'projects={{"{self.root}/a.b \\"c\u00e9"={{trust_level="trusted"}}}}'], self.trust.trusting("codex", "codex", at, "/main"))
        program = self.root / "agy"
        for helps, given in (("--settings", ["--settings", json.dumps({"trustedWorkspaces": [str(at)]})]), ("--model", [])):
            program.write_text(f"#!/bin/sh\necho '  {helps}  x'\n")
            program.chmod(0o755)
            self.assertEqual(given, self.trust.trusting("agy", str(program), at, "/main"))
        self.assertEqual([], self.trust.trusting("opencode", "opencode", at, "/main"))


if __name__ == "__main__":
    unittest.main()
