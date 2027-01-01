"""dev wt rename: a worktree by another name, with what it holds, its session and its agents."""

import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import threading
import unittest
from pathlib import Path

from support import DEV, FAKE_AGENT, LOCK, DevCase, Terminal, real_server

sys.path.insert(0, str(DEV.parent))
from common import agents, renames, repositories  # noqa: E402
from common.runtime import Fail  # noqa: E402

# What dev wt rename goes by of Claude Code and Codex, which each note in ~/starts.jsonl how they were started. Claude Code: a file
# for its process that names its session, and a transcript, from the start on unless .dev/fresh is there, that --resume needs.
# Codex: a lock and, likewise, a log for its session, whose name its title has, and the id where it is to have that.
# Antigravity: from the first prompt on a lock it holds on the conversation on its screen, and a row with its folders. OpenCode:
# a row with the folder it works in, wherever it is started, and what dev's plugin reports, src/opencode/dev.js.
# As seen of Claude Code 2.1.358, Codex 0.180.0, Antigravity 1.6.7 and OpenCode 1.18.34.
KEEPS = r"""#!/usr/bin/env python3
import atexit, base64, fcntl, glob, json, os, signal, sqlite3, sys, time, uuid
kind, home, args = os.path.basename(sys.argv[0]), os.path.expanduser("~"), sys.argv[1:]
if kind in ("claude", "codex") and not {"--help", "--version"} & {*args}:
    if "-C" in args:
        os.chdir(args[args.index("-C") + 1])
    asked = args.index("--resume") + 1 if "--resume" in args else args.index("-C") + 2 if "resume" in args and "-C" in args else len(args)
    back = args[asked:] and not args[asked].startswith("-")
    listed = not back and bool({"--resume", "resume"} & {*args})  # Its list of conversations, of which none is picked yet.
    own = args[asked] if back else str(uuid.uuid4())
    with open(home + "/starts.jsonl", "a") as f:
        f.write(json.dumps({"kind": kind, "args": args, "cwd": os.getcwd(), "pwd": os.environ.get("PWD"), "own": own, "foo": os.environ.get("FOO")}) + "\n")
    where = home + ("/.claude/projects/" + "".join(c if c.isalnum() else "-" for c in os.getcwd()) if kind == "claude" else "/.codex/sessions/2026/12/26")
    os.makedirs(where, exist_ok=True)
    pattern = f"{home}/.claude/projects/*/{own}.jsonl" if kind == "claude" else f"{where}/rollout-2026-12-26T00-00-00-{own}.jsonl"
    log = (glob.glob(pattern) or [f"{where}/{own}.jsonl" if kind == "claude" else pattern])[0]
    if back and not os.path.exists(log):
        sys.exit("No conversation found")
    if not listed and not os.path.exists(".dev/fresh"):
        with open(log, "a") as f:
            f.write(json.dumps({"type": "user", "cwd": os.getcwd(), "message": {"content": "hi"}} if kind == "claude" else {"type": "session_meta", "payload": {
                "id": own, "cwd": os.getcwd(), "source": "cli", "thread_source": "user"}}) + "\n")
    if kind == "claude":
        os.makedirs(home + "/.claude/sessions", exist_ok=True)
        with open(f"{home}/.claude/sessions/{os.getpid()}.json", "w") as f:
            json.dump({"pid": os.getpid(), "sessionId": own, "startedAt": time.time() * 1000}, f)
        atexit.register(lambda: os.unlink(f"{home}/.claude/sessions/{os.getpid()}.json"))  # Not when it is killed.
    elif not listed:
        os.makedirs(home + "/.codex/thread-writer-locks", exist_ok=True)
        lock = open(f"{home}/.codex/thread-writer-locks/{own}.lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(home + "/.codex/session_index.jsonl", "a") as f:
            f.write(json.dumps({"id": own, "thread_name": "Job " + own[:8]}) + "\n")
        shown = f" | {own[:29]}..." if "thread-id" in str(args) else ""  # Of one that has no log yet as well.
        print(f"\033]2;Job {own[:8]}{shown}\007", end="", flush=True)

store = home + ("/.gemini/antigravity-cli" if kind == "agy" else "/.local/share/opencode")
def rows(change, *given):
    os.makedirs(store, exist_ok=True)
    with sqlite3.connect(store + ("/conversation_summaries.db" if kind == "agy" else "/opencode.db")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id text PRIMARY KEY, title text, "
                   "parent_conversation_id text, workspace_uris text)")
        db.execute("CREATE TABLE IF NOT EXISTS session (id text PRIMARY KEY, title text, directory text, parent_id text, time_created int)")
        for table in ("message", "part"):
            db.execute(f"CREATE TABLE IF NOT EXISTS {table} (session_id text)")
        return db.execute(change, given).fetchall()
if kind == "opencode" and args[:1] == ["export"]:
    while os.path.exists(home + "/slow"):
        time.sleep(0.05)
    [(own, title, at)] = rows("SELECT id, title, directory FROM session WHERE id = ?", args[-1])
    print(json.dumps({"info": {"id": own, "title": title, "directory": at}, "messages": rows("SELECT * FROM message WHERE session_id = ?", own)}))
    sys.exit(0)
if kind == "opencode" and args[:1] == ["import"]:
    while os.path.exists(home + "/slowimport"):
        time.sleep(0.05)
    if os.path.exists(home + "/noimport"):
        sys.exit("no room")
    info = json.load(open(args[-1]))["info"]
    rows("UPDATE session SET directory = ? WHERE id = ?", os.getcwd(), info["id"])  # Whatever the file says.
    sys.exit(0)
if kind in ("agy", "opencode") and not {"--help", "--version"} & {*args}:
    flag = "--conversation" if kind == "agy" else "-s"
    own = args[args.index(flag) + 1] if flag in args else ""
    if kind == "agy" and own and not os.path.exists(f"{store}/conversations/{own}.db"):
        own = ""  # It begins another, and does not say so.
    works = [at for at, in rows("SELECT directory FROM session WHERE id = ?", own)] if kind == "opencode" and own else [os.getcwd()]
    if not works:
        sys.exit("Session not found")
    if not own and not os.path.exists(".dev/fresh") and "agentview" not in args:  # Else nothing is said yet.
        own = str(uuid.uuid4()) if kind == "agy" else "ses_" + uuid.uuid4().hex[:26]
        if kind == "agy":
            rows("INSERT INTO conversation_summaries VALUES (?, ?, '', ?)", own, "Job " + own[:8], json.dumps(["file://" + os.getcwd()]))
        else:
            rows("INSERT INTO session VALUES (?, ?, ?, NULL, 1)", own, "Job " + own[4:12], os.getcwd())
            rows("INSERT INTO message VALUES (?)", own)
    with open(home + "/starts.jsonl", "a") as f:
        f.write(json.dumps({"kind": kind, "args": args, "cwd": os.getcwd(), "works": works[0], "own": own}) + "\n")
    for number in (signal.SIGTERM, signal.SIGHUP):  # Which both end by as if you had quit them.
        signal.signal(number, lambda *_: os._exit(0))
    if kind == "agy":
        rows("SELECT 1")
        listing = open(store + "/conversation_summaries.db")
    if kind == "agy" and own:
        for folder in ("presence", "conversations"):
            os.makedirs(f"{store}/{folder}", exist_ok=True)
        conversation, lock = open(f"{store}/conversations/{own}.db", "a"), open(f"{store}/presence/{own}.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()  # It only warns that another has it open.
    if kind == "opencode" and os.path.exists(os.environ.get("OPENCODE_TUI_CONFIG", "")):
        SHOWN = ":msg=" + base64.b64encode((own or "no session").encode()).decode()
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


# Runs dev with meet(method, given) called before each call to herdr-core, which
# goes on unless that raises something or gives an answer itself.
MEETS = r"""
import os, sys, time
sys.path.insert(0, {src!r})
from cli import main, rename
from common import agents
from common.runtime import Fail
real, seen = agents.hc_call, []
{meet}
def hc_call(method, **given):
    seen.append(method)
    said = meet(method, given)
    return real(method, **given) if said is None else said
agents.hc_call = rename.hc_call = hc_call
main.start()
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

    def test_a_folder_of_the_worktree_that_codex_is_given_goes_along(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(os.path.realpath(folder))
            (root / "one/sub").mkdir(parents=True)
            run = lambda *args: subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); from common.agents import in_it; print(in_it(sys.argv[3:], sys.argv[2]))",
                                                str(DEV.parent), str(root / "one"), *args], cwd=root / "one", capture_output=True, text=True).stdout.strip()
            self.assertEqual(str(["resume", "-C", ".", "ID", "--", "-C", f"{root}/one"]), run("resume", "-C", f"{root}/one", "ID", "--", "-C", f"{root}/one"))
            self.assertEqual(str(["-C", "sub", "-m", "x"]), run(f"--cd={root}/one/sub", "-m", "x"))
            self.assertEqual(str(["-C", str(root)]), run("-C", str(root)))

    def test_an_option_dev_does_not_know_is_not_guessed_at(self):
        for kind, args in (("claude", "--new-thing x"), ("claude", "--cloud"), ("claude", "--no-session-persistence"), ("claude", "-cz"),
                           ("codex", "--remote x"), ("codex", "--worktree")):
            with self.subTest(args=args), self.assertRaises(Fail) as refused:
                agents.again(kind, args.split(), "ID", "/new")
            self.assertIn(args.split()[0], str(refused.exception))


    def test_what_an_agent_is_started_again_with_is_read_only_in_the_shape_it_has(self):
        good = {"pid": 1, "args": [], "notes": "x"}
        for said, read in ((json.dumps(good), good), ("12", {}), ("no", {}), ("[]", {}), ('{"pid": "1", "args": [], "notes": "x"}', {}), ('{"pid": 1}', {})):
            self.assertEqual(read, agents.returns({"labels": {"dev.again": said}}))
        self.assertEqual({}, agents.returns({"labels": {}}))


class RenameCase(DevCase):
    def state(self):
        """All that dev wt rename changes, to see that it did not."""
        data = self.home / ".local/share/dev-cli"
        return {"worktrees": self.git("worktree", "list", "--porcelain").stdout, "refs": self.git("for-each-ref").stdout,
                "config": (self.main / ".git/config").read_text(), "notes": [str(p) for p in self.main.glob(".git/worktrees/*/dev-rename*")],
                "sessions": self.sh("tmux", "list-sessions", "-F", "#{session_name} #{session_path}", check=False).stdout,
                "files": sorted(str(p) for top in ("worktrees", "archive") for p in (data / top).rglob("*") if ".git/" not in str(p)),
                "agents": sorted((t["name"], t["pid"], str(t["labels"])) for t in self.hc_live())}

    def refused(self, *args, says, **given):
        before = self.state()
        said = self.dev("wt", "rename", *args, ok=False, **given)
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

    def relative(self, name):
        """Have the worktree's .git name git's folder for it by a relative path, as with worktree.useRelativePaths."""
        dotgit = self.wt(name) / ".git"
        target = dotgit.read_text().removeprefix("gitdir:").strip()
        dotgit.write_text(f"gitdir: {os.path.relpath(self.wt(name) / target, self.wt(name))}\n")

    def assert_named(self, name, branch=None):
        """The worktree has the name everywhere, and dev is done with it."""
        self.assertEqual(branch or name, self.branch(name))
        self.assertEqual(LOCK, self.entry(self.wt(name))["locked"])
        self.assertEqual(str(self.wt(name)), self.folder(f"proj/{name}"))
        self.assertNotIn("doing", self.notes(name))


class RenameTests(RenameCase):
    def test_folder_session_branch_and_archive_go_together_with_what_is_not_committed(self):
        self.dev("wt", "open", "old")
        self.dev("wt", "rm", "old")
        self.dev("wt", "open", "--from", "main", "old")
        (self.home / ".local/share/dev-cli/archive/proj/old/20200101-000000").mkdir(parents=True)
        wt, key = self.wt("old"), self.full("proj/old")[:2]
        (wt / "first.txt").write_text("changed")
        (wt / "new.txt").write_text("new")
        self.sh("git", "init", "-q", str(wt / ".dev"))
        (wt / ".dev/notes/plan.md").write_text("plan")
        self.git("branch", "other", "main")
        self.git("config", "branch.other.devBase", "refs/heads/old")
        self.git("config", "dev.base", "refs/heads/old")
        types = self.attach("proj/old")
        out = self.dev("wt", "rename", "old", "feat/new")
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
        types("\x02c")
        windows = lambda: self.sh("tmux", "list-windows", "-t", f"={self.full('proj/feat_new')}", "-F", "#{pane_current_path}").stdout.splitlines()
        self.wait_for(lambda: len(windows()) == 2 and os.path.realpath(windows()[-1]) == os.path.realpath(self.wt("feat_new")), "a window there")

    def test_in_its_session_the_new_name_is_enough_and_a_closed_one_is_renamed_too(self):
        self.dev("wt", "open", "old")
        self.dev("wt", "open", "shut")
        self.dev("wt", "close", "shut")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"),
                f"{sys.executable} {DEV} wt rename new > {self.root}/said 2>&1; echo done >> {self.root}/said", "Enter")
        self.wait_for(lambda: "done" in (self.root / "said").read_text() if (self.root / "said").exists() else False, "dev wt rename")
        self.assertIn("proj/old is now proj/new", (self.root / "said").read_text())
        self.assert_named("new")
        self.dev("wt", "rename", "shut", "closed")
        self.assertEqual("closed", self.branch("closed"))
        self.assertFalse(self.has_session("proj/closed"))
        self.dev("wt", "open", "closed")
        self.assert_named("closed")

    def test_a_name_with_the_same_folder_is_only_the_branchs(self):
        self.dev("wt", "open", "feat/x")
        self.dev("wt", "open", "--from", "feat/x", "on-top")
        pid = self.type_in_new_window("proj/feat_x", "sleep 60")
        self.assertIn("the branch", self.dev("wt", "rename", "feat/x", "feat-x"))
        self.assert_named("feat_x", "feat-x")
        self.assertEqual("refs/heads/feat-x", self.git("config", "branch.on-top.devBase").stdout.strip())
        self.assertEqual("feat-x", self.ls()["proj/feat_x"]["branch"])
        self.sh("pgrep", "-P", pid, "sleep")
        # And the folder alone, where the branch has the name already.
        self.sh("pkill", "-P", pid, "sleep")
        self.git("branch", "-m", "feat-x", "better", where=self.wt("feat_x"))
        self.dev("wt", "rename", "feat_x", "better")
        self.assert_named("better")

    def test_a_branch_whose_name_only_begins_the_same_keeps_its_settings(self):
        for old, new in (("v1", "v2"), ("feat", "other")):
            near = [f"{old}.1", f"{old}-1"]
            self.dev("wt", "open", old)
            self.git("config", "--remove-section", f"branch.{old}", check=False)
            for one in near:
                self.git("config", f"branch.{one}.devBase", f"refs/heads/{one}")
            self.dev("wt", "rename", old, new)
            self.assert_named(new)
            self.assertEqual([f"refs/heads/{one}" for one in near], [self.git("config", f"branch.{one}.devBase").stdout.strip() for one in near])

    def test_the_remote_branch_stays_with_the_commands_that_rename_it(self):
        self.dev("wt", "open", "old")
        self.git("push", "-q", "-u", "origin", "old", where=self.wt("old"))
        out = self.dev("wt", "rename", "old", "new")
        self.assertIn("  git push -u origin new\n  git push origin --delete old\n", out)
        self.assertEqual("refs/heads/old", self.git("config", "branch.new.merge").stdout.strip())
        # A fork's, whose upstream stays the one it has.
        self.dev("wt", "open", "from")
        self.git("push", "-q", "-u", "upstream", "from", where=self.wt("from"))
        self.git("push", "-q", "origin", "from", where=self.wt("from"))
        self.git("config", "branch.from.pushRemote", "origin")
        self.assertIn("  git push origin to\n  git push origin --delete from\n", self.dev("wt", "rename", "from", "to"))

    def test_a_remote_branch_of_an_earlier_name_is_told_of_at_each_rename_until_it_has_the_name(self):
        self.dev("wt", "open", "spike/x")
        self.git("push", "-q", "-u", "origin", "spike/x", where=self.wt("spike_x"))
        self.dev("wt", "rename", "spike/x", "feat/bill")
        out = self.dev("wt", "rename", "feat/bill", "feat/billing")
        self.assertIn("  git push -u origin feat/billing\n  git push origin --delete spike/x\n", out)
        self.assertNotIn("git push", self.dev("wt", "rename", "feat/billing", "spike/x"))  # The one it tracks.
        self.dev("wt", "rename", "spike/x", "feat/billing")
        self.git("push", "-q", "-u", "origin", "feat/billing", where=self.wt("feat_billing"))
        out = self.dev("wt", "rename", "feat/billing", "spike/x")
        self.assertIn("  git push -u origin spike/x\n  git push origin --delete feat/billing\n", out)
        for line in out.splitlines():
            if line.startswith("  git push"):
                self.git(*line.split()[1:], where=self.wt("spike_x"))
        self.git("push", "-q", where=self.wt("spike_x"))
        # The one it was begun from is not its own.
        self.git("branch", "-q", "-u", "origin/main", "spike/x")
        out = self.dev("wt", "rename", "spike/x", "last")
        self.assertIn("  git push origin last\n  git push origin --delete spike/x\n", out)
        self.assertNotIn("main", out.partition("git push")[2])

    def test_archives_of_the_new_name_stay_and_those_of_the_old_join_them(self):
        self.dev("wt", "open", "old")
        archive = self.home / ".local/share/dev-cli/archive/proj"
        for one, text in (("old/1", "a"), ("old/2", "b"), ("new/2", "c")):
            (archive / one).mkdir(parents=True)
            (archive / one / "note").write_text(text)
        self.assertIn(f"{archive}/new/2 is there already, so {archive}/old/2 stays", self.dev("wt", "rename", "old", "new"))
        self.assertEqual({"new/1/note": "a", "new/2/note": "c", "old/2/note": "b"},
                         {str(p.relative_to(archive)): p.read_text() for p in archive.rglob("note")})

    def test_a_worktree_that_git_names_by_a_relative_path(self):
        self.dev("wt", "open", "old")
        self.relative("old")
        self.assertIn("proj/old is now proj/new", self.dev("wt", "rename", "old", "new"))
        self.assert_named("new")
        self.assertEqual("", self.git("status", "--porcelain", where=self.wt("new")).stdout)

    def test_a_copy_leaves_the_originals_worktree_that_git_names_by_a_relative_path(self):
        self.dev("wt", "open", "old")
        self.relative("old")
        copy = self.root / "copy/proj"
        shutil.copytree(self.main, copy, symlinks=True)
        (copy / "sub").mkdir()
        before = self.state()
        for args in (("wt", "rename", "old", "new"), ("wt", "rm", "old")):
            for cwd in (copy, copy / "sub"):  # Neither is the worktree, which the path is relative to.
                self.assertIn(f"belongs to {self.main}/.git, of which this is a copy", self.dev(*args, cwd=cwd, ok=False))
        self.assertEqual(before, self.state())

    def test_a_worktree_git_cannot_read_is_not_said_to_have_lost_its_repository(self):
        self.dev("wt", "open", "old")
        self.relative("old")
        (self.main / ".git/worktrees/old/HEAD").unlink()
        (self.wt("old") / "sub").mkdir()
        for cwd in (self.wt("old"), self.wt("old") / "sub"):
            self.assertIn("not in a git repository", self.dev("wt", "rename", "new", cwd=cwd, ok=False))

    def test_a_worktree_whose_main_checkout_moved_is_told_so_where_git_names_it_by_a_relative_path(self):
        self.dev("wt", "open", "old")
        self.relative("old")
        (self.wt("old") / "sub").mkdir()
        self.main.rename(self.root / "moved")
        for cwd in (self.wt("old"), self.wt("old") / "sub"):
            self.assertIn("cannot find its repository, whose main checkout moved", self.dev("wt", "rename", "new", cwd=cwd, ok=False))

    def test_an_empty_name_refuses(self):
        self.dev("wt", "open", "old")
        for names in (("",), ("old", ""), ("", "new")):
            with self.subTest(names=names):
                self.refused(*names, says="dev: a name for dev wt rename is empty")
        # Also where one name is enough.
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"),
                f"{sys.executable} {DEV} wt rename '' new > {self.root}/said 2>&1; echo done >> {self.root}/said", "Enter")
        self.wait_for(lambda: (self.root / "said").exists() and "done" in (self.root / "said").read_text(), "dev wt rename")
        self.assertIn("is empty", (self.root / "said").read_text())
        self.assert_named("old")

    def test_what_is_in_the_way_of_the_name_refuses(self):
        self.dev("wt", "open", "old")
        for name, says in (("a..b", "no name git takes"), ("HEAD", "no name git takes"), ("main", "a branch main already"), ("main/x", "beside main"),
                           ("old", "has that name already")):
            self.refused("old", name, says=says)
        self.git("branch", "deep/er")
        self.refused("old", "deep", says="beside deep/er")
        os.symlink("/nowhere", self.wt("link"))
        self.refused("old", "link", says="is there already")
        self.git("worktree", "add", "-q", "-b", "else", str(self.root / "taken"))
        self.refused("old", "taken", says="git has a worktree of that name")
        self.dev("wt", "open", "gone")
        self.sh("rm", "-r", str(self.wt("gone")))
        self.git("branch", "-m", "gone", "was", check=False)
        self.refused("old", "gone", says="already")
        self.sh("tmux", "new-session", "-d", "-s", "dz proj/open")
        self.refused("old", "open", says="a tmux session dz proj/open already")
        self.dev("wt", "rename", "old", "old/er")  # git can.
        self.assert_named("old_er", "old/er")

    def test_a_name_that_differs_in_case_refuses_only_where_files_do_not(self):
        self.dev("wt", "open", "old")
        if not (one_case := (self.main / ".git/head").exists()):
            (self.main / ".git/head").write_text("")  # As a file system that does not tell case apart answers.
            [lock] = (self.home / ".local/share/dev-cli/locks").glob("worktree-*-old")
            os.link(lock, lock.with_name(lock.name[:-3] + "OLD"))
        self.refused("old", "OLD", says="does not tell from OLD")
        self.refused("old", "Main", says="a branch main already, which the file system here does not tell from Main")
        if not one_case:
            (self.main / ".git/head").unlink()
            self.dev("wt", "rename", "old", "OLD")
            self.assert_named("OLD")

    def test_what_would_not_outlive_the_move_refuses(self):
        self.dev("wt", "open", "old")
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
            self.dev("wt", "open", "--from", "main", name)
        self.dev("wt", "rename", "empty", "still")
        self.assert_named("still")
        self.git("submodule", "update", "--init", "-q", where=self.wt("full"))
        said = self.refused("full", "x", says="git submodule deinit --all")
        self.sh("sh", "-c", re.search(r"git submodule deinit .*", said)[0], cwd=self.wt("full"))
        self.dev("wt", "rename", "full", "x")
        self.assert_named("x")

    def test_a_virtualenv_in_the_worktree_is_said_at_the_end(self):
        self.dev("wt", "open", "old")
        self.assertNotIn("VIRTUAL_ENV", self.dev("wt", "rename", "old", "new"))
        (self.wt("new") / "venv").mkdir()
        (self.wt("new") / "venv/pyvenv.cfg").touch()
        self.assertIn("keeps the old folder in PATH and VIRTUAL_ENV", self.dev("wt", "rename", "new", "newer"))

    def test_a_shell_goes_by_the_new_folder(self):
        self.dev("wt", "open", "old")
        shell = DEV.parent / "install/dev-shell.bash"
        script = (f'. {shell}; cd "$1"; mkdir ../new; rmdir ../new; mv "$1" "$2"; (exit 7); eval "$PROMPT_COMMAND"; echo "$? $PWD $DEV_PROMPT_PWD"; '
                  'mkdir "$1"; PWD="$1"; eval "$PROMPT_COMMAND"; echo "$PWD"')
        a, b = self.wt("one"), self.wt("two")
        a.mkdir()
        self.assertEqual([f"7 {b} proj/two", str(b)], self.sh("bash", "-c", script, "bash", str(a), str(b)).stdout.splitlines())

    @real_server
    def test_a_new_worktree_with_the_old_name_and_the_renamed_one_are_told_apart(self):
        self.dev("wt", "open", "old")
        (self.wt("old") / "mine").write_text("first")
        browser = "web-1 proj/old"
        self.sh("tmux", "new-session", "-d", "-t", f"={self.full('proj/old')}", "-s", browser, ";", "set-option", "-t", browser, "@dev-browser", "1")
        self.dev("wt", "rename", "old", "new")
        self.assertNotIn(browser, self.sessions())
        self.dev("wt", "open", "--from", "main", "old")
        (self.wt("old") / "a").write_text("second")
        self.assert_named("old")
        self.assert_named("new")
        rows = self.ls()
        self.assertEqual({"proj/old": "old", "proj/new": "new"}, {name: rows[name]["branch"] for name in ("proj/old", "proj/new")})
        for name in ("old", "new"):
            (self.wt(name) / f"{name}.txt").write_text(name)
            pane = self.pane_of(f"proj/{name}")
            self.sh("tmux", "send-keys", "-t", pane, f"cd -P . && {sys.executable} {DEV} web share {name}.txt", "Enter")
            self.wait_for((self.wt(name) / ".dev/share/log.jsonl").exists, "dev web share")
            [entry] = self.shared(self.wt(name))
            code, _, body = self.request("GET", f"/proj/{name}/files/{entry['file']}")
            self.assertEqual((200, name.encode()), (code, body))
        state = json.loads(self.request("GET", "/state")[2])
        self.assertEqual({"proj": "main", "proj/old": "old", "proj/new": "new"},
                         {one["name"]: one["label"] for repo in state["repos"] for one in repo["worktrees"]})
        # Outside a repository dev wt rm goes by the folder tmux has.
        for name in ("old", "new"):
            self.sh("rm", *map(str, (p for p in self.wt(name).iterdir() if p.is_file() and p.name not in (".git", "first.txt"))))
        self.dev("wt", "rm", "proj/new", cwd=self.root)
        self.assertTrue(self.wt("old").exists() and not self.wt("new").exists())
        self.assertEqual((1, 0), (len(self.archives("new")), len(self.archives("old"))))


class ForeignTests(DevCase):
    def test_a_submodule_is_of_the_checkout_it_is_in_and_of_no_copy(self):
        self.add_submodule()
        self.dev("wt", "open", "feat")
        copy = self.root / "copy"
        self.sh("cp", "-r", str(self.main), str(copy))
        for top in (self.main, self.wt("feat")):
            self.sh("git", "-c", "protocol.file.allow=always", "-C", str(top), "submodule", "update", "-q", "--init")
            sub = top / "libs/sub"
            self.assertTrue((sub / ".git").is_file())
            self.assertIsNone(repositories.foreign(self.main, sub))
            self.assertIsNotNone(repositories.foreign(copy, sub))
        self.assertIsNone(repositories.foreign(self.main, self.wt("feat")))
        self.assertEqual(str(self.main / ".git"), repositories.foreign(copy, self.wt("feat")))


class AgentTests(RenameCase):
    def setUp(self):
        super().setUp()
        self.agent_setup()
        for kind in ("claude", "codex", "agy", "opencode"):
            (self.root / "bin" / kind).write_text(KEEPS)

    def silent_when(self, when, says="raise agents.HcSilent()"):
        """The words that run dev as dev does, but herdr-core does what says says where when, of method and given, holds."""
        file = self.root / "met.py"
        file.write_text(MEETS.format(src=str(DEV.parent), meet=f"""def meet(method, given):
            if {when}:
                {says}"""))
        return f"{sys.executable} {file}"

    def noted_and_running(self):
        """Have dev wt rename note the agents of old and leave them running, as when one ends late."""
        said = self.meeting("""def meet(method, given):
            rename.ENDS = 0.5
            if method == "terminal.kill":
                return {}""", "old", "new")
        self.assertIn("has not ended in", said.stderr)

    def start(self, branch, line, sub="", prefix=""):
        """The agent line starts, in a window of its own; its name in herdr-core."""
        folder = self.wt(branch) / sub
        (folder / ".dev").mkdir(parents=True, exist_ok=True)
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full(f'proj/{branch}')}:", "-c", str(folder)).stdout.strip()
        name = self.start_agent(pane, prefix=prefix, kind=line)
        if line.startswith("codex"):
            self.wait_for(lambda: "Job" in str(self.live()[name].get("title")), "its title")
        # Until then the pane is still at starting it, which dev wt rename does not interrupt.
        self.wait_for(lambda: f"herdr-core attach {name}" in self.sh("ps", "-A", "-ww", "-o", "command=").stdout, "its pane")
        return name

    def live(self):
        return {t["name"]: t for t in self.hc_live()}

    def starts(self):
        file = self.home / "starts.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def shown(self, name):
        """What dev calls the agent."""
        return self.live()[name]["labels"]["dev.first"]

    def meeting(self, meet, *names):
        """dev wt rename as MEETS has it."""
        return self.sh(sys.executable, "-c", MEETS.format(src=str(DEV.parent), meet=meet), "wt", "rename", *names, "--yes", cwd=self.main, check=False)

    def quit(self, name):
        self.sh("herdr-core", "kill", name, env=self.hc_env(), check=False)  # Which says that it is not there once it is gone.

    def back(self, names, session):
        """Wait until just the agents of these names run, idle, in the session."""
        self.wait_for(lambda: {(name, t["labels"]["dev.session"], agents.agent_word(t)) for name, t in self.live().items()}
                      == {(name, session, "idle") for name in names}, f"{names} in {session}")
        self.wait_for(lambda: "Job" in str(self.live()[names[-1]].get("title")) or not any("codex" in n for n in names[-1:]), "a title")

    def test_agents_come_back_in_their_panes_with_their_options_and_conversations(self):
        self.dev("wt", "open", "old")
        claude = self.start("old", "claude --model opus 'fix the login'", prefix="FOO=bar ")
        other = self.start("old", "codex -s read-only", sub="sub")
        ids = {name: t["labels"]["dev.id"] for name, t in self.live().items()}
        first = self.starts()
        self.refused("old", "new", says="--yes has it done without")
        out = self.dev("wt", "rename", "old", "new", "--yes")
        self.back([claude, other], "proj/new")
        self.assert_named("new")
        self.assertRegex(out, r"dev: proj-claude-old-1, proj-codex-job-\w* start again in their panes now, with their conversations")
        self.assertNotIn("VIRTUAL_ENV", out)
        latest = [one["own"] for one in first if one["kind"] == "claude"][-1]
        self.assertIn(f"  claude --resume {latest}\n", out)
        new = str(self.wt("new"))
        again = {one["own"]: one for one in self.starts()[2:]}
        self.assertEqual({"kind": "claude", "args": ["--resume", first[0]["own"], "--model", "opus"], "cwd": new, "pwd": new, "own": first[0]["own"],
                          "foo": "bar"}, again[first[0]["own"]])
        self.assertEqual(["resume", "-C", f"{new}/sub", first[1]["own"], "-s", "read-only"],
                         again[first[1]["own"]]["args"][3:])  # After --no-daemon and what the title is to have.
        self.assertEqual(f"{new}/sub", again[first[1]["own"]]["cwd"])
        self.assertEqual(ids, {name: t["labels"]["dev.id"] for name, t in self.live().items()})
        files = [self.home / f".local/share/dev-cli/conversations/{own}.json" for own in ids.values()]
        self.wait_for(lambda: all((said := json.loads(file.read_text()))["worktree"] == "proj/new" and not said["ended"] for file in files),
                      "what is kept of their conversations to have the new name")
        self.assertNotIn("agents", self.notes("new"))
        panes = self.dev("wt", "ls", "-l")
        self.assertRegex(panes, r"1\.0 +proj-claude-old-1 +idle")
        # And once more, after which an agent you quit does not come back.
        self.dev("wt", "rename", "new", "newer", "--yes")
        self.back([claude, other], "proj/newer")
        self.assertEqual(sorted(one["own"] for one in first), sorted(one["own"] for one in self.starts()[4:]))
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/newer')}:1", "C-d")
        self.back([other], "proj/newer")
        time.sleep(1)
        self.assertEqual((6, [other]), (len(self.starts()), list(self.live())))

    def test_opencode_takes_its_conversation_along_and_antigravity_refuses(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "opencode --agent build", sub="sub")
        [first] = self.starts()
        database = self.home / ".local/share/opencode/opencode.db"

        def rows(change, *given):
            with contextlib.closing(sqlite3.connect(database)) as db, db:
                return db.execute(change, given).fetchall()

        for own, up in (("ses_child", first["own"]), ("ses_grandchild", "ses_child")):  # Its subagents'.
            rows("INSERT INTO session VALUES (?, 'A look', ?, ?, 7)", own, str(self.wt("old") / "sub"), up)
        by_hand = subprocess.Popen([sys.executable, str(self.root / "bin/opencode"), "-s", first["own"]], cwd=self.wt("old"), stdin=subprocess.PIPE,
                                   stdout=subprocess.DEVNULL, env=self.env)
        self.wait_for(lambda: len(self.starts()) == 2, "the one by hand")
        self.assertIn(f"open in another OpenCode, process {by_hand.pid} too", self.dev("wt", "rename", "old", "new", "--yes", ok=False))
        by_hand.kill()
        by_hand.communicate()
        (self.home / "starts.jsonl").write_text(json.dumps(first) + "\n")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assertEqual((["-s", first["own"], "--agent", "build"], f"{self.wt('new')}/sub"), tuple(self.starts()[1][key] for key in ("args", "works")))
        self.assertEqual({(f"{self.wt('new')}/sub",)}, {*rows("SELECT directory FROM session")})
        self.assertEqual([], [*(self.home / ".local/share/dev-cli").glob("opencode-*")])
        (self.home / "noimport").touch()
        pane = self.live()[name]["labels"]["dev.pane"]
        self.dev("wt", "rename", "new", "newest", "--yes")
        screen = lambda: self.sh("tmux", "capture-pane", "-pJ", "-S", "-", "-t", pane).stdout
        self.wait_for(lambda: "no room. Its export is in" in screen(), "it to say so")
        [kept] = (self.home / ".local/share/dev-cli").glob("opencode-*")
        self.assertIn(f"cd {self.wt('newest')}/sub && opencode import {kept}/{first['own']}.json", screen())
        self.assertEqual((2, {}), (len(self.starts()), self.live()))
        (self.home / "noimport").unlink()
        self.dev("wt", "rename", "newest", "new")
        self.start("new", "agy")
        self.assertIn("have its commands run in the old one", self.dev("wt", "rename", "new", "newer", "--yes", ok=False))
        self.assertEqual(3, len(self.starts()))

    def test_a_conversation_opened_elsewhere_as_the_agent_ends_is_not_opened_twice(self):
        self.dev("wt", "open", "old")
        self.start("old", "opencode")
        pane = next(iter(self.live().values()))["labels"]["dev.pane"]
        (self.root / "elsewhere/.dev").mkdir(parents=True)
        os.mkfifo(self.root / "keys")
        self.addCleanup(self.sh, "pkill", "-f", f"{self.root}/bin/opencode", check=False)
        said = self.meeting(f"""import subprocess
def meet(method, given):
    if method == "terminal.kill":
        subprocess.Popen([{str(self.root / "bin/opencode")!r}, "-s", {self.starts()[0]["own"]!r}], start_new_session=True, cwd={str(self.root / "elsewhere")!r},
                         stdin=os.open({str(self.root / "keys")!r}, os.O_RDWR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while len(open({str(self.home / "starts.jsonl")!r}).readlines()) < 2: time.sleep(0.05)""", "old", "new")
        self.assertEqual(0, said.returncode, said.stderr)
        self.wait_for(lambda: "its conversation is open in another OpenCode" in self.sh("tmux", "capture-pane", "-pJ", "-t", pane).stdout, "it to say so")
        self.assertEqual((2, {}), (len(self.starts()), self.live()))

    def test_agents_start_elsewhere_while_opencode_takes_its_conversation_along(self):
        self.dev("wt", "open", "old")
        self.dev("wt", "open", "other")
        name = self.start("old", "opencode")
        pane, slow = self.live()[name]["labels"]["dev.pane"], self.home / "slow"
        with contextlib.closing(sqlite3.connect(self.home / ".local/share/opencode/opencode.db")) as db, db:
            db.execute("INSERT INTO session VALUES ('ses_ofitsagent', 'Agent', ?, ?, 2)", [str(self.wt("old")), self.starts()[0]["own"]])
        slow.touch()
        self.assertIn("OpenCode takes its session along first, which can take half a minute", self.dev("wt", "rename", "old", "new", "--yes"))
        self.wait_for(lambda: "reading 1 of 2 sessions, with those of its agents" in self.sh("tmux", "capture-pane", "-pJ", "-t", pane).stdout, "it to begin")
        self.assertRegex(self.dev("wt", "ls", "-l"), r"\n  1\.0  dev, which starts opencode\n")
        self.start("other", "claude")
        self.assertNotIn(name, self.live())
        slow.unlink()
        self.wait_for(lambda: name in self.live() and len(self.starts()) == 3, "it to come back")
        self.assertEqual(str(self.wt("new")), self.starts()[-1]["works"])

    def test_a_codex_started_with_the_command_dev_printed_is_no_hindrance_to_the_next_rename(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "codex -s read-only")
        [first] = self.starts()
        self.quit(name)
        self.wait_for(lambda: not self.live(), "it to end")
        name = self.start("old", f"codex resume -C {self.wt('old')} {first['own']}")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assertEqual((first["own"], str(self.wt("new"))), tuple(self.starts()[-1][key] for key in ("own", "cwd")))

    def test_an_agent_whose_turn_ended_in_an_error_waits_at_its_prompt(self):
        """As a Codex at its usage limit, of which herdr-core says error."""
        self.dev("wt", "open", "old")
        name = self.start("old", "claude --model opus")
        self.sh("tmux", "send-keys", "-t", self.live()[name]["labels"]["dev.pane"], "limit", "Enter")
        self.wait_for(lambda: self.live()[name]["status"]["state"] == "error", "the error")
        self.assertRegex(self.dev("wt", "ls", "-l"), r"proj-claude-\S+ +idle")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")

    def stopped_taking_along(self, how, slow=False):
        """Rename old, with an OpenCode, to new, and stop the dev in its pane as it takes the session along; (its name, its pane).
        With slow, an opencode export that it left runs on."""
        self.dev("wt", "open", "old")
        name = self.start("old", "opencode --agent build")
        pane, dev = self.live()[name]["labels"]["dev.pane"], agents.returns(self.live()[name])["pid"]
        (self.home / "slow").touch()
        other = self.home / ".local/share/dev-cli/opencode-kept"  # An export that dev told you of before is yours.
        other.mkdir()
        (other / f"{self.starts()[0]['own']}.json").touch()
        self.dev("wt", "rename", "old", "new", "--yes")
        self.wait_for(lambda: "takes its session along" in self.screen(pane), "it to begin")
        how(pane, dev)
        self.wait_for(lambda: self.sh("ps", "-o", "stat=", "-p", str(dev), check=False).returncode, "dev to be gone")
        if not slow:
            (self.home / "slow").unlink()
        self.assertEqual({}, self.live())
        return name, pane

    def screen(self, pane):
        return self.sh("tmux", "capture-pane", "-pJ", "-S", "-", "-t", pane).stdout

    def test_an_opencode_stopped_on_the_way_goes_on_with_the_command_its_pane_has(self):
        _, pane = self.stopped_taking_along(lambda pane, dev: self.sh("tmux", "send-keys", "-t", pane, "C-c"))
        [first] = self.starts()
        self.wait_for(lambda: "you stopped it" in self.screen(pane), "it to say so")
        [line] = re.findall(r"^  cd \S+ && opencode (.*?) *$", self.screen(pane), re.M)
        self.assertIn("to restore: 1 window, 1 agent", self.dev("wt", "ls", "-l"))
        self.start_agent(pane, kind=f"opencode {line}")
        self.assertEqual((first["own"], str(self.wt("new"))), tuple(self.starts()[-1][key] for key in ("own", "works")))
        self.assertNotIn("to restore", self.ls()["proj/new"]["state"])
        self.assertEqual(["opencode-kept"], [one.name for one in (self.home / ".local/share/dev-cli").glob("opencode-*")])

    def test_an_opencode_whose_dev_was_killed_on_the_way_is_offered_by_dev_branch(self):
        name, _ = self.stopped_taking_along(lambda pane, dev: os.kill(dev, signal.SIGKILL))
        [first] = self.starts()
        self.assertIn("dev wt open new has it go on", self.dev("wt", "open", "old", ok=False))
        self.assertFalse(self.wt("old").exists())
        self.assertIn("to restore: 1 window, 1 agent", self.dev("wt", "ls", "-l"))
        self.assertIn("goes on with its conversation", self.dev("wt", "ls", "-l"))
        (self.home / ".profile").write_text(f"export PATH={self.root / 'bin'}:$PATH\n")
        terminal = Terminal(self, sys.executable, str(DEV), "wt", "open", "new")
        self.wait_for(lambda: "[Y/n]" in terminal.text(), "the question")
        self.assertEqual(1, terminal.text().count("goes on with its conversation"))
        terminal.type("\n")
        self.back([name], "proj/new")
        self.assertEqual((first["own"], str(self.wt("new"))), tuple(self.starts()[-1][key] for key in ("own", "works")))
        self.assertNotIn("to restore", self.ls()["proj/new"]["state"])

    def test_any_opencode_started_where_one_was_stopped_on_the_way_takes_its_session_along(self):
        _, pane = self.stopped_taking_along(lambda pane, dev: os.kill(dev, signal.SIGKILL))
        [first] = self.starts()
        self.start_agent(pane, kind="opencode")
        with contextlib.closing(sqlite3.connect(self.home / ".local/share/opencode/opencode.db")) as db:
            self.assertEqual([(str(self.wt("new")),)], db.execute("SELECT directory FROM session WHERE id = ?", [first["own"]]).fetchall())
        self.assertIn("to restore: 1 window, 1 agent", self.dev("wt", "ls", "-l"))

    def test_an_opencode_export_that_a_killed_dev_left_is_waited_for(self):
        name, pane = self.stopped_taking_along(lambda pane, dev: os.kill(dev, signal.SIGKILL), slow=True)
        session = self.starts()[0]["own"]
        self.assertTrue(self.sh("pgrep", "-f", f"opencode export --pure {session}").stdout)

        def where():
            with contextlib.closing(sqlite3.connect(self.home / ".local/share/opencode/opencode.db")) as db:
                return db.execute("SELECT directory FROM session WHERE id = ?", [session]).fetchone()[0]

        # One that does not end is told of, and nothing is done beside it.
        self.start_agent(pane, kind="opencode")
        said = self.screen(pane)
        self.assertRegex(said, r"dev: waiting for an opencode export that a stopped dev left, process \d+")
        self.assertRegex(said, rf"dev: {session} is not taken along: an opencode export that a stopped dev left runs on, process \d+")
        self.assertEqual((2, str(self.wt("old"))), (len(self.starts()), where()))
        # One that does is waited for, as the agent is brought back.
        (self.home / ".profile").write_text(f"export PATH={self.root / 'bin'}:$PATH\n")
        terminal = Terminal(self, sys.executable, str(DEV), "wt", "open", "new")
        self.wait_for(lambda: "[Y/n]" in terminal.text(), "the question")
        self.assertIn("goes on with its conversation", terminal.text())
        terminal.type("\n")
        self.wait_for(lambda: terminal.text().count("dev: waiting for an opencode export") or name in self.live(), "it to wait")
        self.assertNotIn(name, self.live())
        (self.home / "slow").unlink()
        self.wait_for(lambda: name in self.live() and len(self.starts()) == 3, "it to come back")
        self.assertEqual((session, str(self.wt("new"))), (self.starts()[-1]["own"], where()))

    def test_an_agent_that_starts_again_has_not_ended_by_the_time_another_can_start(self):
        self.dev("wt", "open", "old")
        real, slow = self.program, self.home / "slow"
        self.program = self.root / "slowly.py"  # A dev that follows its agent only once slow is gone.
        self.program.write_text(f"""import os, sys, time
sys.path.insert(0, {str(DEV.parent)!r})
from cli import main
from common import conversations
real = conversations.follow
def follow(*given):
    while os.path.exists({str(slow)!r}): time.sleep(0.05)
    return real(*given)
conversations.follow = follow
main.start()
""")
        try:
            name = self.start("old", "claude")
        finally:
            self.program = real
        notes = lambda: [*(self.home / ".local/share/dev-cli/conversations").glob("*.json")]
        self.wait_for(notes, "the note of it")
        [file] = notes()
        self.wait_for(lambda: json.loads(file.read_text())["session"], "its conversation")
        old = self.live()[name]["pid"]
        said = self.meeting(f"""def meet(method, given): pass
ends = rename.finish
def after(*args):
    open({str(slow)!r}, "w")
    ends(*args)
rename.finish = after""", "old", "new")
        self.assertEqual(0, said.returncode, said.stderr)
        self.wait_for(lambda: self.live().get(name, {}).get("pid", old) != old, "it to run again")
        with (self.home / ".local/share/dev-cli/locks/agents").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            entry = json.loads(file.read_text())
        self.assertEqual((None, self.starts()[0]["own"]), (entry["ended"], entry["session"]))
        slow.unlink()

    def test_ctrl_c_right_after_the_yes_says_what_became_of_the_agents(self):
        self.dev("wt", "open", "old")
        names = [self.start("old", "claude"), self.start("old", "codex")]
        said = self.meeting("""import signal
def meet(method, given):
    if method == "terminal.kill" and seen.count(method) == 2:
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(1)""", "old", "new")
        self.assertIn("nothing is renamed: you stopped it", said.stderr)
        self.assertIn("start again in their panes", said.stderr)
        self.back(names, "proj/old")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back(names, "proj/new")

    def test_a_terminal_that_a_killed_tmux_left_raw_takes_the_answer(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "claude")
        terminal = Terminal(self, "/bin/sh", "-c", f"stty -icrnl -isig -icanon -echo -opost; exec {sys.executable} {DEV} wt rename old new")
        self.wait_for(lambda: "[y/N]" in terminal.text(), "the question")
        terminal.type("y\r")
        self.back([name], "proj/new")

    def test_you_are_asked_once_with_what_each_agent_shows(self):
        self.dev("wt", "open", "old")
        (self.wt("old") / ".venv").mkdir()
        (self.wt("old") / ".venv/pyvenv.cfg").touch()
        name = self.start("old", "claude --verbose")
        self.sh("herdr-core", "send", name, "a draft of mine", env=self.hc_env())
        self.back([name], "proj/old")
        run = lambda: self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), f"{sys.executable} {DEV} wt rename new", "Enter")
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", self.pane_of("proj/old")).stdout
        before = self.state()
        run()
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        for says in ("proj-claude-old-1", f"claude --resume {self.starts()[0]['own']} --verbose", "| got: a draft of mine", "/rewind", "keeps the old folder in PATH and VIRTUAL_ENV"):
            self.assertIn(says, screen())
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "n", "Enter")
        self.wait_for(lambda: "nothing is renamed" in screen(), "the answer")
        self.assertEqual(before, self.state())
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "clear", "Enter")
        self.wait_for(lambda: "[y/N]" not in screen(), "a clear screen")
        run()
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "C-c")
        self.wait_for(lambda: "nothing is renamed: you stopped it" in screen(), "it to say so")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "clear", "Enter")
        self.wait_for(lambda: "[y/N]" not in screen(), "a clear screen")
        run()
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), "y", "Enter")
        self.back([name], "proj/new")
        self.assert_named("new")

    def test_an_agent_without_a_conversation_yet_starts_a_new_one(self):
        self.dev("wt", "open", "old")
        (self.wt("old") / ".dev/fresh").touch()
        name = self.start("old", "claude --model opus")
        other = self.start("old", "codex --search")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name, other], "proj/new")
        more = {one["kind"]: one["args"] for one in self.starts()[2:]}
        self.assertEqual((["--model", "opus"], ["--search"]), (more["claude"], more["codex"][3:]))

    def test_a_codex_whose_title_you_set_comes_back_by_the_name_there(self):
        if sys.platform == "darwin":
            self.skipTest("only Linux tells what a Codex has loaded")
        self.dev("wt", "open", "old")
        name = self.start("old", """codex -c 'tui.terminal_title=["thread-name"]'""")
        self.assertNotIn("...", self.live()[name]["title"])
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assertEqual([self.starts()[0]["own"]] * 2, [one["own"] for one in self.starts()])

    def test_a_claude_whose_screen_may_show_another_conversation_is_not_taken_back_to_the_first(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "claude")
        pid, own = self.live()[name]["pid"], self.starts()[0]["own"]
        record = self.home / f".claude/sessions/{pid}.json"
        had = json.loads(record.read_text())
        self.write(".claude/jobs/4de0a4b6/state.json", {"sessionId": "in-the-background"})
        self.write(".claude/projects/-old/in-the-background.jsonl", {"type": "user"})
        record.write_text(json.dumps({**had, "parkedJobId": "4de0a4b6"}))
        said = self.refused("old", "new", "--yes", says="moved to the background with the left arrow")
        self.assertIn("claude --resume in-the-background", said)
        self.assertNotIn(own, said)
        # What a process of this number that was killed left.
        record.write_text(json.dumps({**had, "startedAt": 1}))
        self.assertNotIn(own, self.refused("old", "new", "--yes", says="which conversation it has"))
        if sys.platform == "linux":
            ticks = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]
            record.write_text(json.dumps({**had, "procStart": str(int(ticks) - 1)}))
            self.assertNotIn(own, self.refused("old", "new", "--yes", says="which conversation it has"))
        record.write_text(json.dumps(had))
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assertEqual(own, self.starts()[1]["own"])

    def test_an_agent_that_cannot_come_back_refuses_with_the_way_on(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "claude")
        send = lambda text: self.sh("herdr-core", "send", "--force", name, text, env=self.hc_env())
        state = lambda: agents.agent_word(self.live()[name])
        for text, word, says in (("work", "working", "wait until it has finished"), ("block", "blocked", "it waits for your answer")):
            send(text)
            self.wait_for(lambda: state() == word, word)
            said = self.refused("old", "new", "--yes", says=says)
            self.assertIn(f"claude --resume {self.starts()[0]['own']}", said)
            send("rest")
        self.back([name], "proj/old")
        # On a pane that dev __attach put back.
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/old')}:1", "C-\\")
        self.wait_for(lambda: self.sh("pgrep", "-f", f"{self.root}/bin/herdr-core attach {name}$", check=False).returncode, "the pane to leave it")
        self.refused("old", "new", "--yes", says="not in a pane any more")
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/old')}:").stdout.strip()
        self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {DEV} __attach {name}", "Enter")
        self.wait_for(lambda: not self.sh("pgrep", "-f", f"{self.root}/bin/herdr-core attach {name}$", check=False).returncode, "the attachment")
        self.refused("old", "new", "--yes", says="not in a pane any more")
        self.dev("wt", "close", "-f", "old")
        self.dev("wt", "open", "old")
        unsure = self.start("old", "codex")
        self.sh("herdr-core", "send", unsure, "title Something else", env=self.hc_env())
        self.wait_for(lambda: self.live()[unsure].get("title") == "Something else", "the title")
        self.assertIn(f"-C {self.wt('new')} is to be added", self.refused("old", "new", "--yes", says="which conversation it has"))
        self.dev("wt", "close", "-f", "old")
        for line, says in (("agy", "have its commands run in the old one"), ("grok", "only Claude Code, Codex and OpenCode"), ("claude --new-thing", "was started with --new-thing"),
                           ("claude --add-dir ../old/sub", "an option that names"),
                           (f"claude --append-system-prompt 'look in {self.wt('old')} first'", "an option that names"),
                           (f"claude --add-dir {self.wt('old')}/sub", "an option that names")):
            with self.subTest(line):
                self.dev("wt", "open", "old")
                self.start("old", line)
                self.refused("old", "new", "--yes", says=says)
                self.dev("wt", "close", "-f", "old")
        self.dev("wt", "open", "old")
        other = self.start("old", "claude")
        self.dev("wt", "open", "two")
        self.sh("tmux", "kill-session", "-t", f"={self.full('proj/old')}")
        self.git("worktree", "move", "-f", "-f", str(self.wt("old")), str(self.wt("aside")))
        self.git("branch", "-m", "old", "aside")
        self.refused("two", "old", "--yes", says="run on in proj/old")
        self.assertEqual([other], list(self.live()))
        self.silence_hc()
        said = self.dev("wt", "rename", "two", "three", ok=False)
        self.assertIn("gives no answer", said)
        self.assertTrue(self.wt("two").exists())

    def test_an_agent_from_before_the_main_checkout_moved_refuses_and_runs_on(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "claude")
        pid, moved = self.live()[name]["pid"], self.root / "moved"
        self.main.rename(moved)
        self.main = moved
        self.dev("wt", "ls")  # Which has git find the worktrees again.
        said = self.refused("old", "new", "--yes", says="the main checkout has moved since")
        self.assertIn(f"after dev wt rename, claude --resume {self.starts()[0]['own']} goes on", said)
        self.back([name], "proj/old")
        self.assertEqual((pid, 1), (self.live()[name]["pid"], len(self.starts())))
        self.assertTrue(self.wt("old").exists() and not self.wt("new").exists())
        # One started since comes back.
        self.quit(name)
        self.wait_for(lambda: not self.live(), "it to end")
        name = self.start("old", "claude")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")

    def test_an_agent_comes_back_where_git_names_the_worktree_by_a_relative_path(self):
        self.dev("wt", "open", "old")
        self.relative("old")
        name = self.start("old", "claude")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assert_named("new")
        self.assertEqual([(self.starts()[0]["own"], str(self.wt(at))) for at in ("old", "new")], [(one["own"], one["cwd"]) for one in self.starts()])

    def test_one_stopped_where_git_names_the_worktree_by_a_relative_path_is_finished(self):
        self.dev("wt", "open", "old")
        self.relative("old")
        said = self.meeting("""def meet(method, given): pass
def fails(*given):
    raise Fail("no session today")
rename.rename_session = fails""", "old", "new")
        self.assertEqual(1, said.returncode, said.stdout + said.stderr)
        self.assertIn("not all is renamed: no session today", said.stderr)
        self.assertIn("\n  dev wt rename old new\n", said.stderr)
        self.assertTrue(self.wt("new").exists() and not self.wt("old").exists())
        self.assertIn("dev wt rename old new", self.dev("wt", "rm", "new", ok=False))
        self.dev("wt", "rename", "old", "new")
        self.assert_named("new")

    def test_an_agent_whose_dev_is_the_panes_own_process_comes_back(self):
        self.dev("wt", "open", "old")
        self.sh("tmux", "new-window", "-d", "-t", f"={self.full('proj/old')}:", "-c", str(self.wt("old")),
                f"PATH={shlex.quote(self.env['PATH'])} exec {sys.executable} {DEV} __agent claude")
        self.wait_for(lambda: [t for t in self.live().values() if agents.agent_word(t) == "idle"], "the agent")
        [name] = self.live()
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([name], "proj/new")
        self.assertEqual(2, len(self.starts()))

    def test_ctrl_c_in_a_pane_that_waits_leaves_the_command(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude --verbose 'fix it' --permission-mode plan")
        pane, ended, go = f"={self.full('proj/old')}:1", self.root / "ended", self.root / "go"
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout
        def stop():
            try:
                self.wait_for(lambda: ended.exists() and "waiting for dev wt rename" in screen(), "the pane to wait")
                self.sh("tmux", "send-keys", "-t", pane, "C-c")
                self.wait_for(lambda: f"  claude --resume {self.starts()[0]['own']} --verbose --permission-mode plan" in [line.rstrip() for line in screen().splitlines()], "the command")
                stopped.append(screen())
            finally:
                go.touch()
        stopped, stopping = [], threading.Thread(target=stop)
        stopping.start()
        said = self.meeting(f"""def meet(method, given): pass
ends = rename.finish
def after(*args):
    open({str(ended)!r}, "w")
    while not os.path.exists({str(go)!r}): time.sleep(0.05)
    ends(*args)
rename.finish = after""", "old", "new")
        stopping.join()
        self.assertEqual(0, said.returncode, said.stderr)
        self.assertEqual(1, len(stopped), "the command is in the pane")
        self.assertIn("you stopped it", stopped[0])
        self.assert_named("new")
        self.assertEqual(1, len(self.starts()))

    def test_one_whose_pane_got_ctrl_c_before_nothing_was_renamed_is_not_said_to_come_back_for_certain(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude --verbose")
        self.start("old", "claude")
        pane, shown = f"={self.full('proj/old')}:1", self.shown(min(self.live()))
        said = self.meeting(f"""import subprocess
def screen():
    return subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", {pane!r}], capture_output=True, text=True).stdout
def until(words):
    while words not in screen(): time.sleep(0.05)
def meet(method, given):
    if method == "terminal.kill" and seen.count(method) == 2:
        until("waiting for dev wt rename")
        subprocess.run(["tmux", "send-keys", "-t", {pane!r}, "C-c"])
        until("you stopped it")
        raise agents.HcDown()""", "old", "new")
        self.assertIn("nothing is renamed: herdr-core, which the agents run in, is gone\n", said.stderr)
        self.assertIn(f"Once they have ended, these start again in their panes, with their conversations: {shown}, ", said.stderr)
        self.assertIn("One that does not has the command for it in its pane", said.stderr)
        self.assertEqual(2, len(self.starts()))

    def test_a_pane_says_that_herdr_core_is_gone(self):
        self.dev("wt", "open", "old")
        gone = self.root / "gone"
        program = self.silent_when(f"os.path.exists({str(gone)!r}) and method == 'terminal.list'", "raise agents.HcDown()")
        pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/old')}:", "-c", str(self.wt("old"))).stdout.strip()
        self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {program} __agent claude", "Enter")
        self.wait_for(lambda: any(agents.agent_word(t) == "idle" for t in self.hc_live()), "the agent")
        [name] = self.live()
        self.noted_and_running()
        gone.touch()
        self.quit(name)
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout
        self.wait_for(lambda: "was not started again" in screen(), "what it says")
        self.assertIn("after dev wt rename: herdr-core, which the agents run in, is gone; by hand", screen())

    def test_an_agent_that_turns_to_work_meanwhile_stops_it_and_the_ended_one_comes_back(self):
        self.dev("wt", "open", "old")
        one, two = self.start("old", "claude"), self.start("old", "claude --verbose")
        shown = self.shown(one)
        said = self.meeting(f"""def meet(method, given):
            if method == "terminal.kill":
                real("terminal.send", terminal={two!r}, text="work")
                while next(t for t in agents.hc_agents() if t["name"] == {two!r})["status"]["state"] != "working":
                    time.sleep(0.05)""", "old", "new")
        self.assertEqual(1, said.returncode, said.stdout + said.stderr)
        self.assertIn(f"Once they have ended, these start again in their panes, with their conversations: {shown}", said.stderr)
        self.assertIn("it is at work; wait until it has finished", said.stderr)
        self.wait_for(lambda: len(self.starts()) == 3 and one in self.live(), "the first to come back")
        self.assertEqual((self.starts()[0]["own"], str(self.wt("old"))), (self.starts()[2]["own"], self.starts()[2]["cwd"]))
        self.assert_named("old")
        self.sh("herdr-core", "send", two, "rest", env=self.hc_env())
        self.back([one, two], "proj/old")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([one, two], "proj/new")

    def test_an_agent_that_does_not_start_again_leaves_the_command(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude --verbose")
        own = self.starts()[0]["own"]
        code = KEEPS.replace('sys.exit("No conversation found")', "sys.exit(1)").replace("if back and not os.path.exists(log)", "if back")
        (self.root / "bin/claude").write_text(code)
        self.dev("wt", "rename", "old", "new", "--yes")
        pane = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", f"={self.full('proj/new')}:1").stdout
        self.wait_for(lambda: f"cd {self.wt('new')} && claude --resume {own} --verbose" in pane(), "the command")

    def test_killed_anywhere_the_same_command_finishes_it_with_one_agent_for_each_conversation(self):
        self.dev("wt", "open", "--from", "main", "one")
        names = [self.start("one", "claude"), self.start("one", "codex")]
        owns = {one["own"] for one in self.starts()}
        old, new, done, n, halfway, before = "one", "two", 0, -1, 0, 2
        while not done:
            n += 1
            with self.subTest(kill=n):
                killed = self.sh(sys.executable, "-c", KILLED, str(n), str(DEV), "wt", "rename", old, new, "--yes", cwd=self.main, check=False)
                done = killed.returncode == 0
                if killed.returncode not in (0, 9):
                    done = True  # Else it would go on for ever.
                    self.fail(killed.stdout + killed.stderr)
                stopped = bool(renames.unfinished(self.main))
                halfway += stopped
                self.wait_for(lambda: len(self.live()) == 2 and all((t.get("status") or {}).get("state") == "idle" for t in self.live().values()),
                              "the agents to come back")
                self.wait_for(lambda: "Job" in str(self.live()[names[1]].get("title")), "a title")
                if not done:
                    if stopped:
                        for command in (["rm"], ["close"], ["open"]):
                            for name in (old, new):
                                self.assertIn(f"dev wt rename {old} {new}", self.dev("wt", *command, name, ok=False))
                    self.dev("wt", "rename", old, new, "--yes")
                self.back(names, f"proj/{new}")
                self.assert_named(new)
                self.assertEqual("refs/heads/main", self.git("config", f"branch.{new}.devBase").stdout.strip())
                self.assertFalse(self.branch_exists(old) or self.wt(old).exists() or self.full(f"proj/{old}"))
                last = {one["own"]: one["cwd"] for one in self.starts()}
                self.assertEqual({own: str(self.wt(new)) for own in owns}, last)
                # Once in the folder it had, at most, and once in the new one.
                self.assertLessEqual(len(self.starts()) - before, 4)
                before = len(self.starts())
            old, new = new, old
        self.assertGreater(n, 7, "the kills reached into the rename")
        self.assertGreater(halfway, 3, "and into what the next one has to finish")

    def halfway(self, old, new):
        """A worktree old whose dev wt rename to new was stopped once the folder had moved, before git noted it; its commit."""
        self.dev("wt", "open", "--from", "main", old)
        (self.wt(renames.ident(old)) / "first.txt").write_text(old)
        self.git("commit", "-qam", "ours", where=self.wt(renames.ident(old)))
        file, at, to = renames.notes_of(self.wt(renames.ident(old))), self.wt(renames.ident(old)), self.wt(renames.ident(new))
        commit = self.git("rev-parse", old).stdout.strip()
        renames.write_notes(file, {"doing": {"from": old, "to": new, "old": str(at), "new": str(to), "commit": commit}})
        at.rename(to)
        return commit

    def test_git_stopped_halfway_is_finished_too(self):
        # git removes the one branch, makes the other and then has HEAD and the settings follow.
        for old, new, made in (("old", "new", True), ("one", "two", False), ("feat", "feat/x", False)):
            with self.subTest(old=old, made=made):
                commit = self.halfway(old, new)
                self.git("update-ref", "-d", f"refs/heads/{old}")
                if made:
                    self.git("update-ref", f"refs/heads/{new}", commit)
                self.dev("wt", "rename", old, new)
                self.assert_named(renames.ident(new), new)
                self.assertEqual(commit, self.git("rev-parse", new).stdout.strip())
                self.assertEqual("refs/heads/main", self.git("config", f"branch.{new}.devBase").stdout.strip())

    def test_a_branch_someone_else_made_meanwhile_is_not_taken_for_the_renamed_one(self):
        commit = self.halfway("old", "new")
        for gone in (False, True):
            if gone:
                self.git("update-ref", "-d", "refs/heads/old")
            self.git("branch", "-f", "new", "main")
            self.assertIn("a branch new was made meanwhile", self.dev("wt", "rename", "old", "new", ok=False))
            self.assertEqual("old", self.branch("new"))
        self.git("branch", "-D", "new")
        self.git("branch", "old", commit)
        self.git("switch", "-q", "-c", "third", where=self.wt("new"))
        said = self.dev("wt", "rename", "old", "new", ok=False)
        self.assertIn("has third checked out", said)
        self.sh("sh", "-c", re.search("git -C .*", said)[0])
        # And one of the old name, once git has renamed it.
        self.git("branch", "-m", "old", "new")
        self.git("branch", "old", "main")
        self.assertIn("a branch old was made meanwhile", self.dev("wt", "rename", "old", "new", ok=False))
        self.git("branch", "-D", "old")
        self.dev("wt", "rename", "old", "new")
        self.assert_named("new")
        self.assertEqual(commit, self.git("rev-parse", "new").stdout.strip())

    def test_an_agent_that_ends_late_comes_back_and_one_that_may_not_be_ended_is_let_be(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "claude")
        for n, (meet, says) in enumerate((("raise agents.HcSilent()", "gives no answer"), ("return {}", "has not ended in")), 2):
            with self.subTest(says):
                said = self.meeting(f"""def meet(method, given):
                    rename.ENDS = 0.5
                    if method == "terminal.kill":
                        {meet}""", "old", "new")
                self.assertEqual(1, said.returncode, said.stdout + said.stderr)
                self.assertIn(says, said.stderr)
                self.assertIn(f"Once they have ended, these start again in their panes, with their conversations: {self.shown(name)}", said.stderr)
                self.assertEqual(n - 1, len(self.starts()))
                self.quit(name)
                self.wait_for(lambda: len(self.starts()) == n, "it to come back")
                self.back([name], "proj/old")
        said = self.meeting("""def meet(method, given):
            if method == "terminal.kill":
                raise agents.HcRefused(method, {"message": "no", "data": {"kind": "unavailable"}})""", "old", "new")
        self.assertIn("nothing is renamed: hc terminal.kill: no", said.stderr)
        self.assertNotIn("start again", said.stderr)
        self.assertEqual({}, self.notes("old"))
        # dev wt close ends one that is noted for good.
        self.meeting("""def meet(method, given):
            rename.ENDS = 0.5
            if method == "terminal.kill":
                return {}""", "old", "new")
        self.dev("wt", "close", "-f", "old")
        time.sleep(1)
        self.assertEqual((3, []), (len(self.starts()), self.hc_live()))

    def test_killed_between_the_ends_of_two_agents_each_conversation_goes_on_once(self):
        self.dev("wt", "open", "old")
        names = [self.start("old", "claude"), self.start("old", "claude --verbose")]
        owns = [one["own"] for one in self.starts()]
        count = lambda: [[one["own"] for one in self.starts()].count(own) for own in owns]
        killed = lambda nth: self.assertEqual(9, self.meeting(f"""def meet(method, given):
            if method == "terminal.kill" and seen.count(method) == {nth}:
                os._exit(9)""", "old", "new").returncode)
        # Noted and not yet ended: it is left as it is, also when only its pane leaves it.
        killed(1)
        self.assertEqual([1, 1], count())
        self.sh("tmux", "send-keys", "-t", f"={self.full('proj/old')}:1", "C-\\")
        self.wait_for(lambda: not self.notes("old").get("agents"), "its note to go")
        self.assertEqual(([1, 1], {*names}), (count(), {*self.live()}))
        self.quit(names[0])
        self.sh("tmux", "kill-window", "-t", f"={self.full('proj/old')}:1")
        names[0], owns[0] = self.start("old", "claude"), self.starts()[-1]["own"]
        # The first has ended, the other not.
        killed(2)
        self.wait_for(lambda: sorted(count()) == [1, 2], "the first to come back")
        self.back(names, "proj/old")
        (self.wt("old") / "first.txt").write_text("more")  # What you do in between stays.
        self.git("commit", "-qam", "between", where=self.wt("old"))
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back(names, "proj/new")
        self.assertEqual([2, 3], sorted(count()))
        self.assert_named("new")
        self.assertEqual("more", self.git("show", "new:first.txt").stdout)

    def test_an_agent_left_or_not_known_to_have_ended_has_its_whole_command_in_the_pane(self):
        for leaves, silent, says in ((True, False, "was to end for dev wt rename"), (True, True, "gives no answer"), (False, True, "gives no answer")):
            with self.subTest(leaves=leaves, silent=silent):
                self.dev("wt", "open", "old")
                quiet = self.root / "quiet"
                program = self.silent_when(f"os.path.exists({str(quiet)!r}) and method != 'terminal.get'")
                pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/old')}:", "-c", str(self.wt("old"))).stdout.strip()
                self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {program} __agent codex --search", "Enter")
                self.wait_for(lambda: any("Job" in str(t.get("title")) for t in self.hc_live()), "codex")
                [name] = self.live()
                self.noted_and_running()
                own, before = self.starts()[-1]["own"], len(self.starts())
                quiet.touch() if silent else None
                self.sh("tmux", "send-keys", "-t", pane, "C-\\") if leaves else self.quit(name)
                screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-S", "-", "-t", pane).stdout
                self.wait_for(lambda: says in screen(), "what it says")
                self.assertIn(f"cd {self.wt('old')} && " + f"codex resume -C {self.wt('old')} {own} --search", screen())
                self.assertEqual(before, len(self.starts()))
                quiet.unlink(missing_ok=True)
                self.dev("wt", "close", "-f", "old")

    def test_a_long_prompt_or_option_stops_no_agent_and_the_prompt_is_not_kept(self):
        self.dev("wt", "open", "old")
        (self.root / "long").write_text("prompt " * 15000)
        prompted = self.start("old", f"claude --verbose \"$(cat {self.root / 'long'})\"")
        valued = self.start("old", f"claude --append-system-prompt \"$(cat {self.root / 'long'})\"")
        self.assertEqual(["--verbose"], json.loads(self.live()[prompted]["labels"]["dev.again"])["args"])
        self.dev("wt", "rename", "old", "new", "--yes")
        self.back([prompted, valued], "proj/new")
        self.assertEqual([105000], [len(one["args"][-1]) for one in self.starts()[2:] if "--append-system-prompt" in one["args"]])

    def test_an_agent_started_once_a_rename_was_stopped_comes_back_too(self):
        self.dev("wt", "open", "old")
        self.meeting("def meet(method, given): pass\nrename.rename_branch = lambda *given: os._exit(9)", "old", "new")
        name = self.start_agent(self.pane_of("proj/old"))
        self.dev("wt", "rename", "old", "new")
        self.dev("wt", "rename", "new", "newer", "--yes")
        self.back([name], "proj/newer")
        self.assertEqual(2, len(self.starts()))

    def test_a_name_that_the_agent_itself_has_already_starts_no_second(self):
        self.dev("wt", "open", "old")
        program = self.silent_when('method == "terminal.run"', "real(method, **given); raise agents.HcRefused(method, {'data': {'kind': 'name_taken'}})")
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/old"), f"export PATH={self.root / 'bin'}:$PATH; {program} __agent claude", "Enter")
        self.wait_for(lambda: self.live() and self.starts(), "it")
        time.sleep(1)
        self.assertEqual((1, 1), (len(self.live()), len(self.starts())))

    def test_what_git_began_while_the_question_was_open_stops_it(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude")
        pane = self.pane_of("proj/old")
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout
        self.sh("tmux", "send-keys", "-t", pane, f"{sys.executable} {DEV} wt rename old new", "Enter")
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        self.git("bisect", "start", where=self.wt("old"))
        self.sh("tmux", "send-keys", "-t", pane, "y", "Enter")
        self.wait_for(lambda: "a git bisect is under way" in screen(), "the answer")
        self.assertEqual(1, len(self.starts()))

    def test_whose_the_conversations_are_is_kept_when_the_stores_have_none(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.wait_for(lambda: len(self.starts()) == 2, "the agent")
        self.dev("wt", "close", "-f", "new")
        self.sh("rm", "-r", str(self.home / ".claude"))
        self.dev("wt", "rm", "new")
        self.assertEqual([self.starts()[0]["own"]], renames.read_notes(self.archives("new")[-1] / "sessions/dev-rename")["conversations"])

    def test_a_start_whose_answer_is_late_is_not_repeated(self):
        self.dev("wt", "open", "old")
        late = self.root / "late.py"
        for raises, says, live in (("real(method, **given)", "", 1), ("None", "gives no answer", 0)):
            with self.subTest(live=live):
                late.write_text("#!" + sys.executable + "\n" + MEETS.format(src=str(DEV.parent), meet=f"""def meet(method, given):
                    if method == "terminal.run":
                        open({str(self.root / 'runs')!r}, "a").write("x")
                        {raises}
                        raise agents.HcSilent()"""))
                pane = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/old')}:", "-c", str(self.wt("old"))).stdout.strip()
                (self.root / "runs").write_text("")
                self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {late} __agent claude; echo over", "Enter")
                screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout
                self.wait_for(lambda: len(self.live()) == len(self.starts()) == 1 if live else "\nover" in screen(), "it")
                self.assertIn(says, screen())
                self.assertEqual(not live, "dev __attach dev-claude-" in screen())
                self.assertEqual(("x", live, live), ((self.root / "runs").read_text(), len(self.starts()), len(self.live())), screen())
                self.dev("wt", "close", "-f", "old")
                self.dev("wt", "open", "old")
                (self.home / "starts.jsonl").unlink(missing_ok=True)

    def test_an_agent_started_during_a_rename_comes_back_after_the_next(self):
        self.dev("wt", "open", "old")
        pane = self.pane_of("proj/old")
        go, typed = self.root / "go", self.root / "typed"
        def type_it():
            self.wait_for(go.exists, "the folder to move")
            self.sh("tmux", "send-keys", "-t", pane, f"export PATH={self.root / 'bin'}:$PATH; {sys.executable} {DEV} __agent claude", "Enter")
            self.wait_for(lambda: "waiting for another agent" in self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout, "it to wait")
            typed.touch()
        typing = threading.Thread(target=type_it)
        typing.start()
        said = self.meeting(f"""def meet(method, given): pass
moves = rename.rename_session
def after(*args):
    open({str(go)!r}, "w")
    while not os.path.exists({str(typed)!r}): time.sleep(0.05)
    moves(*args)
rename.rename_session = after""", "old", "new")
        typing.join()
        self.assertEqual(0, said.returncode, said.stderr)
        self.wait_for(lambda: len(self.live()) == 1, "it")
        [name] = self.live()
        self.back([name], "proj/new")
        self.assertEqual(str(self.wt("new")), self.starts()[0]["pwd"])
        self.dev("wt", "rename", "new", "newer", "--yes")
        self.back([name], "proj/newer")
        self.assertEqual((2, 1), (len(self.starts()), len({one["own"] for one in self.starts()})))

    def test_an_agent_in_a_shell_that_a_shell_runs_comes_back_there(self):
        self.dev("wt", "open", "old")
        pane = self.type_in_new_window("proj/old", "bash --norc", cwd=self.wt("old"))
        self.assertTrue(pane)
        name = self.start_agent(f"={self.full('proj/old')}:1", kind="claude")
        self.assertIn("start again", self.dev("wt", "rename", "old", "new", "--yes"))
        self.back([name], "proj/new")
        self.assertEqual(2, len(self.starts()))

    def test_while_the_question_is_open_another_dev_goes_on(self):
        self.dev("wt", "open", "old")
        name = self.start("old", "claude")
        pane = self.pane_of("proj/old")
        screen = lambda: self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout
        self.sh("tmux", "send-keys", "-t", pane, f"{sys.executable} {DEV} wt rename old new", "Enter")
        self.wait_for(lambda: "[y/N]" in screen(), "the question")
        self.assertIn("goes back to what it was started", screen().replace("\n", " "))
        self.assertNotIn("waiting", self.dev("wt", "open", "old"))
        self.dev("wt", "open", "--from", "main", "new")  # Which takes the name.
        self.sh("tmux", "send-keys", "-t", pane, "y", "Enter")
        self.wait_for(lambda: "there is a branch new already" in screen(), "the answer")
        self.assertEqual(([name], 1), ([*self.live()], len(self.starts())))
        self.assert_named("old")

    def test_what_a_stopped_rename_left_is_neither_opened_twice_nor_closed(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude")
        self.meeting("def meet(method, given): pass\nrename.rename_branch = lambda *given: os._exit(9)", "old", "new")
        self.wait_for(lambda: len(self.live()) == 1 and len(self.starts()) == 2, "the agent")
        sessions, finish = self.sessions(), "dev wt rename old new"
        fzf = self.root / "bin/fzf"
        fzf.write_text("#!/bin/sh\ngrep proj/new\n")
        fzf.chmod(0o755)
        overview = lambda label: f"""if True:
            import sys
            sys.path.insert(0, {str(DEV.parent)!r})
            from cli.overview import session_of
            print(session_of({{"repo": "proj", "name": "proj/new", "label": {label!r}, "folder": {str(self.wt("new"))!r}, "main": False, "listed": True}}))"""
        self.assertIn(finish, self.dev(ok=False, tty=True))
        self.assertIn(finish, self.dev("wt", "open", "proj/new", cwd=self.root, ok=False))
        self.assertIn(finish, self.sh(sys.executable, "-c", overview("old"), check=False).stderr)
        self.assertIn(finish, self.sh(sys.executable, "-c", overview("detached 1"), check=False).stderr)
        for name, where in (("old", self.main), ("new", self.main), ("proj/old", self.root)):
            self.assertIn(finish, self.dev("wt", "close", "-f", name, cwd=where, ok=False))
        self.assertEqual((sessions, 1), (self.sessions(), len(self.live())))
        self.dev("wt", "rename", "old", "new")
        self.assert_named("new")
        self.assertEqual(1, len([one for one in self.sessions() if one.endswith(("proj/old", "proj/new"))]))

    def test_one_stopped_before_the_folder_moved_leaves_the_worktree_to_you(self):
        stop = lambda name: self.assertEqual(9, self.meeting("def meet(method, given): pass\nrename.finish = lambda *given: os._exit(9)", name, "new").returncode)
        self.dev("wt", "open", "gone")
        stop("gone")
        self.sh("rm", "-r", str(self.wt("gone")))
        self.dev("wt", "rm", "gone")
        self.dev("wt", "open", "old")
        stop("old")
        self.git("switch", "-q", "-c", "other", where=self.wt("old"))
        self.assertIn("has other checked out", self.dev("wt", "rename", "old", "new", ok=False))
        self.dev("wt", "rename", "other", "new")
        self.assert_named("new")
        self.dev("wt", "rm", "new")

    def test_what_a_stopped_restore_left_is_whose_it_was_until_it_is_taken_over(self):
        self.dev("wt", "open", "old")
        self.start("old", "claude")
        self.dev("wt", "rename", "old", "new", "--yes")
        self.wait_for(lambda: len(self.starts()) == 2, "the agent")
        own = self.starts()[0]["own"]
        self.dev("wt", "close", "-f", "new")
        self.dev("wt", "rm", "new")
        code = f"""if True:
            import os, sys
            sys.path.insert(0, {str(DEV.parent)!r})
            from cli import archive, main
            move = archive.shutil.move
            archive.shutil.move = lambda *given: (move(*given), os._exit(9))
            sys.argv = ["dev", "wt", "open", "new"]
            main.start()"""
        self.dev("wt", "open", "--from", "main", "old")
        stopped = self.sh(sys.executable, "-c", code, cwd=self.main, check=False)
        self.assertEqual(9, stopped.returncode, stopped.stderr)
        self.assertEqual([own], renames.read_notes(self.wt("new") / ".dev/sessions/dev-rename")["conversations"])
        self.dev("wt", "rm", "old")
        self.assertFalse(any((one / "sessions/claude").exists() for one in self.archives("old")))
        self.dev("wt", "open", "new")
        self.assertEqual([own], self.notes("new")["conversations"])
        self.assertFalse((self.wt("new") / ".dev/sessions/dev-rename").exists())

    def test_each_worktrees_archive_has_its_own_conversations(self):
        for order in (("new", "old"), ("old", "new")):
            with self.subTest(order=order):
                (self.home / "starts.jsonl").unlink(missing_ok=True)
                self.dev("wt", "open", "old")
                for kind in ("claude", "codex"):
                    self.start("old", kind)
                self.start("old", "claude", sub=".dev/sub")
                self.dev("wt", "rename", "old", "new", "--yes")
                self.wait_for(lambda: len(self.starts()) == 6, "the agents")
                before = {one["own"] for one in self.starts()}
                self.start("new", "claude --verbose")
                self.start("new", "codex --search")
                mine = {one["own"] for one in self.starts()}
                self.dev("wt", "open", "old")
                self.start("old", "claude --brief")
                self.start("old", "codex --oss")
                theirs = {one["own"] for one in self.starts()} - mine
                self.assertEqual((3, 5, 2), (len(before), len(mine), len(theirs)))
                for name in ("old", "new"):
                    self.dev("wt", "close", "-f", name)
                    self.wait_for(lambda: not [t for t in self.hc_live() if t["labels"]["dev.session"] == f"proj/{name}"], "them to end")
                for name in order:
                    self.dev("wt", "rm", name)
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
                self.dev("wt", "open", "new")
                self.assertEqual(before, {*self.notes("new")["conversations"]})
                self.dev("wt", "open", "old")
                self.dev("wt", "rm", "old")
                self.dev("wt", "rm", "new")
                self.assertEqual(mine, {own for own in mine | theirs if own in (self.archives("new")[-1] / "sessions/index.txt").read_text()})
                self.sh("rm", "-rf", *map(str, (self.home / ".claude", self.home / ".codex", self.home / ".local/share/dev-cli/archive")))


if __name__ == "__main__":
    unittest.main()
