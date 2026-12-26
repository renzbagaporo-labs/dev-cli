"""Tests of the units dev starts its agents and servers in, with a stand-in for busctl: no systemd is asked."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import DEV, DevCase

sys.path.insert(0, str(DEV.parent))

from common import units  # noqa: E402

BUSCTL = """#!/bin/sh
printf '%s\\n' "$*" >> "{0}/asked"
case "$*" in *OOMPolicy*) exit {1};; esac
exit {2}
"""


class UnitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "bus").touch()

    def ran(self, first=0, second=0, memory=0, lasts=True, command=("sh", "-c", 'echo "$$ $1 $FOO"; exit 7', "x", "a $b 'c'")):
        """(what in_unit makes of command, what that printed, what busctl was asked), its two calls ending as given."""
        busctl = self.folder / "busctl"
        busctl.write_text(BUSCTL.format(self.folder, first, second))
        busctl.chmod(0o755)
        (self.folder / "asked").write_text("")
        with mock.patch.object(units, "lasts", return_value=lasts), mock.patch.object(units.shutil, "which", return_value=str(busctl)), \
                mock.patch.object(units, "os", mock.Mock(wraps=os, environ={"XDG_RUNTIME_DIR": str(self.folder)})):
            words = units.in_unit("agent-1", [*command], memory)
        process = subprocess.Popen(words, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "FOO": "bar"})
        said = process.communicate(timeout=30)[0]
        # The same process, with its arguments, environment and exit status, and not a word more.
        self.assertEqual((7, f"{process.pid} a $b 'c' bar\n"), (process.returncode, said))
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

    def test_it_runs_without_what_systemd_does_not_take(self):
        _, _, asked = self.ran(first=1, memory=1 << 30)
        self.assertEqual([True, False], ["OOMPolicy" in line for line in asked])
        self.assertTrue(all("MemoryMax" in line for line in asked), asked)
        self.assertEqual(2, len(self.ran(first=1, second=1)[2]))

    def test_without_a_manager_that_lasts_nothing_is_asked(self):
        command = ("sh", "-c", 'echo "$$ $1 $FOO"; exit 7', "x", "a $b 'c'")
        self.assertEqual(([*command], []), self.ran(lasts=False)[::2])
        (self.folder / "bus").unlink()
        self.assertEqual(([*command], []), self.ran()[::2])


class LimitTests(DevCase):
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
