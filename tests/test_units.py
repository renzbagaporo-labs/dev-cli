"""Tests of the units dev starts its agents and servers in, with a stand-in for busctl: no systemd is asked."""

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import DEV, DevCase, but, fresh

sys.path.insert(0, str(DEV.parent))

BUSCTL = """#!/bin/sh
printf '%s\\n' "$*" >> "{0}/asked"
case "$*" in *OOMPolicy*) code={1};; *) code={2};; esac
[ $code = 0 ] || echo "no such thing" >&2
exit $code
"""


class UnitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "bus").touch()

    COMMAND = "sh", "-c", 'echo "$$ $1 $FOO"; exit 7', "x", "a $b 'c'"

    def words(self, first=0, second=0, memory=0, lasts=True):
        """What in_unit makes of COMMAND, the two calls of busctl ending as given."""
        busctl = self.folder / "busctl"
        busctl.write_text(BUSCTL.format(self.folder, first, second))
        busctl.chmod(0o755)
        (self.folder / "asked").write_text("")
        units = fresh("common.units", lasts=lambda: lasts, shutil=but(shutil, which=lambda name: str(busctl)),
                      os=but(os, environ={"XDG_RUNTIME_DIR": str(self.folder)}))
        return units.in_unit("agent-1", [*self.COMMAND], memory, self.folder / "refused")

    def run_words(self, words, moved=True):
        """(process, what it printed) of words; moved: whether /proc says that it is in the unit, by a stand-in for grep."""
        grep = self.folder / "bin/grep"
        grep.parent.mkdir(exist_ok=True)
        grep.write_text(f"#!/bin/sh\nexit {int(not moved)}\n")
        grep.chmod(0o755)
        process = subprocess.Popen(words, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   env={**os.environ, "FOO": "bar", "PATH": f"{grep.parent}:{os.environ['PATH']}"})
        return process, process.communicate(timeout=30)[0]

    def ran(self, moved=True, **given):
        """(what in_unit makes of COMMAND, its process, what busctl was asked), once it ran."""
        words = self.words(**given)
        process, said = self.run_words(words, moved)
        # The same process, with its arguments, environment and exit status, and not a word more.
        self.assertEqual((7, f"{process.pid} a $b 'c' bar\n"), (process.returncode, said))
        self.assertFalse((self.folder / "refused").exists())
        return words, process.pid, (self.folder / "asked").read_text().splitlines()

    def test_a_command_runs_as_it_is_in_a_scope_that_loses_one_process(self):
        _, pid, [asked] = self.ran()
        self.assertIn(f"unix:path={self.folder}/bus", asked)
        self.assertIn("StartTransientUnit ssa(sv)a(sa(sv)) dev-cli-agent-1.scope fail 3 ", asked)
        self.assertIn(f"PIDs au 1 {pid} ", asked)
        self.assertIn("OOMPolicy s continue", asked)
        self.assertNotIn("Memory", asked)

    def test_a_limit_counts_swap_too(self):
        _, _, [asked] = self.ran(memory=8 << 30)
        self.assertIn(" fail 5 ", asked)
        self.assertIn(f"MemoryMax t {8 << 30} MemorySwapMax t 0", asked)

    def test_without_a_limit_it_runs_whatever_systemd_does(self):
        _, _, asked = self.ran(first=1)
        self.assertEqual([True, False], ["OOMPolicy" in line for line in asked])
        self.assertEqual(2, len(self.ran(first=1, second=1)[2]))
        self.ran(moved=False)

    def test_with_a_limit_it_runs_under_it_or_not_at_all(self):
        _, _, asked = self.ran(first=1, memory=1 << 30)
        self.assertEqual([True, False], ["OOMPolicy" in line for line in asked])
        self.assertTrue(all("MemoryMax" in line for line in asked), asked)
        for given, said in (({"first": 1, "second": 1, "moved": False}, "no such thing\nno such thing\n"), ({"moved": False}, "\n")):
            moved = given.pop("moved", True)
            process, printed = self.run_words(self.words(memory=1 << 30, **given), moved)
            self.assertEqual((1, "", said), (process.returncode, printed, (self.folder / "refused").read_text()))
            (self.folder / "refused").unlink()
        # The scope is made without OOMPolicy but not joined: what the first call said is not why.
        process, _ = self.run_words(self.words(first=1, memory=1 << 30), moved=False)
        self.assertEqual((1, "\n"), (process.returncode, (self.folder / "refused").read_text()))
        (self.folder / "refused").unlink()
        # A call can have made the scope although it failed, as when the answer took too long: then there is one already.
        self.ran(first=1, second=1, memory=1 << 30)
        # Without a manager there is no limit, and that is no reason not to run.
        self.assertEqual([], self.ran(lasts=False, memory=1 << 30)[2])

    def test_without_a_manager_that_lasts_nothing_is_asked(self):
        self.assertEqual(([*self.COMMAND], []), self.ran(lasts=False)[::2])
        self.assertIn("enable-linger", fresh("common.units", lasts=lambda: False, shutil=but(shutil, which=lambda name: name),
                                             os=but(os, environ={"XDG_RUNTIME_DIR": str(self.folder)})).without())
        (self.folder / "bus").unlink()
        self.assertEqual(([*self.COMMAND], []), self.ran()[::2])


class CoverageTests(unittest.TestCase):
    def test_ci_runs_every_test_file_once(self):
        tests = Path(__file__).resolve().parent
        patterns = re.findall(r"[^\s,\"]+\.py", re.search(r"^ +tests: \[(.*)\]$", (tests.parent / ".github/workflows/ci.yml").read_text(), re.M)[1])
        for file in tests.glob("test_*.py"):
            self.assertEqual(1, sum(fnmatch.fnmatchcase(file.name, pattern) for pattern in patterns), file.name)


class LimitTests(DevCase):
    def test_no_test_asks_the_user_manager_of_who_runs_them(self):
        code = "from common import units; units.lasts = lambda: True; print(units.in_unit('x', ['a']))"
        self.assertEqual("['a']\n", self.sh(sys.executable, "-c", code, env={"PYTHONPATH": str(DEV.parent)}).stdout)
        self.assertEqual(["a"], fresh("common.units", lasts=lambda: True).in_unit("x", ["a"]))

    def test_an_agent_with_a_limit_starts_where_no_user_manager_answers(self):
        self.agent_setup()
        self.dev("wt", "open", "feat")
        self.git("config", "dev.agentMemory", "1g")
        self.assertEqual("dev-claude-1", self.start_agent(self.pane_of("proj/feat")))
        self.sh("tmux", "send-keys", "-t", self.pane_of("proj/feat"), "C-d")
        said = "claude runs without the limit of git config dev.agentMemory: no user manager of systemd answers here"
        self.wait_for(lambda: said in " ".join(self.sh("tmux", "capture-pane", "-p", "-J", "-S", "-", "-t", self.pane_of("proj/feat")).stdout.split()), "it to be said")

    @unittest.skipUnless(os.path.exists("/proc/self/cgroup"), "needs /proc, as systemd does")
    def test_an_agent_that_cannot_be_limited_does_not_start_and_dev_says_why(self):
        # A user manager that takes nothing: a stand-in for busctl, a bus, and a user who lets the manager run on.
        (self.root / "seen").mkdir()
        (self.root / "seen/sitecustomize.py").write_text(
            "import os\nreal = os.path.exists\n"
            "os.path.exists = lambda path: str(path).startswith('/var/lib/systemd/linger/') or real(path)\n")
        (self.root / "run").mkdir()
        (self.root / "run/bus").touch()
        self.env.update(PYTHONPATH=str(self.root / "seen"), XDG_RUNTIME_DIR=str(self.root / "run"))
        self.agent_setup()
        busctl = self.root / "bin/busctl"
        busctl.write_text(BUSCTL.format(self.root, 1, 1))
        busctl.chmod(0o755)
        self.dev("wt", "open", "feat")
        self.git("config", "dev.agentMemory", "1g")
        pane = self.pane_of("proj/feat")
        self.sh("tmux", "send-keys", "-t", pane, f"PATH={self.root / 'bin'}:$PATH {sys.executable} {DEV} __agent claude; echo ended $?", "Enter")
        shown = lambda: " ".join(self.sh("tmux", "capture-pane", "-p", "-J", "-t", pane).stdout.split())
        self.wait_for(lambda: "ended 1" in shown(), "the refusal")
        self.assertIn("claude was not started, as systemd did not put it under the limit that git config dev.agentMemory sets: "
                      "no such thing ended 1", shown())
        self.assertEqual([], self.hc_live())
        self.git("config", "--unset", "dev.agentMemory")
        self.assertEqual("dev-claude-2", self.start_agent(pane))

    def test_the_limit_is_one_setting_that_must_be_an_amount(self):
        code = "from common.agents import memory_limit; print(memory_limit())"
        limit = lambda: self.sh(sys.executable, "-c", code, cwd=self.main, env={"PYTHONPATH": str(DEV.parent)}, check=False)
        self.assertEqual("0\n", limit().stdout)
        for said, meant in (("8g", 8 << 30), ("0", 0), ("8", None), ("-1", None), ("much", None)):
            self.git("config", "dev.agentMemory", said)
            result = limit()
            self.assertEqual("" if meant is None else f"{meant}\n", result.stdout, said)
            self.assertEqual(meant is None, "dev.agentMemory is no amount of memory" in result.stderr, said)


if __name__ == "__main__":
    unittest.main()
