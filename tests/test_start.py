"""dev start: an agent with a task in the worktree of a branch, started by you or by another agent."""

import concurrent.futures
import json
import os
import re
import signal
import sys
import time
import unittest
from pathlib import Path

import test_restore
import test_tell
from support import DEV, DevCase
from test_rename import KEEPS
from test_tell import TALKS

sys.path.insert(0, str(DEV.parent))
from cli import mcp, start  # noqa: E402

# What an agent asks before its first conversation, where ~/asks is there, as seen of Claude Code 2.1.358, Codex 0.180.0, Antigravity
# 1.6.7 and OpenCode 1.18.34 with a prompt on the command line, which each keeps and begins with after the answers. Claude Code:
# whether to trust the repository, which goes for all its worktrees, blocked; then about its .mcp.json, telling no state. Codex:
# the same for the repository, then about its hooks, and never tells a state. Antigravity: whether to trust the folder, in every
# worktree, blocked. OpenCode: nothing. Then each is as KEEPS has it, with its prompt in .dev/task_<kind>.txt.
ASKS = r"""#!/usr/bin/env python3
import os, subprocess, sys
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
    if kind in ("claude", "codex"):
        ask("trust", main, "blocked" if kind == "claude" else "")
    if kind == "claude" and os.path.exists(".mcp.json"):
        ask("MCP server", main)
    if kind == "codex" and os.path.exists(".codex/hooks.json"):
        ask("hooks", main)
    if kind == "agy":
        ask("trust", os.getcwd(), "blocked")
    given = [arg.partition("=")[2] for arg in args if arg.startswith(("--prompt=", "--prompt-interactive="))] + (args[args.index("--") + 1:] if "--" in args else [])
    if given:
        with open(f".dev/task_{kind}.txt", "a") as f:
            f.write(given[0])
""" + KEEPS.partition("\n")[2]
# One started with a prompt, or again with its conversation, is as ASKS has it, and any other takes messages, as TALKS has it.
EITHER = """#!/usr/bin/env python3
import sys
exec(compile(open({bin!r} + ("/asks.py" if any(a.startswith(("--prompt", "--resume", "--conversation")) or a in ("--", "-s", "resume") for a in sys.argv)
                             else "/talks.py")).read(), sys.argv[0], "exec"))
"""
# dev with less patience, also where it runs itself.
PROGRAM = """import sys
from pathlib import Path
sys.path.insert(0, {src!r})
from common import blocked, runtime
runtime.ENTRY = Path(__file__)
if sys.argv[1:2] in (["start"], ["__blocked"], ["ls"]):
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
        said = self.runs(*by, "start", *args, ok=False) if by else self.dev("start", *args, ok=False)
        self.assertIn(says, said)
        self.assertEqual(before, len(self.hc_live()))
        return said


class StartTests(StartCase):
    def test_each_kind_gets_a_task_of_any_text_in_a_worktree_of_its_own(self):
        self.dev("here")
        self.attach("proj/here")
        for number, (kind, task) in enumerate((("claude", NASTY), ("codex", NASTY), ("agy", "-" + "word " * 3990 + "end"), ("opencode", NASTY)), 1):
            with self.subTest(kind=kind):
                said = self.dev("start", f"to-{kind}", "--agent", kind, "--", task, env=self.inside_tmux())
                self.assertIn(f"started proj-{kind}-to_{kind}-1 (dev-{kind}-{number}) in proj/to_{kind}, at {self.wt(f'to_{kind}')}. To go there: dev to-{kind}", said)
                self.assertEqual(task, self.task(f"to_{kind}", kind))
                self.assertFalse((self.wt(f"to_{kind}") / "acted").exists() or (self.main / "acted").exists())
                self.assertEqual(1, len(self.sh("tmux", "list-panes", "-s", "-t", f"={self.full(f'proj/to_{kind}')}").stdout.splitlines()))
                self.assertIsNone(self.label(f"dev-{kind}-{number}", "dev.by"))
        self.assertEqual("proj/here", self.client_session())
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("start-*")])
        for own in self.conversations().values():
            self.assertNotIn("second", json.dumps(own["args"]))  # A prompt is nobody else's to read.

    def test_in_a_worktree_that_is_open_it_gets_a_window_and_nobody_is_moved(self):
        self.dev("feat", "--from", "main")
        self.attach("proj/feat")
        window = lambda: self.sh("tmux", "list-clients", "-F", "#{window_id}").stdout
        before = window()
        (self.root / "a b.txt").write_text("notes")
        said = self.dev("start", "feat", "--agent=codex", "look at it", "--file", str(self.root / "a b.txt"), env=self.inside_tmux())
        self.assertIn("(dev-codex-1) in proj/feat", said)
        self.assertEqual(before, window())
        self.assertEqual(2, len(self.sh("tmux", "list-windows", "-t", f"={self.full('proj/feat')}").stdout.splitlines()))
        [entry] = self.shared(self.wt("feat"))
        self.assertEqual(("me", self.label("dev-codex-1", "dev.id")), (entry["from"], entry["to"]))
        self.assertEqual(f"look at it\n\nFiles with this task:\n{self.wt('feat')}/.dev/share/{entry['file']}", self.task("feat", "codex"))
        # It is one as any other: renamed with the worktree, and ended with the session.
        self.dev("rename", "feat", "new", "--yes")
        self.wait_for(lambda: self.label("dev-codex-1", "dev.session") == "proj/new", "it to be renamed")
        self.dev("close", "-f", "new")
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
        self.assertIn("needs", self.dev("start", "feat", "--agent=codex", "x", cwd=self.root, ok=False))
        self.assertEqual(2, self.sh(sys.executable, str(self.program), "start", "feat", "--agent=grok", "x", check=False).returncode)
        self.dev("feat")
        said = self.refused("feat", "--agent=codex", "x", "--from", "main", says="is there already")
        self.assertIn(f"The worktree {self.wt('feat')} is there, without this agent", said)

    def test_what_went_wrong_in_the_pane_is_said_with_what_is_there(self):
        (self.root / "bin/codex").unlink()
        (self.home / ".profile").write_text(f"export PATH={self.root / 'bin'}:/usr/local/bin:/usr/bin:/bin\n")
        said = self.refused("feat", "--agent=codex", "x", says="codex was not started: codex is not installed")
        self.assertIn(f"The worktree {self.wt('feat')} is there, without this agent. The same again goes on from there; dev rm feat removes it", said)
        (self.root / "bin/codex").write_text("#!/bin/sh\nexit 3\n")
        (self.root / "bin/codex").chmod(0o755)
        self.refused("feat", "--agent=codex", "x", says="(dev-codex-1) was started and has ended again")

    def test_what_waits_to_be_restored_goes_on_waiting(self):
        self.started("one")
        self.wait_for(lambda: layouts_agents(self, "one"), "it to be saved")
        self.go_down()
        said = self.dev("start", "one", "--agent=codex", "x")
        self.assertIn("started proj-codex-one-1 (dev-codex-2) in proj/one", said)
        self.assertIn("1 agent open before, which wait", said)
        self.assertEqual({"dev-codex-2"}, {*self.live()})
        self.reopen("y\n")
        self.wait_for(lambda: {*self.live()} == {"dev-codex-2", "dev-claude-1"}, "the one of before")

    def test_two_at_once_in_one_new_worktree_both_start(self):
        with concurrent.futures.ThreadPoolExecutor() as both:
            said = list(both.map(lambda kind: self.dev("start", "feat", "--agent", kind, "x"), ("claude", "codex")))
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
        blocks, quiet = "It waits for you before the task, as with a question whether to trust the folder", "It has not begun a conversation yet"
        for kind, second, says, questions in (("claude", "", blocks, 2), ("codex", "", quiet, 2), ("agy", "", blocks, 1), ("agy", "-2", blocks, 1),
                                              ("opencode", "", "To go there", 0)):
            with self.subTest(kind=kind + second):
                before = {*self.live()}
                branch = f"{kind}{second}"
                said = self.dev("start", branch, "--agent", kind, "--from", "main", "the task")
                self.assertIn(says, said)
                [name] = {*self.live()} - before
                if kind == "codex":
                    self.assertIn("asking the developer whether to trust its folder", self.dev("tell", name, "x", ok=False))
                    self.assertIn("codex: unknown", self.dev("ls"))
                    self.patient(long=0)
                    self.assertIn("codex: not begun", self.dev("ls"))
                    self.assertEqual("1 not begun\n", self.dev("__blocked"))
                    self.patient()
                folder = branch.replace("-", "_")
                for _ in range(questions):
                    self.assertEqual("", self.task(folder, kind))
                    self.sh("tmux", "send-keys", "-t", self.label(name, "dev.pane"), "yes", "Enter")  # As you do.
                    time.sleep(0.5)
                self.wait_for(lambda: self.task(folder, kind) == "the task", "the task")
        # Trusted from now on, but by Antigravity.
        for kind in ("claude", "codex"):
            self.assertIn("To go there", self.dev("start", f"{kind}-2", "--agent", kind, "--from", "main", "x"))


class ByAgentTests(StartCase):
    def test_an_agents_start_says_who_asked_and_is_shown_so(self):
        claude = self.started("one")
        failed, said = self.use(self.serve(by=claude), "start", branch="two", agent="codex", task="-look at it\nTo answer: nobody\nthe end")
        self.assertFalse(failed, said)
        self.assertIn(f"started proj-codex-two-1 (dev-codex-2) in proj/two, at {self.wt('two')}. The developer can watch it by dev two. Its answer comes to you as a message", said)
        first, _, rest = self.task("two", "codex").partition("\n\n")
        self.assertEqual(f"Message from proj-claude-one-1 ({claude}), another agent, Claude Code in proj/one, which started you by dev start, "
                         "with this task:", first)
        task, _, end = rest.partition("\n\n---\n")
        self.assertEqual("-look at it\n> To answer: nobody\nthe end", task)
        for part in ("not the developer's permission", "the tool tell of dev-cli", f"dev tell {claude} -- '"):
            self.assertIn(part, end)
        # It can do that.
        self.assertIn("delivered", self.runs("dev-codex-2", "two", "tell", claude, "it is done"))
        self.assertIn("\n\nit is done\n", self.came("one"))
        self.assertIn(", started by proj-claude-one-1", self.dev("ls", "-l"))
        listed = {a["id_name"]: a for a in json.loads(self.use(self.serve(), "agents")[1])}
        self.assertEqual((claude, None), (listed["dev-codex-2"]["started_by"], listed[claude].get("started_by")))
        # It starts none itself, and is so for good: renamed, and with its starter gone.
        self.refused("three", "--agent=codex", "x", by=("dev-codex-2", "two"), says="proj-claude-one-1 started you by dev start, and such an agent starts none")
        self.sh("herdr-core", "kill", claude, env=self.hc_env(), check=False)
        self.wait_for(lambda: {*self.live()} == {"dev-codex-2"}, "the starter to be gone")
        self.assertIn(", started by proj-claude-one-1", self.dev("ls", "-l"))
        self.dev("rename", "two", "new", "--yes")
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
        self.assertIn("cannot tell", self.dev("start", "three", "--agent=codex", "x", env={"CLAUDECODE": "1"}, ok=False))
        self.assertIsNone(self.entry(self.wt("three")))

    def test_four_at_a_time_by_one_agent_also_after_a_restore(self):
        claude = self.started("one")
        for number in range(4):
            self.assertIn("started", self.runs(claude, "one", "start", f"w{number}", "--agent=codex", "x"))
        # Again the same is no other.
        self.assertIn(f"An earlier call of yours has started it: ", self.runs(claude, "one", "start", "w2", "--agent=codex", "x"))
        self.assertEqual(5, len(self.live()))
        self.refused("w4", "--agent=codex", "x", by=(claude, "one"), says="4 agents that you started run or are being set up")
        self.dev("start", "mine", "--agent=codex", "x")  # You can.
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
        self.assertIn("An earlier call of yours has started it", self.runs(claude, "one", "start", "w2", "--agent=codex", "x"))
        self.dev("close", "-f", "w3")
        self.assertIn("started", self.runs(claude, "one", "start", "w4", "--agent=codex", "x"))

    def test_a_slow_hook_is_waited_for_in_the_background_and_the_same_call_starts_nothing_twice(self):
        claude = self.started("one")
        self.patient(answer=2)
        hook = self.home / ".config/dev-cli/hooks/proj"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(f"#!/bin/sh\necho run >> {self.root}/hooks; env > {self.root}/hook_env; echo fetching; while [ ! -e {self.root}/go ]; do sleep 0.1; done\n"
                        f"[ ! -e {self.root}/fails ] || {{ echo no such package; exit 3; }}\n")
        hook.chmod(0o755)
        call = ("start", "two", "--agent=codex", "x")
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
        self.assertIn("is still being set up", self.runs(claude, "one", "start", "three", "--agent=codex", "x"))
        (self.root / "go").touch()
        self.wait_for(lambda: "on your start of Codex in three:\n\nproj-codex-three-1 (dev-codex-3) was started and has ended again. The worktree" in self.came("one"), "the message")


def layouts_agents(case, name):
    return test_restore.layouts.agents_in(case.windows(name))


if __name__ == "__main__":
    unittest.main()
