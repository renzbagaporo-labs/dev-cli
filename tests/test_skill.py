"""The dev-share skill's own commands, src/install/dev-share.SKILL.md, run as an agent would run them.

dev is a link on PATH to src/dev, in an isolated home with a throwaway
repository. No tmux server and no share server are started.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class SkillTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="dev-skill-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / "home"
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        (self.bin / "dev").symlink_to(SRC / "dev")
        # tmux on PATH points at a socket in the root: none is started, and none of the developer's is reached.
        tmux = self.root / "stubs/tmux"
        tmux.parent.mkdir()
        tmux.write_text(f'#!/bin/sh\nexec "{shutil.which("tmux") or "false"}" -S "{self.root}/tmux.sock" "$@"\n')
        tmux.chmod(0o755)
        self.env = {
            "HOME": str(self.home), "PATH": f"{tmux.parent}:{self.bin}:{os.environ['PATH']}",
            "XDG_RUNTIME_DIR": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CEILING_DIRECTORIES": str(self.root), "SSH_CONNECTION": "192.0.2.10 41000 198.51.100.23 22",
        }
        self.repo = self.home / "proj"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, env=self.env)

    def configure(self, url, port):
        config = self.home / ".config/dev-cli/share.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"url": url, "port": port}))
        (config.parent / "password").write_text("off\n")  # As after dev web password --off.

    def bash(self, script, cwd=None):
        result = subprocess.run(["bash", "-c", script], cwd=cwd or self.repo, env=self.env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    def test_the_skills_commands_share_a_file_and_find_it_in_the_log(self):
        self.configure("", 18765)
        self.assertEqual("http://198.51.100.23:18765/proj/\n", self.bash("dev web url"))
        skill = (SRC / "install/dev-share.SKILL.md").read_text(encoding="utf-8")
        tail, share = re.findall(r"```bash\n(.*?)\n```", skill, re.DOTALL)
        # Showing something: dev web share <file> -m <note>, the link printed.
        (self.repo / "plot.png").write_bytes(b"png")
        link = self.bash(share.replace("<file>", "plot.png").replace("<what it is, in a line>", "the plot"))
        self.assertRegex(link, r"^http://198\.51\.100\.23:18765/proj/#\d{8}-\d{6}-plot\.png\n$")
        # They sent something: the tail of the log, from a subfolder too.
        (self.repo / "sub").mkdir()
        [entry] = [json.loads(line) for line in self.bash(tail, cwd=self.repo / "sub").splitlines()]
        self.assertEqual("the plot", entry["note"])
        self.assertTrue((self.repo / ".dev/share" / entry["file"]).is_file())

    def test_a_share_url_replaces_the_address_in_links(self):
        self.configure("https://share.example.test/", 8765)
        self.assertEqual("https://share.example.test/proj/\n", self.bash("dev web url"))


if __name__ == "__main__":
    unittest.main()
