"""The command line: the groups and their help, what a first word that is no group gets, and that what only looks writes nothing."""

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from support import DEV, DevCase, LOCK

COMMANDS = {"wt": ["open", "ls", "close", "rename", "rm"], "repo": ["init", "base", "name"], "agent": ["ls", "start", "tell", "mcp"],
            "web": ["url", "share", "password", "devices"]}
ROOT = Path(__file__).resolve().parent.parent


class CommandTests(DevCase):
    def setUp(self):
        super().setUp()
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"  # That of macOS keeps its bytecode in the home folder, which is no doing of dev's.

    def ran(self, *args, cwd=None):
        """(exit code, standard output, standard error) of dev with args."""
        done = self.sh(sys.executable, str(DEV), *args, cwd=cwd or self.main, check=False, stdin=subprocess.DEVNULL)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout, done.stderr

    def everything(self):
        """{path: what it is} of all in the test's folder, repositories and home included."""
        found = {}
        for folder, folders, files in os.walk(self.root):
            for name in folders + files:
                path = Path(folder, name)
                info = path.lstat()
                found[str(path)] = (info.st_mode, os.readlink(path) if path.is_symlink() else
                                    (info.st_mtime_ns, path.read_bytes()) if path.is_file() else None)
        return found

    def unchanged(self, before, said):
        after = self.everything()
        self.assertEqual([], [path for path in {*before, *after} if before.get(path) != after.get(path)], said)
        self.assertEqual("", self.sh("tmux", "ls", check=False).stdout, said)

    def test_a_first_word_that_is_no_group_does_nothing_and_says_so(self):
        before = self.everything()
        for line, says in {
                **{line: f"dev: there is no command {line.split()[0]}; dev --help lists the commands\n" for line in (
                    "feat/x", "feat/x --from main", "main", "a..b", "__compl x", "help wt", "worktree ls", "open feat/x", "login --off", "self update",
                    *(f"{name}{more}" for names in COMMANDS.values() for name in names for more in ("", " feat/x")))},
                **{line: f"dev: there is no option {line.split()[0]}; dev --help lists what there is\n" for line in ("--from main x", "--frm x", "-- ls")},
                "updat": "Did you mean dev update?", "wtt": "Did you mean dev wt?", "agents ls": "Did you mean dev agent?",
                "-a feat": "takes nothing more", "--version x": "takes nothing more", "wt feat": "open, ls, close, rename, rm",
                "web devices drop x": "invalid choice", "web devices forget": "needs a device", "web share": "dev web url",
                "web share --curl x": "takes no file", "wt open": "required", "wt open a b": "unrecognized"}.items():
            for cwd in (self.main, self.root):
                with self.subTest(line=line, cwd=cwd):
                    code, out, error = self.ran(*line.split(), cwd=cwd)
                    self.assertEqual((2, ""), (code, out))
                    (self.assertEqual if says.startswith("dev: ") else self.assertIn)(says, error)
        self.unchanged(before, "after them all")

    def test_no_option_is_shortened(self):
        self.login("a first password")
        before = self.everything()
        for args in (["web", "password", "--o"], ["web", "share", "--cur"], ["wt", "rm", "x", "--keep"], ["wt", "rename", "a", "b", "--y"]):
            with self.subTest(args=args):
                self.assertEqual(2, self.ran(*args)[0])
        self.unchanged(before, "after them all")
        self.assertEqual(0, self.ran("wt", "ls", "-la")[0])

    def test_a_branch_without_a_name_is_refused_at_once(self):
        before = self.everything()
        for args in (["wt", "open", ""], ["wt", "open", "", "--from", "main"], ["agent", "start", "", "--agent", "codex", "x"]):
            for cwd in (self.main, self.root):
                with self.subTest(args=args, cwd=cwd):
                    code, out, error = self.ran(*args, cwd=cwd)
                    self.assertEqual((1, ""), (code, out))
                    self.assertIn("has no name", error)
        self.unchanged(before, "after them all")

    def test_what_the_agents_listed_are_is_said(self):
        self.assertEqual("dev: no agent runs that dev started in herdr-core; dev wt ls shows any others\n", self.ran("agent", "ls")[1])
        self.assertIn("Antigravity takes no messages", " ".join(self.ran("agent", "ls", "--help")[1].split()))
        self.assertIn("  dev agent start <branch> --agent <kind> <task>\n", self.ran("agent")[1])

    def test_what_a_terminal_would_take_for_more_than_text_is_spelled_out(self):
        self.assertNotIn("\x1b", self.ran("x\x1b[31m")[2])

    def test_help_at_every_level_and_the_queries_write_nothing(self):
        before = self.everything()
        for args in (["--help"], ["-h"], ["update", "--help"], *([group] for group in COMMANDS), *([group, "--help"] for group in COMMANDS),
                     *([group, name, "--help"] for group, names in COMMANDS.items() for name in names),
                     ["repo", "base"], ["repo", "name"], ["agent", "ls"], ["__complete", "wt", "open", ""], ["__complete", "agent", "tell", ""]):
            with self.subTest(args=args):
                code, out, error = self.ran(*args)
                self.assertEqual(0, code, error)
                self.assertTrue(out or args[0] == "__complete")
                self.assertLessEqual(max(map(len, out.splitlines()), default=0), 80)
        self.unchanged(before, "after them all")

    def test_the_help_names_every_command(self):
        whole = self.ran("--help")[1]
        self.assertLessEqual(len(whole.splitlines()), 40)
        self.assertIn("  dev update ", whole)
        for group, names in COMMANDS.items():
            own = self.ran(group)[1]
            self.assertEqual(own, self.ran(group, "--help")[1])
            for name in names:
                self.assertIn(f"  dev {group} {name} ", whole)
                self.assertIn(f"  dev {group} {name} ", own)
                self.assertTrue(self.ran(group, name, "--help")[1].startswith(f"usage: dev {group} {name} "))
        off = " ".join(self.ran("web", "password", "--help")[1].split())
        self.assertIn("anyone who can reach the port then reads and sends files and has a terminal as you", off)
        self.assertIn("forgets the approved devices", off)

    def test_a_branch_named_as_a_command_is_opened(self):
        for name in ("web", "ls", "rename", "wt"):
            with self.subTest(name=name):
                self.dev("wt", "open", name)
                self.assertEqual(name, self.git("branch", "--show-current", where=self.wt(name)).stdout.strip())
                self.assertEqual(LOCK, self.entry(self.wt(name))["locked"])
                self.assertTrue(self.has_session(f"proj/{name}"))

    def test_dev_is_the_picker_and_dev_wt_ls_a_table(self):
        self.dev("wt", "open", "feat")
        self.assertIn("needs a terminal", self.dev(ok=False))
        self.assertIn("needs a terminal", self.dev("-a", ok=False))
        for args in (("wt", "ls"), ("wt", "ls", "-a")):
            self.assertIn("BRANCH", self.dev(*args).splitlines()[0])

    def test_repo_base_prints_and_sets(self):
        self.git("branch", "other")
        recorded = lambda: self.git("config", "--local", "dev.base", check=False).stdout.strip()
        config = (self.main / ".git/config").read_bytes()
        code, out, error = self.ran("repo", "base")
        self.assertEqual((0, "origin/main\n"), (code, out))
        self.assertIn("no base is recorded", error)
        self.assertEqual(config, (self.main / ".git/config").read_bytes())
        self.assertIn("new branches start from other", self.dev("repo", "base", "other"))
        self.assertEqual("refs/heads/other", recorded())
        self.assertEqual((0, "other\n", ""), self.ran("repo", "base"))
        self.assertIn("names no commit", self.dev("repo", "base", "nothing", ok=False))
        self.assertEqual("refs/heads/other", recorded())
        # As dev repo init records it.
        self.dev("repo", "init", "main")
        self.assertEqual("refs/heads/main", recorded())
        # Outside a repository it makes none.
        empty = self.root / "empty"
        empty.mkdir()
        for args in (("repo", "base"), ("repo", "base", "main"), ("repo", "name")):
            self.assertIn("not in a git repository", self.dev(*args, cwd=empty, ok=False))
        self.assertEqual([], list(empty.iterdir()))

    def test_repo_base_without_origins_default_branch_or_an_origin(self):
        self.git("symbolic-ref", "-d", "refs/remotes/origin/HEAD", check=False)
        code, out, error = self.ran("repo", "base")
        self.assertEqual((0, ""), (code, out))
        self.assertIn("the default branch of origin, which is asked for it then, or, while origin has no branches, from main, the main checkout's branch", error)
        self.git("remote", "remove", "origin")
        code, out, error = self.ran("repo", "base")
        self.assertEqual((0, "main\n"), (code, out))
        self.assertIn("the main checkout's branch", error)

    def test_repo_name_says_what_it_would_be_until_it_is_recorded(self):
        code, out, error = self.ran("repo", "name")
        self.assertEqual((0, "proj\n"), (code, out))
        self.assertIn("not recorded yet", error)
        self.assertEqual("", self.git("config", "dev.name", check=False).stdout)
        self.dev("wt", "open", "feat")
        self.assertEqual((0, "proj\n", ""), self.ran("repo", "name"))

    def test_mcp_at_the_root_ends_at_once_with_nothing_on_standard_output(self):
        asked = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}) + "\n"
        for args, code in ((("mcp",), 2), (("agent", "mcp"), 0)):
            done = subprocess.run([sys.executable, str(DEV), *args], input=asked, cwd=self.main, env=self.env, capture_output=True, text=True, timeout=30)
            self.assertEqual(code, done.returncode)
            if code:
                self.assertEqual("", done.stdout)
                self.assertIn("there is no command mcp", done.stderr)
            else:
                self.assertEqual("dev-cli", json.loads(done.stdout)["result"]["serverInfo"]["name"])

    def test_a_password_on_standard_input_says_when_it_was_set(self):
        self.assertIn("password set", self.login("a first password"))
        self.assertNotIn("password set", self.login("a first password"))
        short = subprocess.run([sys.executable, str(DEV), "web", "password"], input="short", cwd=self.main, env=self.env,
                               capture_output=True, text=True)
        self.assertEqual((1, "", "dev: a password has at least 8 characters\n"), (short.returncode, short.stdout, short.stderr))


class SpellingTests(unittest.TestCase):
    def test_no_text_names_a_command_that_is_none(self):
        gone = re.compile(r"(?<![\w/.-])dev (?:ls|rm|rename|close|init|name|tell|start|mcp|share|login|self|--from|<|-- )(?![\w])"
                          r"|(?<![\w/.-])dev (?:feat/|\{)|\[\"dev\", \"(?!wt|repo|agent|web|update|-)")
        files = [ROOT / "README.md", *(ROOT / "docs").glob("*.md"), *(path for path in (ROOT / "src").rglob("*") if path.is_file()
                                                                    and path.suffix in (".py", ".md", ".js", ".html", ".bash", ".css", ""))]
        found = [f"{path.relative_to(ROOT)}:{number}: {line.strip()}" for path in files if "__pycache__" not in path.parts
                 for number, line in enumerate(path.read_text().splitlines(), 1) if gone.search(line)]
        # The mark of each worktree, and where the group is what follows dev.
        allowed = ('LOCK = "use dev rm', "dev {group}", "dev {word}", "dev {near[0]}", "dev {args[0]} {args[1]}")
        self.assertEqual([], [line for line in found if not any(one in line for one in allowed)])


if __name__ == "__main__":
    unittest.main()
