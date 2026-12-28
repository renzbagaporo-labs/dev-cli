"""dev rename: a worktree by another name, with what it holds, its session and its agents."""

import json
import os
import re
import shlex
import sys
import time
import unittest
from pathlib import Path

from support import DEV, FAKE_AGENT, LOCK, DevCase, real_server

sys.path.insert(0, str(DEV.parent))
from common import agents, renames  # noqa: E402
from common.runtime import Fail  # noqa: E402

# What dev rename goes by of Claude Code and Codex, which each note in ~/starts.jsonl how they were started. Claude Code: a file
# for its process that names its session, and a transcript, from the start on unless .dev/fresh is there, that --resume needs.
# Codex: a lock and a log for its session, whose name its title has.
KEEPS = r"""#!/usr/bin/env python3
import fcntl, glob, json, os, sys, uuid
kind, home, args = os.path.basename(sys.argv[0]), os.path.expanduser("~"), sys.argv[1:]
if kind != "agy" and not {"--help", "--version"} & {*args}:
    if "-C" in args:
        os.chdir(args[args.index("-C") + 1])
    back = "--resume" in args or "resume" in args
    own = args[args.index("--resume") + 1] if "--resume" in args else args[args.index("-C") + 2] if back else str(uuid.uuid4())
    with open(home + "/starts.jsonl", "a") as f:
        f.write(json.dumps({"kind": kind, "args": args, "cwd": os.getcwd(), "pwd": os.environ.get("PWD"), "own": own, "foo": os.environ.get("FOO")}) + "\n")
    where = home + ("/.claude/projects/" + "".join(c if c.isalnum() else "-" for c in os.getcwd()) if kind == "claude" else "/.codex/sessions/2026/12/26")
    os.makedirs(where, exist_ok=True)
    pattern = f"{home}/.claude/projects/*/{own}.jsonl" if kind == "claude" else f"{where}/rollout-2026-12-26T00-00-00-{own}.jsonl"
    log = (glob.glob(pattern) or [f"{where}/{own}.jsonl" if kind == "claude" else pattern])[0]
    if back and not os.path.exists(log):
        sys.exit("No conversation found")
    if kind == "codex" or not os.path.exists(".dev/fresh"):
        with open(log, "a") as f:
            f.write(json.dumps({"cwd": os.getcwd()} if kind == "claude" else {"type": "session_meta", "payload": {
                "id": own, "cwd": os.getcwd(), "source": "cli", "thread_source": "user"}}) + "\n")
    if kind == "claude":
        os.makedirs(home + "/.claude/sessions", exist_ok=True)
        with open(f"{home}/.claude/sessions/{os.getpid()}.json", "w") as f:
            json.dump({"pid": os.getpid(), "sessionId": own}, f)
    else:
        os.makedirs(home + "/.codex/thread-writer-locks", exist_ok=True)
        lock = open(f"{home}/.codex/thread-writer-locks/{own}.lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(home + "/.codex/session_index.jsonl", "a") as f:
            f.write(json.dumps({"id": own, "thread_name": "Job " + own[:8]}) + "\n")
        print(f"\033]2;Job {own[:8]}\007", end="", flush=True)
""" + FAKE_AGENT.partition("\n")[2]

# Runs dev and kills it, as kill -9 would, before the nth program it runs that changes something, or file it puts in place.
KILLED = r"""
import os, runpy, sys
left = int(sys.argv[1])
sys.argv = sys.argv[2:]
CHANGES = {"move", "repair", "branch", "symbolic-ref", "config", "rename-session", "attach-session"}
def count(event, args):
    global left
    if event == "os.rename" or event == "subprocess.Popen" and CHANGES & {*map(str, args[1])} and not {"--get", "--list", "--quiet", "--type=int"} & {*args[1]}:
        left -= 1
        if left < 0:
            os._exit(9)
sys.addaudithook(count)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class WordsTests(unittest.TestCase):
    """What an agent is started with again."""

    def test_the_options_stay_and_what_chooses_a_session_or_is_said_goes(self):
        for kind, args, kept in (
                ("claude", "--model opus 'fix it' --permission-mode plan", "--model opus --permission-mode plan"),
                ("claude", "-c --add-dir a b --verbose -- --model x", "--add-dir a b --verbose"),
                ("claude", "--resume old --fork-session --effort=high", "--effort=high"),
                ("claude", "-r --dangerously-skip-permissions", "--dangerously-skip-permissions"),
                ("claude", "--session-id x -n name -d api", "-d api"),
                ("codex", "-m gpt -s read-only 'go on' -i a.png", "-m gpt -s read-only"),
                ("codex", "resume --last -c a=b --search", "-c a=b --search"),
                ("codex", "fork 1234 --yolo -mo3", "--yolo -mo3")):
            with self.subTest(kind=kind, args=args):
                more, folder = agents.again(kind, shlex.split(args), "ID", "/new")
                start = ["--resume", "ID"] if kind == "claude" else ["resume", "-C", "/new", "ID"]
                self.assertEqual((start + kept.split(), "/new"), (more, folder))
        self.assertEqual((["-n", "x"], "/new"), agents.again("claude", ["-n", "x", "hi"], "", "/new"))
        for given in (["-C", "sub"], ["--cd=sub"], ["-Csub"]):
            self.assertEqual((["resume", "-C", "/new/sub", "ID"], "/new/sub"), agents.again("codex", given, "ID", "/new"))

    def test_an_option_dev_does_not_know_is_not_guessed_at(self):
        for kind, args in (("claude", "--new-thing x"), ("claude", "--cloud"), ("claude", "--no-session-persistence"), ("claude", "-cz"),
                           ("codex", "--remote x"), ("codex", "--worktree")):
            with self.subTest(args=args), self.assertRaises(Fail) as refused:
                agents.again(kind, args.split(), "ID", "/new")
            self.assertIn(args.split()[0], str(refused.exception))


class RenameCase(DevCase):
    def state(self):
        """All that dev rename changes, to see that it did not."""
        data = self.home / ".local/share/dev-cli"
        return {"worktrees": self.git("worktree", "list", "--porcelain").stdout, "refs": self.git("for-each-ref").stdout,
                "config": (self.main / ".git/config").read_text(), "notes": [str(p) for p in self.main.glob(".git/worktrees/*/dev-rename*")],
                "sessions": self.sh("tmux", "list-sessions", "-F", "#{session_name} #{session_path}", check=False).stdout,
                "files": sorted(str(p) for top in ("worktrees", "archive") for p in (data / top).rglob("*") if ".git/" not in str(p)),
                "agents": sorted((t["name"], t["pid"], str(t["labels"])) for t in self.hc_live())}

    def refused(self, *args, says, **given):
        before = self.state()
        said = self.dev("rename", *args, ok=False, **given)
        self.assertIn(says, said)
        self.assertEqual(before, self.state())
        return said

    def folder(self, name):
        """The folder tmux has for the session."""
        return self.sh("tmux", "display-message", "-p", "-t", f"={self.full(name)}:", "#{session_path}").stdout.strip()

    def notes(self, name):
        return renames.read_notes(renames.notes_of(self.wt(name)))

    def branch(self, name):
        return self.git("symbolic-ref", "--short", "HEAD", where=self.wt(name)).stdout.strip()

    def assert_named(self, name, branch=None):
        """The worktree has the name everywhere, and dev is done with it."""
        self.assertEqual(branch or name, self.branch(name))
        self.assertEqual(LOCK, self.entry(self.wt(name))["locked"])
        self.assertEqual(str(self.wt(name)), self.folder(f"proj/{name}"))
        self.assertNotIn("doing", self.notes(name))


class RenameTests(RenameCase):
    def test_folder_session_branch_and_archive_go_together_with_what_is_not_committed(self):
        self.dev("old")
        self.dev("rm", "old")
        self.dev("--from", "main", "old")
        (self.home / ".local/share/dev-cli/archive/proj/old/20200101-000000").mkdir(parents=True)
        wt, key = self.wt("old"), self.full("proj/old")[:2]
        (wt / "first.txt").write_text("changed")
        (wt / "new.txt").write_text("new")
        self.sh("git", "init", "-q", str(wt / ".dev"))
        (wt / ".dev/notes/plan.md").write_text("plan")
        self.git("branch", "other", "main")
        self.git("config", "branch.other.devBase", "refs/heads/old")
        self.git("config", "dev.base", "refs/heads/old")
        self.attach("proj/old")
        out = self.dev("rename", "old", "feat/new")
        self.assertIn(f"proj/old is now proj/feat_new, in {self.wt('feat_new')}, on branch feat/new", out)
        self.assertNotIn("claude", out)
        self.assertNotIn("git push", out)
        self.assert_named("feat_new", "feat/new")
        self.assertFalse(wt.exists() or self.branch_exists("old"))
        self.assertEqual("proj/feat_new", self.client_session())
        self.assertEqual(f"{key} proj/feat_new", self.full("proj/feat_new"))
        self.assertEqual([" M first.txt", "?? new.txt"], self.git("status", "--porcelain", where=self.wt("feat_new")).stdout.splitlines())
        self.assertEqual("plan", (self.wt("feat_new") / ".dev/notes/plan.md").read_text())
        self.assertTrue((self.wt("feat_new") / ".dev/.git").is_dir())
        self.assertEqual((["20200101-000000"], []), ([p.name for p in self.archives("feat_new")], self.archives("old")))
        for setting, value in (("branch.other.devBase", "refs/heads/feat/new"), ("dev.base", "refs/heads/feat/new"),
                               ("branch.feat/new.devBase", "refs/heads/main")):
            self.assertEqual(value, self.git("config", setting).stdout.strip())
        # A window made with a key starts there.
        self.sh("tmux", "set-option", "-g", "prefix", "C-b")
        client = self.sh("tmux", "list-clients", "-F", "#{client_name}").stdout.strip()
        self.sh("tmux", "send-keys", "-K", "-c", client, "C-b", "c")
        windows = lambda: self.sh("tmux", "list-windows", "-t", f"={self.full('proj/feat_new')}", "-F", "#{pane_start_path}").stdout.splitlines()
        self.wait_for(lambda: len(windows()) == 2, "a window")
        self.assertEqual(str(self.wt("feat_new")), windows()[-1])

    def test_in_its_session_the_new_name_is_enough_and_a_closed_one_is_renamed_too(self):
        self.dev("old")
        self.dev("shut")
        self.dev("close", "shut")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"),
                f"{sys.executable} {DEV} rename new > {self.root}/said 2>&1; echo done >> {self.root}/said", "Enter")
        self.wait_for(lambda: "done" in (self.root / "said").read_text() if (self.root / "said").exists() else False, "dev rename")
        self.assertIn("proj/old is now proj/new", (self.root / "said").read_text())
        self.assert_named("new")
        self.dev("rename", "shut", "closed")
        self.assertEqual("closed", self.branch("closed"))
        self.assertFalse(self.has_session("proj/closed"))
        self.dev("closed")
        self.assert_named("closed")

    def test_a_name_with_the_same_folder_is_only_the_branchs(self):
        self.dev("feat/x")
        self.dev("--from", "feat/x", "on-top")
        pid = self.type_in_new_window("proj/feat_x", "sleep 60")
        self.assertIn("the branch", self.dev("rename", "feat/x", "feat-x"))
        self.assert_named("feat_x", "feat-x")
        self.assertEqual("refs/heads/feat-x", self.git("config", "branch.on-top.devBase").stdout.strip())
        self.assertEqual("feat-x", self.ls()["proj/feat_x"]["branch"])
        self.sh("pgrep", "-P", pid, "sleep")
        # And the folder alone, where the branch has the name already.
        self.sh("pkill", "-P", pid, "sleep")
        self.git("branch", "-m", "feat-x", "better", where=self.wt("feat_x"))
        self.dev("rename", "feat_x", "better")
        self.assert_named("better")

    def test_the_remote_branch_stays_with_the_commands_that_rename_it(self):
        self.dev("old")
        self.git("push", "-q", "-u", "origin", "old", where=self.wt("old"))
        out = self.dev("rename", "old", "new")
        self.assertIn("  git push -u origin new\n  git push origin --delete old\n", out)
        self.assertEqual("refs/heads/old", self.git("config", "branch.new.merge").stdout.strip())
        # A fork's, whose upstream stays the one it has.
        self.dev("from")
        self.git("push", "-q", "-u", "upstream", "from", where=self.wt("from"))
        self.git("push", "-q", "origin", "from", where=self.wt("from"))
        self.git("config", "branch.from.pushRemote", "origin")
        self.assertIn("  git push origin to\n  git push origin --delete from\n", self.dev("rename", "from", "to"))

    def test_archives_of_the_new_name_stay_and_those_of_the_old_join_them(self):
        self.dev("old")
        archive = self.home / ".local/share/dev-cli/archive/proj"
        for one, text in (("old/1", "a"), ("old/2", "b"), ("new/2", "c")):
            (archive / one).mkdir(parents=True)
            (archive / one / "note").write_text(text)
        self.assertIn(f"{archive}/new/2 is there already, so {archive}/old/2 stays", self.dev("rename", "old", "new"))
        self.assertEqual({"new/1/note": "a", "new/2/note": "c", "old/2/note": "b"},
                         {str(p.relative_to(archive)): p.read_text() for p in archive.rglob("note")})

    def test_what_is_in_the_way_of_the_name_refuses(self):
        self.dev("old")
        for name, says in (("a..b", "no name git takes"), ("HEAD", "no name git takes"), ("main", "a branch main already"), ("main/x", "beside main"),
                           ("old", "has that name already")):
            self.refused("old", name, says=says)
        self.git("branch", "deep/er")
        self.refused("old", "deep", says="beside deep/er")
        os.symlink("/nowhere", self.wt("link"))
        self.refused("old", "link", says="is there already")
        self.git("worktree", "add", "-q", "-b", "else", str(self.root / "taken"))
        self.refused("old", "taken", says="git has a worktree of that name")
        self.dev("gone")
        self.sh("rm", "-r", str(self.wt("gone")))
        self.git("branch", "-m", "gone", "was", check=False)
        self.refused("old", "gone", says="already")
        self.sh("tmux", "new-session", "-d", "-s", "dz proj/open")
        self.refused("old", "open", says="a tmux session dz proj/open already")
        self.dev("rename", "old", "old/er")  # git can.
        self.assert_named("old_er", "old/er")

    def test_a_name_that_differs_in_case_refuses_only_where_files_do_not(self):
        self.dev("old")
        (self.main / ".git/head").write_text("")  # As a file system that does not tell case apart answers.
        self.refused("old", "OLD", says="does not tell from OLD")
        self.refused("old", "Main", says="a branch main already, which the file system here does not tell from Main")
        (self.main / ".git/head").unlink()
        self.dev("rename", "old", "OLD")
        self.assert_named("OLD")

    def test_what_would_not_outlive_the_move_refuses(self):
        self.dev("old")
        wt = self.wt("old")
        self.refused("main", "x", says="is the main checkout")
        self.refused("nothing", "x", says="no worktree for nothing")
        self.refused("x", says="not in the session of a worktree")
        self.git("worktree", "add", "-q", "-b", "byhand", str(self.root / "byhand"))
        self.refused("byhand", "x", says="dev did not make")
        self.git("worktree", "add", "-q", "-b", "inner", str(wt / ".dev/tmp/inner"))
        self.refused("old", "x", says=str(wt / ".dev/tmp/inner"))
        self.git("worktree", "remove", str(wt / ".dev/tmp/inner"))
        self.type_in_new_window("proj/old", "sleep 60")
        self.refused("old", "x", says="sleep 60")
        self.sh("tmux", "kill-window", "-t", f"={self.full('proj/old')}:1")
        self.refused("old", "x", says="for the developer", env={"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x"})
        (wt / "first.txt").write_text("ours")
        self.git("commit", "-qam", "ours", where=wt)
        self.git("branch", "theirs", "main")
        for start, busy, stop in ((["bisect", "start"], "bisect", ["bisect", "reset"]),
                                  (["rebase", "-x", "false", "main~0", "--force-rebase"], "rebase", ["rebase", "--abort"]),
                                  (["merge", "--no-ff", "--no-commit", "side"], "merge", ["merge", "--abort"]),
                                  (["cherry-pick", "side2"], "cherry-pick", ["cherry-pick", "--abort"]),
                                  (["revert", "HEAD~1"], "revert", ["revert", "--abort"])):
            if busy == "merge":
                self.git("worktree", "add", "-q", "-b", "side", str(self.root / "side"), "main")
                self.commit("side", "second")
                self.git("switch", "-q", "-c", "side2", where=self.root / "side")
                (self.root / "side/first.txt").write_text("theirs")
                self.git("commit", "-qam", "theirs", where=self.root / "side")
            if busy == "revert":
                for text in ("more", "most"):
                    (wt / "first.txt").write_text(text)
                    self.git("commit", "-qam", text, where=wt)
            self.git(*start, where=wt, check=False)
            with self.subTest(busy):
                self.refused("old", "x", says=f"a git {busy} is under way")
            self.git(*stop, where=wt)
        self.git("checkout", "-q", "--detach", where=wt)
        self.refused("old", "x", says="no branch checked out")

    def test_submodules_refuse_only_once_they_are_fetched(self):
        self.add_submodule()
        for name in ("empty", "full"):
            self.dev("--from", "main", name)
        self.dev("rename", "empty", "still")
        self.assert_named("still")
        self.git("submodule", "update", "--init", "-q", where=self.wt("full"))
        said = self.refused("full", "x", says="git submodule deinit --all")
        self.sh("sh", "-c", re.search(r"git submodule deinit .*", said)[0], cwd=self.wt("full"))
        self.dev("rename", "full", "x")
        self.assert_named("x")

    def test_a_shell_goes_by_the_new_folder(self):
        self.dev("old")
        shell = DEV.parent / "install/dev-shell.bash"
        script = (f'. {shell}; cd "$1"; mkdir ../new; rmdir ../new; mv "$1" "$2"; (exit 7); eval "$PROMPT_COMMAND"; echo "$? $PWD $DEV_PROMPT_PWD"; '
                  'mkdir "$1"; PWD="$1"; eval "$PROMPT_COMMAND"; echo "$PWD"')
        a, b = self.wt("one"), self.wt("two")
        a.mkdir()
        self.assertEqual([f"7 {b} proj/two", str(b)], self.sh("bash", "-c", script, "bash", str(a), str(b)).stdout.splitlines())

    @real_server
    def test_a_new_worktree_with_the_old_name_and_the_renamed_one_are_told_apart(self):
        self.dev("old")
        (self.wt("old") / "mine").write_text("first")
        browser = "web-1 proj/old"
        self.sh("tmux", "new-session", "-d", "-t", f"={self.full('proj/old')}", "-s", browser)
        self.dev("rename", "old", "new")
        self.assertNotIn(browser, self.sessions())
        self.dev("--from", "main", "old")
        (self.wt("old") / "a").write_text("second")
        self.assert_named("old")
        self.assert_named("new")
        rows = self.ls()
        self.assertEqual({"proj/old": "old", "proj/new": "new"}, {name: rows[name]["branch"] for name in ("proj/old", "proj/new")})
        for name in ("old", "new"):
            (self.wt(name) / f"{name}.txt").write_text(name)
            pane = self.pane_of(f"proj/{name}")
            self.sh("tmux", "send-keys", "-t", pane, f"cd -P . && {sys.executable} {DEV} share {name}.txt", "Enter")
            self.wait_for((self.wt(name) / ".dev/share/log.jsonl").exists, "dev share")
            [entry] = self.shared(self.wt(name))
            code, _, body = self.request("GET", f"/proj/{name}/files/{entry['file']}")
            self.assertEqual((200, name.encode()), (code, body))
        state = json.loads(self.request("GET", "/state")[2])
        self.assertEqual({"proj": "main", "proj/old": "old", "proj/new": "new"},
                         {one["name"]: one["label"] for repo in state["repos"] for one in repo["worktrees"]})
        # Outside a repository dev rm goes by the folder tmux has.
        for name in ("old", "new"):
            self.sh("rm", *map(str, (p for p in self.wt(name).iterdir() if p.is_file() and p.name not in (".git", "first.txt"))))
        self.dev("rm", "proj/new", cwd=self.root)
        self.assertTrue(self.wt("old").exists() and not self.wt("new").exists())
        self.assertEqual((1, 0), (len(self.archives("new")), len(self.archives("old"))))


class AgentTests(RenameCase):
    def setUp(self):
        super().setUp()
        self.agent_setup()
        for kind in ("claude", "codex", "agy"):
            (self.root / "bin" / kind).write_text(KEEPS)

    def start(self, branch, line, sub="", prefix=""):
        """The agent line starts, in a window of its own; its name in herdr-core."""
        folder = self.wt(branch) / sub
        (folder / ".dev").mkdir(parents=True, exist_ok=True)
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full(f'proj/{branch}')}:", "-c", str(folder)).stdout.strip()
        name = self.start_agent(pane, prefix=prefix, kind=line)
        if line.startswith("codex"):
            self.wait_for(lambda: "Job" in str(self.live()[name].get("title")), "its title")
        return name

    def live(self):
        return {t["name"]: t for t in self.hc_live()}

    def starts(self):
        file = self.home / "starts.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def back(self, names, session):
        """Wait until just the agents of these names run, idle, in the session."""
        self.wait_for(lambda: {(name, t["labels"]["dev.session"], agents.agent_word(t)) for name, t in self.live().items()}
                      == {(name, session, "idle") for name in names}, f"{names} in {session}")
        self.wait_for(lambda: "Job" in str(self.live()[names[-1]].get("title")) or not any("codex" in n for n in names[-1:]), "a title")

    def test_agents_come_back_in_their_panes_with_their_options_and_conversations(self):
        self.dev("old")
        claude = self.start("old", "claude --model opus 'fix the login'", prefix="FOO=bar ")
        codex = self.start("old", "codex -s read-only", sub="sub")
        ids = {name: t["labels"]["dev.id"] for name, t in self.live().items()}
        first = self.starts()
        self.refused("old", "new", says="--yes has it done without")
        out = self.dev("rename", "old", "new", "--yes")
        self.back([claude, codex], "proj/new")
        self.assert_named("new")
        self.assertRegex(out, r"dev: proj-claude-old-1, proj-codex-job-\w+ start again in their panes")
        self.assertIn(f"  claude --resume {first[0]['own']}\n", out)
        new = str(self.wt("new"))
        again = {one["kind"]: one for one in self.starts()[2:]}
        self.assertEqual({"kind": "claude", "args": ["--resume", first[0]["own"], "--model", "opus"], "cwd": new, "pwd": new, "own": first[0]["own"],
                          "foo": "bar"}, again["claude"])
        self.assertEqual(["--no-daemon", "resume", "-C", f"{new}/sub", first[1]["own"], "-s", "read-only"], again["codex"]["args"])
        self.assertEqual(f"{new}/sub", again["codex"]["cwd"])
        self.assertEqual(ids, {name: t["labels"]["dev.id"] for name, t in self.live().items()})
        self.assertNotIn("agents", self.notes("new"))
        panes = self.dev("ls", "-l")
        self.assertRegex(panes, r"1\.0 +proj-claude-old-1 +idle")
        # And once more, after which an agent you quit does not come back.
        self.dev("rename", "new", "newer", "--yes")
        self.back([claude, codex], "proj/newer")
        self.assertEqual([one["own"] for one in first], [one["own"] for one in sorted(self.starts()[4:], key=lambda one: one["kind"])])
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/newer')}:1", "C-d")
        self.back([codex], "proj/newer")
        time.sleep(1)
        self.assertEqual((6, [codex]), (len(self.starts()), list(self.live())))

    def test_you_are_asked_once_with_what_each_agent_shows(self):
        self.dev("old")
        name = self.start("old", "claude --verbose")
        self.sh("herdr-core", "send", name, "a draft of mine", env=self.hc_env())
        self.back([name], "proj/old")
        run = lambda: self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), f"{sys.executable} {DEV} rename new", "Enter")
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", self.pane_of("proj/old")).stdout
        before = self.state()
        run()
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        for says in ("proj-claude-old-1", f"claude --resume {self.starts()[0]['own']} --verbose", "| got: a draft of mine", "/rewind"):
            self.assertIn(says, screen())
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "n", "Enter")
        self.wait_for(lambda: "nothing is renamed" in screen(), "the answer")
        self.assertEqual(before, self.state())
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "clear", "Enter")
        self.wait_for(lambda: "[y/N]" not in screen(), "a clear screen")
        run()
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "y", "Enter")
        self.back([name], "proj/new")
        self.assert_named("new")

    def test_an_agent_without_a_conversation_yet_starts_a_new_one(self):
        self.dev("old")
        (self.wt("old") / ".dev/fresh").touch()
        name = self.start("old", "claude --model opus")
        self.dev("rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assertEqual(["--model", "opus"], self.starts()[1]["args"])

    def test_an_agent_that_cannot_come_back_refuses_with_the_way_on(self):
        self.dev("old")
        name = self.start("old", "claude")
        send = lambda text: self.sh("herdr-core", "send", "--force", name, text, env=self.hc_env())
        state = lambda: agents.agent_word(self.live()[name])
        for text, word in (("work", "working"), ("block", "blocked")):
            send(text)
            self.wait_for(lambda: state() == word, word)
            said = self.refused("old", "new", "--yes", says=f"it is {word}, not idle")
            self.assertIn(f"claude --resume {self.starts()[0]['own']}", said)
            send("rest")
        self.back([name], "proj/old")
        # On a pane that dev __attach put back.
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/old')}:1", "C-\\")
        self.wait_for(lambda: self.sh("pgrep", "-f", f"herdr-core attach {name}$", check=False).returncode, "the pane to leave it")
        self.refused("old", "new", "--yes", says="not in a pane any more")
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/old')}:").stdout.strip()
        self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {DEV} __attach {name}", "Enter")
        self.wait_for(lambda: not self.sh("pgrep", "-f", f"herdr-core attach {name}$", check=False).returncode, "the attachment")
        self.refused("old", "new", "--yes", says="not in a pane any more")
        self.dev("close", "-f", "old")
        self.dev("old")
        unsure = self.start("old", "codex")
        self.sh("herdr-core", "send", unsure, "title Something else", env=self.hc_env())
        self.wait_for(lambda: self.live()[unsure].get("title") == "Something else", "the title")
        self.assertIn(f"-C {self.wt('new')} is to be added", self.refused("old", "new", "--yes", says="which conversation it has"))
        self.dev("close", "-f", "old")
        for line, says in (("agy", "only Claude Code and Codex"), ("claude --new-thing", "was started with --new-thing"),
                           (f"claude --add-dir {self.wt('old')}/sub", "an option that names")):
            with self.subTest(line):
                self.dev("old")
                self.start("old", line)
                self.refused("old", "new", "--yes", says=says)
                self.dev("close", "-f", "old")
        self.dev("old")
        other = self.start("old", "claude")
        self.dev("two")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/old')}")
        self.git("worktree", "move", "-f", "-f", str(self.wt("old")), str(self.wt("aside")))
        self.git("branch", "-m", "old", "aside")
        self.refused("two", "old", "--yes", says="run on in proj/old")
        self.assertEqual([other], list(self.live()))
        self.silence_hc()
        said = self.dev("rename", "two", "three", ok=False)
        self.assertIn("gives no answer", said)
        self.assertTrue(self.wt("two").exists())

    def test_an_agent_that_turns_to_work_meanwhile_stops_it_and_the_ended_one_comes_back(self):
        self.dev("old")
        one, two = self.start("old", "claude"), self.start("old", "claude --verbose")
        code = f"""if True:
            import sys, time
            sys.path.insert(0, {str(DEV.parent)!r})
            from cli import main, rename
            from common.agents import hc_agents, hc_call
            real = rename.kill_agents
            def kill(agents):
                real(agents)
                hc_call("terminal.send", terminal={two!r}, text="work")
                while next(t for t in hc_agents() if t["name"] == {two!r})["status"]["state"] != "working":
                    time.sleep(0.05)
            rename.kill_agents = kill
            sys.argv = ["dev", "rename", "old", "new", "--yes"]
            main.start()"""
        said = self.sh(sys.executable, "-c", code, cwd=self.main, check=False)
        self.assertEqual(1, said.returncode, said.stdout + said.stderr)
        self.assertIn("it is working, not idle", said.stderr)
        self.wait_for(lambda: len(self.starts()) == 3 and one in self.live(), "the first to come back")
        self.assertEqual((self.starts()[0]["own"], str(self.wt("old"))), (self.starts()[2]["own"], self.starts()[2]["cwd"]))
        self.assert_named("old")
        self.sh("herdr-core", "send", two, "rest", env=self.hc_env())
        self.back([one, two], "proj/old")
        self.dev("rename", "old", "new", "--yes")
        self.back([one, two], "proj/new")

    def test_an_agent_that_does_not_start_again_leaves_the_command(self):
        self.dev("old")
        self.start("old", "claude --verbose")
        own = self.starts()[0]["own"]
        code = KEEPS.replace('sys.exit("No conversation found")', "sys.exit(1)").replace("if back and not os.path.exists(log)", "if back")
        (self.root / "bin/claude").write_text(code)
        self.dev("rename", "old", "new", "--yes")
        pane = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", f"={self.full('proj/new')}:1").stdout
        self.wait_for(lambda: f"cd {self.wt('new')} && claude --resume {own} --verbose" in pane(), "the command")

    def test_killed_anywhere_the_same_command_finishes_it_with_one_agent_for_each_conversation(self):
        self.dev("--from", "main", "one")
        names = [self.start("one", "claude"), self.start("one", "codex")]
        owns = {one["own"] for one in self.starts()}
        old, new, done, n, halfway = "one", "two", 0, -1, 0
        while not done:
            n += 1
            with self.subTest(kill=n):
                killed = self.sh(sys.executable, "-c", KILLED, str(n), str(DEV), "rename", old, new, "--yes", cwd=self.main, check=False)
                done = killed.returncode == 0
                self.assertIn(killed.returncode, (0, 9), killed.stdout + killed.stderr)
                stopped = bool(renames.unfinished(self.main))
                halfway += stopped
                self.wait_for(lambda: len(self.live()) == 2 and all((t.get("status") or {}).get("state") == "idle" for t in self.live().values()),
                              "the agents to come back")
                self.wait_for(lambda: "Job" in str(self.live()[names[1]].get("title")), "a title")
                if not done:
                    if stopped:
                        for command in (["rm"], ["close"], []):
                            for name in (old, new):
                                self.assertIn(f"dev rename {old} {new}", self.dev(*command, name, ok=False))
                    self.dev("rename", old, new, "--yes")
                self.back(names, f"proj/{new}")
                self.assert_named(new)
                self.assertEqual("refs/heads/main", self.git("config", f"branch.{new}.devBase").stdout.strip())
                self.assertFalse(self.branch_exists(old) or self.wt(old).exists() or self.full(f"proj/{old}"))
                last = {one["own"]: one["cwd"] for one in self.starts()}
                self.assertEqual({own: str(self.wt(new)) for own in owns}, last)
            old, new = new, old
        self.assertGreater(n, 7, "the kills reached into the rename")
        self.assertGreater(halfway, 3, "and into what the next one has to finish")

    def test_git_stopped_halfway_is_finished_too(self):
        self.dev("--from", "main", "old")
        file, old, new = renames.notes_of(self.wt("old")), self.wt("old"), self.wt("new")
        renames.write_notes(file, {"doing": {"from": "old", "to": "new", "old": str(old), "new": str(new)}})
        old.rename(new)  # Before git noted it.
        self.git("update-ref", "refs/heads/new", "refs/heads/old")
        self.git("update-ref", "-d", "refs/heads/old")  # Before HEAD and the settings followed.
        self.dev("rename", "old", "new")
        self.assert_named("new")
        self.assertEqual("refs/heads/main", self.git("config", "branch.new.devBase").stdout.strip())

    def test_each_worktrees_archive_has_its_own_conversations(self):
        for order in (("new", "old"), ("old", "new")):
            with self.subTest(order=order):
                (self.home / "starts.jsonl").unlink(missing_ok=True)
                self.dev("old")
                for kind in ("claude", "codex"):
                    self.start("old", kind)
                self.start("old", "claude", sub=".dev/sub")
                self.dev("rename", "old", "new", "--yes")
                self.wait_for(lambda: len(self.starts()) == 6, "the agents")
                before = {one["own"] for one in self.starts()}
                self.start("new", "claude --verbose")
                self.start("new", "codex --search")
                mine = {one["own"] for one in self.starts()}
                self.dev("old")
                self.start("old", "claude --brief")
                self.start("old", "codex --oss")
                theirs = {one["own"] for one in self.starts()} - mine
                self.assertEqual((3, 5, 2), (len(before), len(mine), len(theirs)))
                for name in ("old", "new"):
                    self.dev("close", "-f", name)
                    self.wait_for(lambda: not [t for t in self.hc_live() if t["labels"]["dev.session"] == f"proj/{name}"], "them to end")
                for name in order:
                    self.dev("rm", name)
                for name, owns in (("old", theirs), ("new", mine)):
                    sessions = self.archives(name)[-1] / "sessions"
                    index = (sessions / "index.txt").read_text()
                    self.assertEqual(owns, {own for own in mine | theirs if own in index}, name)
                    self.assertEqual(owns, {re.search(r"[0-9a-f-]{36}$", p.stem)[0] for p in sessions.glob("c*/*.jsonl")}, name)
                for one in self.starts()[:3]:
                    at = one["cwd"].replace(str(self.wt("old")), str(self.wt("new")))
                    self.assertIn(f"  codex resume -C {at} {one['own']}\n" if one["kind"] == "codex" else
                                  f"  cd {at} && claude --resume {one['own']}\n" if ".dev/sub" in at else f"  claude --resume {one['own']}\n", index)
                # Restored, it still has them, and the other still does not.
                self.dev("new")
                self.assertEqual(before, {*self.notes("new")["conversations"]})
                self.dev("old")
                self.dev("rm", "old")
                self.dev("rm", "new")
                self.assertEqual(mine, {own for own in mine | theirs if own in (self.archives("new")[-1] / "sessions/index.txt").read_text()})
                self.sh("rm", "-r", *map(str, (self.home / ".claude", self.home / ".codex", self.home / ".local/share/dev-cli/archive")))


if __name__ == "__main__":
    unittest.main()
