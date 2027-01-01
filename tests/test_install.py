"""dev-install and dev update, src/dev-install, against releases built here by scripts/build_release.py.

A server on the loopback serves the releases from a folder, at the addresses
GitHub has them at, and the herdr-core they name.
"""

import contextlib
import hashlib
import http.server
import io
import json
import os
import platform
import runpy
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

from support import DEV, DevCase, real_server

REPO = Path(__file__).resolve().parent.parent
INSTALL = REPO / "src/dev-install"
SYSTEM = "macos" if sys.platform == "darwin" else sys.platform
ARCH = {"arm64": "aarch64"}.get(platform.machine(), platform.machine())
TARGET = f"{SYSTEM}-{ARCH}"

# Runs a script and kills it, as kill -9 would, before the nth file it writes, renames, links or removes, or
# program it runs. What happens inside a folder not yet, or no longer, a release counts as one with the folder.
KILLED = r"""
import os, runpy, sys
left = int(sys.argv[1])
sys.argv = sys.argv[2:]
CHANGES = {"os.rename", "os.remove", "os.symlink", "shutil.rmtree"}
def count(event, args):
    global left
    if not (event in CHANGES or event == "open" and isinstance(args[1], str) and set(args[1]) & set("wxa")):
        if event != "subprocess.Popen":
            return
    elif event == "os.remove" and args[1] != -1 or all("/.new-" in str(a) for a in args[:2 if event == "os.rename" else 1]):
        return
    left -= 1
    if left < 0:
        os._exit(9)
sys.addaudithook(count)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class InstallCase(DevCase):
    def setUp(self):
        super().setUp()
        self.bin = self.home / ".local/bin"
        self.link = self.bin / "dev"
        self.data = self.home / ".local/share/dev-cli"
        self.releases = self.data / "releases"
        self.pin = self.home / ".config/dev-cli/pin.json"
        self.github = self.root / "github"
        (self.github / "releases").mkdir(parents=True)
        self.herdr = self.packed({"herdr-core": b"#!/bin/sh\nread line\n"})
        self.downloads = 0
        test = self

        class Host(http.server.BaseHTTPRequestHandler):
            """herdr-core's site, and under /releases dev's on GitHub, from root/github: releases/<tag>/ with the files of
            each, latest, the calls made, and what is wrong with it: error, a status, or hold, while which a file waits."""
            def do_GET(self):
                if not self.path.startswith("/releases"):
                    test.downloads += 1
                    return self.say(200, test.herdr)
                with open(test.github / "calls", "a") as calls:
                    print(self.path, file=calls)
                if (test.github / "error").exists():
                    return self.say(int((test.github / "error").read_text()))
                last, path = test.github / "latest", self.path.split("/")[2:]
                if path == ["latest"]:
                    return self.say(302, to=f"/releases/tag/{last.read_text()}" if last.exists() else "/releases")
                if path[:1] != ["download"]:
                    return self.say(200, b"a page")
                while (test.github / "hold").exists():
                    time.sleep(0.05)
                file = test.github / "releases" / path[1] / path[2]
                self.say(200, file.read_bytes()) if file.is_file() else self.say(404)

            def say(self, status, data=b"", to=""):
                self.send_response(status)
                if to:
                    self.send_header("Location", to)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        host = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Host)
        threading.Thread(target=host.serve_forever, daemon=True).start()
        self.addCleanup(host.server_close)
        self.addCleanup(host.shutdown)
        self.host = f"http://127.0.0.1:{host.server_port}"
        self.env["DEV_RELEASES_URL"] = f"{self.host}/releases"

    def put(self, path, text, mode=0o755):
        (self.root / path).write_text(text)
        (self.root / path).chmod(mode)

    @staticmethod
    def packed(files, kind=tarfile.REGTYPE):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            for name, data in files.items():
                entry = tarfile.TarInfo(name)
                entry.size, entry.mode, entry.type = len(data), 0o755, kind
                tar.addfile(entry, io.BytesIO(data))
        return out.getvalue()

    def release(self, tag, edit=None, herdr=None, latest=True):
        """Build and publish a release of this checkout whose page, and dev's title for it at /, name tag; edit(folder) changes
        its files first, and herdr its herdr-core.json's checksums."""
        source = self.root / f"source-{tag}"
        for part in ("src", "scripts"):
            shutil.copytree(REPO / part, source / part)
        herdr = {TARGET: hashlib.sha256(self.herdr).hexdigest()} if herdr is None else herdr
        shutil.copy(REPO / "LICENSE", source)
        (source / "herdr-core.json").write_text(json.dumps({"version": "1", "releases": self.host, "sha256": herdr}))
        for file, old, new in (("web/server.py", 'send_page(200, "dev-cli"', f'send_page(200, "dev {tag}"'),
                               ("web/index.html", "</head>", f"<!-- {tag} --></head>")):
            text = (source / "src" / file).read_text()
            self.assertEqual(1, text.count(old), file)
            (source / "src" / file).write_text(text.replace(old, new))
        if edit:
            edit(source / "src")
        self.sh(sys.executable, str(source / "scripts/build_release.py"), tag, str(self.github / "releases" / tag))
        if latest:
            (self.github / "latest").write_text(tag)

    def install(self, *args, ok=True, env=None):
        result = self.sh(sys.executable, str(INSTALL), *args, check=False, env=env)
        self.assertEqual(0 if ok else 1, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout + result.stderr

    def update(self, ok=True):
        """dev update, by the installed dev."""
        result = self.sh(str(self.link), "update", check=False)
        self.assertEqual(0 if ok else 1, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout + result.stderr

    def version(self):
        return self.sh(str(self.link), "--version").stdout.strip()

    def kept(self):
        """What releases/ holds, hidden leftovers too."""
        return sorted(path.name for path in self.releases.iterdir())

    def assert_installed(self, tag, plain=()):
        """The release tag is installed whole, with nothing left over but the names in plain in ~/.local/bin."""
        self.assertEqual(str(self.releases / tag / "dev"), os.readlink(self.link))
        self.assertEqual(tag, self.version())
        self.assertEqual(sorted(["dev", *plain]), sorted(path.name for path in self.bin.iterdir()))
        self.assertTrue(os.access(self.releases / tag / "herdr-core", os.X_OK))
        self.assertEqual([], [name for name in self.kept() if name.startswith(".")])
        for name, path in {
            "install/completion.bash": self.home / ".local/share/bash-completion/completions/dev",
            "install/dev-shell.bash": self.data / "dev-shell.bash",
            "install/dev-share.SKILL.md": self.home / ".agents/skills/dev-share/SKILL.md",
            "install/dev-share.SKILL.md ": self.home / ".claude/commands/dev-share.md",
        }.items():
            self.assertFalse(path.is_symlink(), path)
            self.assertEqual((self.releases / tag / name.strip()).read_bytes(), path.read_bytes(), path)
            self.assertEqual([], list(path.parent.glob(".*.new")))

class InstallTests(InstallCase):
    def test_a_fresh_install_says_only_what_is_still_to_do(self):
        self.release("v1")
        (self.home / ".bashrc").write_text(". ~/.local/share/dev-cli/dev-shell.bash\n")
        path = f"{self.home / '.local/bin'}:{self.env['PATH']}"
        self.assertEqual("dev: downloading v1\ndev: installed v1\n", self.install(env={"PATH": path}))
        (self.home / ".local/bin/dev").unlink()
        shutil.rmtree(self.releases)
        self.assertIn(str(self.home / ".local/bin"), self.install())

    def test_a_fresh_install_writes_only_its_own_files_and_a_rerun_nothing(self):
        self.release("v1")
        (self.home / ".bashrc").write_text("mine\n")
        before = {path for path in self.home.rglob("*") if not path.is_dir()}
        out = self.install()
        self.assertIn("dev: installed v1\n", out)
        self.assertIn(str(self.data / "dev-shell.bash"), out)
        self.assert_installed("v1")
        self.assertFalse(self.pin.exists())
        made = {path for path in self.home.rglob("*") if not path.is_dir() and path.suffix != ".pyc"} - before
        self.assertEqual({
            ".local/bin/dev", ".local/share/dev-cli/dev-shell.bash", ".local/share/dev-cli/locks/install",
            ".local/share/bash-completion/completions/dev", ".agents/skills/dev-share/SKILL.md",
            ".claude/commands/dev-share.md", *(f".local/share/dev-cli/releases/v1/{name}" for name in (
                *self.sources(), "herdr-core", "herdr-core.json", "LICENSE", "version", ".files.json"))},
            {str(path.relative_to(self.home)) for path in made})
        self.assertEqual("mine\n", (self.home / ".bashrc").read_text())
        # Again, with a newer release out: nothing changes, and GitHub is not asked.
        self.release("v2")
        calls = (self.github / "calls").read_text()
        times = {path: path.lstat().st_mtime_ns for path in made}
        self.assertEqual("dev: v1 is installed\n", self.install())
        self.assertEqual(times, {path: path.lstat().st_mtime_ns for path in made})
        self.assertEqual(calls, (self.github / "calls").read_text())
        # A copy that was changed or is a link is written again; what the link named stays.
        skill, shell = self.home / ".claude/commands/dev-share.md", self.data / "dev-shell.bash"
        shell.write_text("changed")
        skill.unlink()
        skill.symlink_to(self.home / ".bashrc")
        self.install()
        self.assert_installed("v1")
        self.assertEqual("mine\n", (self.home / ".bashrc").read_text())

    def test_the_installer_runs_from_its_text_alone(self):
        self.release("v1")
        (self.root / "json.py").write_text("raise SystemExit('a file of the folder was run')")
        with (self.github / "releases/v1/dev-install").open() as script:
            self.sh(sys.executable, "-I", "-", "--tag", "v1", stdin=script)
        self.assert_installed("v1")

    def test_update_goes_to_the_latest_release_and_says_so(self):
        self.release("v1")
        self.install()
        self.assertIn("dev: v1 is installed, the latest release\n", self.update())
        self.release("v2", lambda src: (src / "install/dev-shell.bash").write_text("# v2's\n"))
        self.assertIn("dev: updated from v1 to v2\n", self.update())
        self.assert_installed("v2")
        self.assertEqual(["v1", "v2"], self.kept())
        self.assertEqual("# v2's\n", (self.data / "dev-shell.bash").read_text())

    def test_a_pin_holds_until_an_install_without_a_tag(self):
        for tag in ("v1", "v2"):
            self.release(tag)
        self.assertIn("dev: installed v1\n", self.install("--tag", "v1"))
        self.assert_installed("v1")
        self.assertEqual({"tag": "v1"}, json.loads(self.pin.read_text()))
        out = self.update(ok=False)
        self.assertIn("dev: pinned to v1", out)
        self.assertIn(str(self.pin), out)
        self.assert_installed("v1")
        # Without a tag: no pin, the same release; then dev update goes on.
        self.assertEqual("dev: v1 is installed\n", self.install())
        self.assertFalse(self.pin.exists())
        self.assert_installed("v1")
        self.update()
        self.assert_installed("v2")
        # Back to an older one, which is there already; a tag with no release changes neither dev nor pin.
        downloads = self.downloads
        self.assertIn("dev: updated from v2 to v1\n", self.install("--tag", "v1"))
        self.assertEqual(downloads, self.downloads)
        self.assertIn("no release v9", self.install("--tag", "v9", ok=False))
        self.assertIn("is no tag", self.install("--tag", "../v1", ok=False))
        self.assert_installed("v1")
        self.assertEqual({"tag": "v1"}, json.loads(self.pin.read_text()))
        # A pin that names nothing stops an update, and an install without a tag clears it.
        self.pin.write_text("[]")
        self.assertIn("names no tag", self.update(ok=False))
        self.install()
        self.assertFalse(self.pin.exists())

    def test_what_cannot_be_downloaded_is_said_apart(self):
        self.assertIn("has no release", self.install(ok=False))
        self.release("v1")
        for error, words in {"404": "/releases is not there", "503": "/releases/latest: HTTP Error 503"}.items():
            (self.github / "error").write_text(error)
            self.assertIn(words, self.install(ok=False))
        (self.github / "error").unlink()
        self.assertIn("cannot download", self.install(ok=False, env={"DEV_RELEASES_URL": "http://127.0.0.1:1/releases"}))
        self.assertIn("cannot download", self.install(ok=False, env={"DEV_RELEASES_URL": "nowhere"}))
        (self.github / "releases/v1/SHA256SUMS").unlink()
        self.assertIn("release v1 has no SHA256SUMS", self.install(ok=False))
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual([], self.kept())

    def test_a_release_that_does_not_check_out_is_not_installed(self):
        self.release("v1")
        self.install()

        def resum(tag, data):
            """Put data as the archive of tag, with a checksum that fits it."""
            (self.github / "releases" / tag / "dev-cli.tar.gz").write_bytes(data)
            (self.github / "releases" / tag / "SHA256SUMS").write_text(f"{hashlib.sha256(data).hexdigest()}  dev-cli.tar.gz\n")

        def flipped(tag):
            archive = self.github / "releases" / tag / "dev-cli.tar.gz"
            archive.write_bytes(archive.read_bytes()[:-1] + b"x")

        self.release("v2")
        good = (self.github / "releases/v2/dev-cli.tar.gz").read_bytes()
        def altered(name, data):
            """The archive of v2 with data as its file name."""
            with tarfile.open(fileobj=io.BytesIO(good)) as tar:
                files = {entry.name: tar.extractfile(entry).read() for entry in tar}
            resum("v2", self.packed({k: v for k, v in {**files, name: data}.items() if v is not None}))

        def unverified():
            resum("v2", self.packed({"../evil": b"x"}))
            flipped("v2")

        cases = {
            "dev-cli.tar.gz does not match its checksum": lambda: flipped("v2"),
            "dev-cli.tar.gz does not match its checksum, so nothing": unverified,  # Not even looked into.
            "herdr-core.json does not give": lambda: altered("herdr-core.json", b'{"builds": {}}'),
            "v2's herdr-core.json does not give": lambda: altered("herdr-core.json", b"[]"),
            "herdr-core.json is not UTF-8": lambda: altered("herdr-core.json", b"\xff"),
            "version is not UTF-8": lambda: altered("version", b"\xff"),
            "has no dev-install": lambda: altered("dev-install", None),
            "SHA256SUMS is not UTF-8": lambda: (self.github / "releases/v2/SHA256SUMS").write_bytes(b"\xff\xff\n"),
            "'../../../evil', which is no plain file": lambda: resum("v2", self.packed({"../../../evil": b"x"})),
            "'/evil', which is no plain file": lambda: resum("v2", self.packed({"/evil": b"x"})),
            "'link', which is no plain file": lambda: resum("v2", self.packed({"link": b""}, tarfile.SYMTYPE)),
            "cannot unpack": lambda: resum("v2", good[:len(good) // 2]),
            "says it is v1": lambda: resum("v2", (self.github / "releases/v1/dev-cli.tar.gz").read_bytes()),
        }
        for words, spoil in cases.items():
            with self.subTest(words):
                spoil()
                self.assertIn(words, self.update(ok=False))
                self.assert_installed("v1")
                self.assertEqual(["v1"], self.kept())
        self.assertEqual([], list(self.root.rglob("evil")))
        # herdr-core's own checksum; then the release as it was made.
        resum("v2", good)
        herdr, self.herdr = self.herdr, b"no archive"
        self.assertIn("herdr-core.tar.gz does not match its checksum", self.update(ok=False))
        self.assert_installed("v1")
        self.herdr = herdr
        self.update()
        self.assert_installed("v2")

    def test_a_platform_herdr_core_is_not_built_for_gets_dev_without_it(self):
        self.release("v1", herdr={"macos-none": "0" * 64})
        self.assertIn(f"herdr-core has no build for {TARGET}", self.install())
        self.assertEqual("v1", self.version())
        self.assertFalse((self.releases / "v1/herdr-core").exists())
        self.assertEqual(0, self.downloads)

    def test_a_dev_that_is_someone_elses_is_left(self):
        self.release("v1")
        self.bin.mkdir(parents=True)
        self.link.write_text("#!/bin/sh\necho mine\n")
        (self.bin / "herdr-core").write_text("mine too")
        (self.bin / "dev-share.html").write_text("mine three")
        self.assertIn("this did not install it", self.install(ok=False))
        self.assertEqual("#!/bin/sh\necho mine\n", self.link.read_text())
        self.link.unlink()
        self.link.symlink_to(REPO / "src/dev")
        self.assertIn(f"links to {REPO / 'src/dev'}", self.install(ok=False))
        self.assertEqual(str(REPO / "src/dev"), os.readlink(self.link))
        self.assertFalse((self.github / "calls").exists())
        # So is a link into another data folder, with the folder in use and what may be behind it named.
        self.link.unlink()
        self.install()
        out = self.install(ok=False, env={"XDG_DATA_HOME": str(self.root / "xdg")})
        self.assertIn(f"outside {self.root / 'xdg/dev-cli'}, the data folder in use", out)
        self.assertIn("another XDG_DATA_HOME", out)
        self.assert_installed("v1", plain=["herdr-core", "dev-share.html"])
        # With no dev there, what is beside it is no business of the installer's.
        self.link.unlink()
        self.install()
        self.assert_installed("v1", plain=["herdr-core", "dev-share.html"])
        self.install()
        self.release("v2")
        self.update()
        self.assertEqual("mine too", (self.bin / "herdr-core").read_text())
        self.assertEqual("mine three", (self.bin / "dev-share.html").read_text())

    def test_each_release_writes_its_own_copies(self):
        """Whichever release's dev-install does the installing, forward and back."""
        def own(tag):
            def edit(src):
                text, at = (src / "dev-install").read_text(), "COPIES = [\n"
                self.assertEqual(1, text.count(at))
                (src / "dev-install").write_text(text.replace(at, f'{at}    ("dev-{tag}.bash", DATA / "dev-{tag}.bash"),\n'))
                (src / f"dev-{tag}.bash").write_text(tag)
            return edit

        for tag in ("v1", "v2"):
            self.release(tag, own(tag), latest=tag == "v1")
        self.install()
        self.assertEqual("v1", (self.data / "dev-v1.bash").read_text())
        (self.github / "latest").write_text("v2")
        self.update()
        self.assertEqual("v2", (self.data / "dev-v2.bash").read_text())
        (self.data / "dev-v1.bash").unlink()
        self.sh(sys.executable, str(self.releases / "v2/dev-install"), "--tag", "v1")
        self.assertEqual("v1", (self.data / "dev-v1.bash").read_text())

    def test_a_copy_that_cannot_be_written_stops_nothing_else(self):
        self.release("v1")
        blocked = self.home / ".local/share/bash-completion/completions"
        blocked.parent.mkdir(parents=True)
        blocked.write_text("a file")
        out = self.install("--tag", "v1", ok=False)
        self.assertIn(f"cannot write {blocked / 'dev'}: ", out)
        self.assertIn("v1 is installed, but not every file", out)
        self.assertEqual({"tag": "v1"}, json.loads(self.pin.read_text()))
        self.assertEqual(["dev"], [path.name for path in self.bin.iterdir()])
        self.assertTrue((self.home / ".claude/commands/dev-share.md").is_file())
        for tag in ("v2", "v3"):
            self.release(tag)
            self.install("--tag", tag, ok=False)
        self.assertEqual(["v2", "v3"], self.kept())
        blocked.unlink()
        self.install()
        self.assert_installed("v3")

    def killed_everywhere(self, tag, *args):
        """Kill dev-install args before each change it makes in turn, from the home as it is now. Each time
        the dev there was, if any, still runs, whole, and running it again installs tag."""
        saved = self.root / "saved"
        shutil.copytree(self.home, saved, symlinks=True)
        had = os.path.lexists(self.link)
        for n in range(200):
            shutil.rmtree(self.home)
            shutil.copytree(saved, self.home, symlinks=True)
            result = self.sh(sys.executable, "-c", KILLED, str(n), str(INSTALL), *args, check=False)
            if result.returncode != 9:
                self.assertEqual(0, result.returncode, result.stderr)
                break
            with self.subTest(kill=n):
                if had or os.path.lexists(self.link):
                    self.version()
                    beside = Path(os.path.realpath(self.link)).parent
                    self.assertTrue((beside / "web/index.html").is_file() and (beside / "herdr-core").is_file())
                self.install(*args)
                self.assert_installed(tag)
        self.assert_installed(tag)
        self.assertGreater(n, 6, "the kills reached into the install")

    def test_a_fresh_install_killed_anywhere(self):
        self.release("v1")
        self.killed_everywhere("v1")

    def test_an_update_killed_anywhere(self):
        self.release("v0")
        self.install()
        self.release("v1")
        self.update()
        self.release("v2", lambda src: [(src / name).write_text("# v2's\n") for name in ("install/completion.bash", "install/dev-share.SKILL.md")])
        self.killed_everywhere("v2", "--tag", "v2")
        self.assertEqual({"tag": "v2"}, json.loads(self.pin.read_text()))

    def test_a_damaged_release_is_put_right_under_what_runs_from_it(self):
        self.release("v1")
        self.install()
        self.release("v2")  # Not what a repair of v1 goes to.
        folder = self.releases / "v1"
        used = subprocess.Popen([str(folder / "herdr-core")], env=self.env, stdin=subprocess.PIPE)
        self.addCleanup(used.communicate)
        for name in ("dev", "web/index.html", "cli/main.py", "dev-install", "install/completion.bash", "version", ".files.json"):
            with self.subTest(name):
                running = (folder / "herdr-core").stat().st_ino
                (folder / name).unlink()
                self.install()
                self.assert_installed("v1")
                self.assertTrue((folder / name).is_file())
                self.assertEqual(running, (folder / "herdr-core").stat().st_ino)
        with tarfile.open(fileobj=io.BytesIO(self.herdr)) as tar:
            herdr = tar.extractfile("herdr-core").read()
        for damage in (lambda path: path.unlink(), lambda path: path.chmod(0o644),
                       lambda path: (path.unlink(), path.write_text("half"))):
            damage(folder / "herdr-core")
            self.install()
            self.assert_installed("v1")
            self.assertEqual(herdr, (folder / "herdr-core").read_bytes())
        self.assertIsNone(used.poll())
        shutil.rmtree(folder)  # A link to nothing.
        self.install()
        self.assert_installed("v1")

    def test_a_repair_killed_anywhere(self):
        self.release("v1")
        self.install()
        for name in ("web/index.html", "install/completion.bash", "herdr-core"):
            (self.releases / "v1" / name).write_text("damaged")
        self.killed_everywhere("v1")

    def test_copying_killed_anywhere(self):
        self.release("v1")
        self.install()
        for n in range(100):
            for path in (self.data / "dev-shell.bash", self.home / ".claude/commands/dev-share.md"):
                path.write_text("old")
            result = self.sh(sys.executable, "-c", KILLED, str(n), str(self.releases / "v1/dev-install"), "--copies", check=False)
            self.assertIn(result.returncode, (0, 9), result.stderr)
            if result.returncode == 0:
                break
            self.install()
            self.assert_installed("v1")
        self.assertGreater(n, 3)

    def started_install(self, *args):
        child = subprocess.Popen([sys.executable, str(INSTALL), *args], env=self.env, cwd=self.root, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child

    def test_installs_at_once_take_turns(self):
        self.release("v1")
        self.release("v2")
        (self.github / "hold").touch()
        first = self.started_install()
        self.wait_for(lambda: (self.github / "calls").exists() and "dev-cli.tar.gz" in (self.github / "calls").read_text(), "a download")
        others = [self.started_install(), self.started_install("--tag", "v1")]
        for child in others:
            self.assertEqual("dev: waiting for another dev-install\n", child.stdout.readline())
        self.assertEqual(1, (self.github / "calls").read_text().count("dev-cli.tar.gz"))
        (self.github / "hold").unlink()
        for child in (first, *others):
            out = child.communicate(timeout=60)[0]
            self.assertEqual(0, child.returncode, out)
        self.assert_installed("v1")
        self.assertEqual(["v1", "v2"], self.kept())
        self.assertEqual(2, (self.github / "calls").read_text().count("dev-cli.tar.gz"))

    def test_old_releases_go_once_nothing_runs_from_them(self):
        self.release("v1")
        self.install()
        used = subprocess.Popen([str(self.releases / "v1/herdr-core")], env=self.env, stdin=subprocess.PIPE)
        self.addCleanup(used.communicate)
        for tag in ("v2", "v3"):
            self.release(tag)
            self.update()
        self.assertEqual(["v1", "v2", "v3"], self.kept())
        # A ps that fails says nothing about what runs.
        used.communicate()
        self.put("bin/ps", "#!/bin/sh\nexit 1\n")
        self.release("v4")
        self.update()
        self.assertEqual(["v1", "v2", "v3", "v4"], self.kept())
        (self.root / "bin/ps").unlink()
        self.release("v5")
        self.update()
        self.assertEqual(["v4", "v5"], self.kept())
        self.assert_installed("v5")

    def test_the_shell_file(self):
        self.release("v1")
        self.install()
        shell = self.data / "dev-shell.bash"
        worktree = self.data / "worktrees/proj/feat"
        worktree.mkdir(parents=True)
        self.put("bin/dev", '#!/bin/sh\necho "dev $*"\n')
        script = (f'PROMPT_COMMAND="echo theirs"; . {shell}; . {shell}; echo "$PROMPT_COMMAND"; '
                  'for d in "$1" ~ ~/.local /; do cd "$d"; eval "$PROMPT_COMMAND"; echo "$DEV_PROMPT_TAG|$DEV_PROMPT_PWD"; done; '
                  'claude a "b c"; codex; agy x; opencode')
        self.assertEqual(["__dev_prompt_pwd; echo theirs", "theirs", "dev:|proj/feat", "theirs", "|~", "theirs",
                          "|~/.local", "theirs", "|/", "dev __agent claude a b c", "dev __agent codex", "dev __agent agy x", "dev __agent opencode"],
                         self.sh("bash", "-euc", script, "bash", str(worktree)).stdout.splitlines())
        script = f'set -u; PROMPT_COMMAND=(one two); . {shell}; . {shell}; printf "%s\\n" "${{PROMPT_COMMAND[@]}}"'
        self.assertEqual("__dev_prompt_pwd; one\ntwo\n", self.sh("bash", "-c", script).stdout)
        # The rest of PROMPT_COMMAND sees the last command's exit status.
        script = f'PROMPT_COMMAND=\'echo "$?"\'; . {shell}; (exit 7); eval "$PROMPT_COMMAND"'
        self.assertEqual("7\n", self.sh("bash", "-c", script).stdout)
        # An alias of an agent's name is no part of the wrapper's definition, and runs the wrapper.
        script = (f"shopt -s expand_aliases\nalias claude='claude --model x' codex=/x/codex agy='FOO=1 agy'\n. {shell}\n. {shell}\n"
                  "claude hi\nagy hi\nunalias codex\ncodex hi")
        result = self.sh("bash", "-c", script)
        self.assertEqual(("dev __agent claude --model x hi\ndev __agent agy hi\ndev __agent codex hi\n", ""),
                         (result.stdout, result.stderr))
        self.assertEqual("__dev_prompt_pwd\n", self.sh("bash", "-uc", f'. {shell}; echo "$PROMPT_COMMAND"').stdout)

    @staticmethod
    def sources():
        """The files under src/, as a release names them."""
        return [path.relative_to(REPO / "src").as_posix() for path in (REPO / "src").rglob("*")
                if path.is_file() and "__pycache__" not in path.parts]

    def test_a_build_is_the_same_bytes_each_time(self):
        self.release("v1")
        built = self.github / "releases/v1"
        source = self.root / "source-v1"
        for path in (source / "src").rglob("*"):
            os.utime(path, (1, 1))
            path.chmod(path.stat().st_mode & 0o700)
        (source / "src/__pycache__").mkdir()
        (source / "src/__pycache__/x.pyc").write_text("x")
        self.sh(sys.executable, str(source / "scripts/build_release.py"), "v1", "again")
        self.assertEqual(["SHA256SUMS", "dev-cli.tar.gz", "dev-install"], sorted(path.name for path in built.iterdir()))
        for path in built.iterdir():
            self.assertEqual(path.read_bytes(), (self.root / "again" / path.name).read_bytes(), path.name)
        self.sh("sha256sum", "-c", "SHA256SUMS", cwd=built)
        with tarfile.open(built / "dev-cli.tar.gz") as tar:
            self.assertEqual(sorted([*self.sources(), "herdr-core.json", "version", "LICENSE"]), tar.getnames())
        self.assertNotEqual(0, self.sh(sys.executable, str(REPO / "scripts/build_release.py"), "a/b", "x", check=False).returncode)


class PrivateTests(InstallCase):
    """The releases of a private repository, by GitHub's API. dev-install has no setting for where that is, so these run a copy
    of it, and releases with one, that has the stand-ins' addresses in place of GitHub's."""
    REPO, SECRET = "renzbagaporo-labs/dev-cli", "github_pat_S3cretT0ken"
    NEEDS = "It has to be valid and have read access to the contents of that repository."

    def setUp(self):
        super().setUp()
        del self.env["DEV_RELEASES_URL"]
        self.token = self.home / ".config/dev-cli/github-token"
        self.asked, self.stored = [], []  # The (path, headers) that the API and the host it redirects to got.
        self.refuses, self.also, self.breaks, self.elsewhere, self.moved, self.back = None, {}, None, "", False, False
        test = self

        class Stored(http.server.BaseHTTPRequestHandler):
            """Where the API sends who wants a file, at /<tag>/<name>, with a signature: another host, as its port is another."""
            def do_GET(self):
                test.stored.append((self.path, dict(self.headers)))
                if test.back:
                    return self.say(302, Location=f"{test.api}{self.path}")
                file = test.github / "releases" / self.path.partition("?")[0].strip("/")
                self.say(test.breaks or 200, file.read_bytes())

            say, log_message = PrivateTests.say, lambda self, *args: None

        class Api(Stored):
            """GitHub's API: 401 for a token it does not know, 404 for one that sees no such thing, or what refuses says."""
            def do_GET(self):
                test.asked.append((self.path, dict(self.headers)))
                path, base = self.path, f"/repos/{test.REPO}"
                if self.headers.get("Authorization") != f"Bearer {test.SECRET}":
                    return self.say(401)
                if test.moved and path.startswith(base):  # The repository has another name since.
                    return self.say(301, Location=f"{test.api}/repositories/1{path[len(base):]}")
                path = path.replace("/repositories/1", base, 1)
                if test.refuses:
                    return self.say(test.refuses, **test.also)
                if path == f"{base}/releases?per_page=1":
                    return self.say(200, b"[]")
                if path == f"{base}/contents/src/dev-install" and self.headers.get("Accept") == "application/vnd.github.raw+json":
                    return self.say(200, test.program.read_bytes())
                last = test.github / "latest"
                if path == f"{base}/releases/latest" and last.exists():
                    path = f"{base}/releases/tags/{last.read_text()}"
                if path.startswith(f"{base}/releases/tags/") and (folder := test.github / "releases" / path.split("/")[-1]).is_dir():
                    at = test.elsewhere or f"{test.api}{base}/releases/assets"
                    return self.say(200, json.dumps({"tag_name": folder.name, "assets": [
                        {"name": file.name, "url": f"{at}/{folder.name}/{file.name}"} for file in folder.iterdir()]}).encode())
                if path.startswith(f"{base}/releases/assets/") and self.headers.get("Accept") == "application/octet-stream":
                    return self.say(302, Location=f"{test.storage}/{path.split('/assets/')[1]}?sig=signed")
                self.say(404)

        self.api, self.storage = self.serve(Api), self.serve(Stored)
        self.program = self.root / "dev-install"
        self.program.write_text(self.pointed(INSTALL.read_text()))
        self.gh()

    def say(self, status, data=b"", **headers):
        self.send_response(status)
        for name, value in {"Content-Length": str(len(data)), **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)

    def serve(self, handler):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def pointed(self, text):
        for old, new in (('API = "https://api.github.com"', f'API = "{self.api}"'), ('f"https://github.com/{REPO}/releases"', f'"{self.host}/releases"'),
                         ("GH_WAITS = 30", "GH_WAITS = 1")):
            self.assertEqual(1, text.count(old), old)
            text = text.replace(old, new)
        return text

    def release(self, tag, edit=None, **given):
        def both(src):
            (src / "dev-install").write_text(self.pointed((src / "dev-install").read_text()))
            edit and edit(src)
        super().release(tag, both, **given)

    def gh(self, does="exit 1"):
        """A gh that notes how it was called and what it could see, and does what does says."""
        self.put("bin/gh", f'#!/bin/sh\necho "$*" >>"{self.root}/gh.txt"\nenv >>"{self.root}/seen.txt"\n{does}\n')

    def install(self, *args, ok=True, env=None):
        result = self.sh(sys.executable, str(self.program), *args, check=False, env=env)
        self.assertEqual(0 if ok else 1, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(self.SECRET, result.stdout + result.stderr)
        self.assertNotIn("sig=signed", result.stdout + result.stderr)
        return result.stdout + result.stderr

    def private(self):
        (self.github / "error").write_text("404")

    def test_the_first_token_there_is_installs_and_updates_and_goes_to_the_api_alone(self):
        self.private()
        # Notes what each program that dev-install starts could see, the next release's dev-install too.
        self.put("bin/ps", f'#!/bin/sh\nenv >>"{self.root}/seen.txt"\nPATH="{os.environ["PATH"]}" ps "$@" | tee -a "{self.root}/seen.txt"\n')
        def notes(src):
            text = (src / "dev-install").read_text()
            (src / "dev-install").write_text(text.replace("    if args.copies:\n", "    if args.copies:\n        with open("
                                             f"{str(self.root / 'seen.txt')!r}, 'a') as seen:\n            print(sys.argv, os.environ, file=seen)\n"))
        file = lambda text: (self.token.write_text(text), self.token.chmod(0o600))
        for n, (text, given, gh) in enumerate(((f"{self.SECRET}\n", "other", "echo other"), ("", self.SECRET, "echo other"),
                                               (None, "", f"echo {self.SECRET}")), 1):
            with self.subTest(file=text, given=given):
                file(text) if text is not None else self.token.unlink()
                self.gh(gh)
                self.release(f"v{n}", notes)
                self.env["GH_TOKEN"] = given
                self.assertIn(f"v{n}\n", self.install() if n == 1 else self.update())
                self.assert_installed(f"v{n}")
                if n != 2:  # Where it is in the environment as it was before.
                    self.assertNotIn(self.SECRET, (self.root / "seen.txt").read_text())
                (self.root / "seen.txt").write_text("")
        self.assertEqual("auth token --hostname github.com\n", (self.root / "gh.txt").read_text())
        self.assertEqual({f"Bearer {self.SECRET}"}, {headers["Authorization"] for _, headers in self.asked})
        self.assertEqual(6, len(self.stored))
        self.assertFalse([headers for _, headers in self.stored if "Authorization" in headers or self.SECRET in str(headers)])
        self.assertFalse((self.github / "calls").exists(), "the public pages were not asked")
        self.assertEqual([], [path for path in self.home.rglob("*") if path.is_file() and self.SECRET.encode() in path.read_bytes()])

    def test_herdr_cores_host_and_a_place_of_your_own_get_no_token(self):
        self.token.write_text(self.SECRET)
        self.release("v1")
        got = []
        class Host(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                got.append((self.path, dict(self.headers)))
                PrivateTests.say(self, 302, Location=f"{test.host}{self.path}")
            log_message = lambda self, *args: None
        test, real = self, self.host
        self.host = self.serve(Host)
        self.release("v2")
        self.host = real
        self.install()
        self.assertEqual([f"/1/herdr-core-{TARGET}.tar.gz"], [path for path, _ in got])
        # The other place, with a token at hand that is no good as well, and a gh.
        self.asked.clear()
        self.private()
        given = {"DEV_RELEASES_URL": f"{self.host}/releases", "GH_TOKEN": self.SECRET}
        for text in (self.SECRET, "b\na\nd"):
            self.token.write_text(text)
            self.assertTrue(self.install("--tag", "v1", ok=False, env=given).endswith("has no release v1 with a dev-cli.tar.gz\n"))
        (self.github / "error").unlink()
        self.install("--tag", "v1", env={**given, "DEV_RELEASES_URL": f"{got and self.serve(Host)}/releases"})
        self.assertGreater(len(got), 2)
        self.assertFalse([headers for _, headers in got if "Authorization" in headers or self.SECRET in str(headers)])
        self.assertEqual([], self.asked)
        self.assertFalse((self.root / "gh.txt").exists())

    def test_a_repository_that_was_renamed_is_followed_with_the_token(self):
        self.private()
        self.token.write_text(self.SECRET)
        self.moved = True
        self.assertIn(f"{self.REPO} has no release\n", self.install(ok=False))  # As its list of releases says.
        self.release("v1")
        self.assertIn(f"{self.REPO} has no release v9\n", self.install("--tag", "v9", ok=False))
        self.asked.clear()
        self.install()
        self.assert_installed("v1")
        repo = f"/repos/{self.REPO}"
        paths = ["/releases/latest", "/releases/tags/v1", "/releases/assets/v1/dev-cli.tar.gz", "/releases/assets/v1/SHA256SUMS"]
        self.assertEqual([f"{base}{path}" for path in paths for base in (repo, "/repositories/1")], [path for path, _ in self.asked])
        self.assertEqual({f"Bearer {self.SECRET}"}, {headers.get("Authorization") for _, headers in self.asked})
        self.assertEqual(2, len(self.stored))
        self.assertNotIn(self.SECRET, str(self.stored))
        self.refuses = 403
        self.assertIn("GitHub does not let the token from", self.install("--tag", "v2", ok=False))

    def test_the_token_does_not_come_back_to_the_api_from_another_host(self):
        self.token.write_text(self.SECRET)
        self.release("v1")
        self.back = True
        self.install(ok=False)
        (path, headers), before = self.asked[-1], self.asked[:-1]
        self.assertEqual("/v1/dev-cli.tar.gz?sig=signed", path)
        self.assertNotIn("Authorization", headers)
        self.assertEqual({f"Bearer {self.SECRET}"}, {headers["Authorization"] for _, headers in before})
        self.assertNotIn(self.SECRET, str(self.stored))

    def test_the_token_follows_to_githubs_api_and_nothing_that_looks_like_it(self):
        """As dev-install is, with the API's real address; nothing is asked."""
        installer = runpy.run_path(str(INSTALL))
        request = urllib.request.Request("https://api.github.com/repos/x")
        request.add_unredirected_header("Authorization", "Bearer x")
        for url, sent in (("https://api.github.com/repositories/1", True), ("https://api.github.com.evil/", False),
                          ("https://api.github.com@evil/", False), ("https://api.github.com:444/", False), ("http://api.github.com/", False),
                          ("https://evil/https://api.github.com/", False), ("https://uploads.github.com/", False)):
            with self.subTest(url):
                on = installer["Redirects"]().redirect_request(request, None, 301, "Moved", {}, url)
                self.assertEqual(sent, "Bearer x" in {**on.headers, **on.unredirected_hdrs}.values())

    def test_a_token_that_is_refused_is_said_with_where_it_is_from_and_no_other_is_tried(self):
        self.release("v1")
        places = {str(self.token): lambda token: self.token.write_text(token), "GH_TOKEN": lambda token: self.env.update(GH_TOKEN=token),
                  "gh auth token": lambda token: self.gh(f"echo {token}")}
        for source, put in places.items():
            for name in places.values():
                name("")
            self.token.unlink()
            put(self.SECRET)
            if source != "gh auth token":
                self.gh("echo another")
            for code in (401, 403, 404):
                with self.subTest(source=source, code=code):
                    self.refuses = code
                    on = "Put another one there" if source == str(self.token) else f"One in {self.token} goes before that one"
                    for args in ((), ("--tag", "v1")):
                        self.assertEqual(f"dev: GitHub does not let the token from {source} read {self.REPO} (HTTP {code}). {self.NEEDS} {on}\n",
                                         self.install(*args, ok=False).replace("dev: downloading v1\n", ""))
            self.assertEqual({f"Bearer {self.SECRET}"}, {headers["Authorization"] for _, headers in self.asked})
        self.assertFalse((self.github / "calls").exists())
        self.assertEqual((False, []), (os.path.lexists(self.link), self.kept()))

    def test_what_is_not_the_tokens_fault_is_said_as_it_is(self):
        self.token.write_text(self.SECRET)
        self.assertIn(f"{self.REPO} has no release\n", self.install(ok=False))
        self.release("v1")
        self.assertIn(f"{self.REPO} has no release v9\n", self.install("--tag", "v9", ok=False))
        self.refuses = 403
        for self.also in ({"X_RateLimit_Remaining": "0"}, {"Retry_After": "60"}):
            self.assertRegex(self.install(ok=False), "/releases/latest: HTTP Error 403: .*limit on requests; try again later\n")
        self.refuses, self.also = 429, {}
        self.assertIn("limit on requests; try again later\n", self.install(ok=False))
        self.refuses = 500
        self.assertIn("/releases/latest: HTTP Error 500", self.install(ok=False))
        self.refuses = None
        for self.breaks in (403, 404):  # Of the host the files are on.
            self.assertIn(f"v1/dev-cli.tar.gz: HTTP Error {self.breaks}", self.install(ok=False))
        self.breaks = None
        for self.elsewhere in (f"{self.storage}/x", f"{self.api}.example.invalid", f"{self.api}@127.0.0.1", "file:///etc", "None"):
            stored = len(self.stored)
            self.assertIn(f"leads to {self.elsewhere}/v1/dev-cli.tar.gz, which is not on {self.api}", self.install(ok=False))
            self.assertEqual(stored, len(self.stored))
        self.elsewhere = ""
        archive, sums = self.github / "releases/v1/dev-cli.tar.gz", self.github / "releases/v1/SHA256SUMS"
        good, listed = archive.read_bytes(), sums.read_text()
        archive.write_bytes(good + b"x")
        self.assertIn("does not match its checksum", self.install(ok=False))
        archive.write_bytes(good)
        sums.unlink()
        self.assertIn("release v1 has no SHA256SUMS", self.install(ok=False))
        self.assertEqual((False, []), (os.path.lexists(self.link), self.kept()))
        sums.write_text(listed)
        self.install("--tag", "v1")
        self.assertIn("pinned to v1", self.update(ok=False))

    def test_a_token_no_header_can_have_is_refused_without_showing_it(self):
        for token in ("one\ntwo", "one\r\nX-Two: three", "on\u00e9two", "one two", "one\x00two", "\ufeffonetwo"):
            for source in (str(self.token), "GH_TOKEN", "gh auth token"):
                if source == "GH_TOKEN" and "\0" in token:
                    continue  # No environment can have it.
                with self.subTest(token=token, source=source):
                    self.token.write_bytes(token.encode() if source == str(self.token) else b" \n")
                    (self.root / "token.txt").write_bytes(token.encode())
                    self.gh(f'cat "{self.root}/token.txt"')
                    out = self.install(ok=False, env={"GH_TOKEN": token if source == "GH_TOKEN" else ""})
                    self.assertEqual(f"dev: the token from {source} has a space, a line break or another character in it that no token has\n", out)
        self.assertEqual([], self.asked)

    def test_without_a_token_the_public_pages_are_asked_and_a_private_repository_is_said(self):
        self.release("v1")
        self.token.write_text("\n")
        for gh in ("exit 1", f"echo {self.SECRET}; exit 1", "exec sleep 20", ""):
            with self.subTest(gh=gh):
                self.gh(gh)
                self.private()
                start = time.monotonic()
                for args in ((), ("--tag", "v1")):
                    self.assertIn(f"The repository may be private, which takes a token with read access to its contents: put one in {self.token}, "
                                  "or run gh auth login\n", self.install(*args, ok=False))
                self.assertLess(time.monotonic() - start, 15)
                (self.github / "error").unlink()
                self.install()
                self.assert_installed("v1")
                self.link.unlink()
                shutil.rmtree(self.releases)
        self.assertEqual([], self.asked)

    def test_a_token_that_cannot_be_read_stops_it(self):
        self.token.mkdir()
        self.assertIn(str(self.token), self.install(ok=False, env={"GH_TOKEN": self.SECRET}))
        self.assertEqual([], self.asked)

    def test_the_commands_the_readme_has_for_a_first_install(self):
        self.private()
        self.release("v1")
        blocks = [block.split("```")[0] for block in (REPO / "README.md").read_text().split("```bash\n")[1:]]
        [by_gh] = [block for block in blocks if "gh release download" in block]
        keep, by_curl = [block for block in blocks if "/github-token" in block]
        run = lambda block, **given: self.sh("bash", "-euc", f"set -o pipefail\n{block.replace('https://api.github.com', self.api)}", **given)

        def updating(block):
            self.assertTrue(block.endswith("| python3 -I -\n"))
            return block.replace("python3 -I -\n", "python3 -I - --update\n")

        def gone():
            self.link.unlink()
            shutil.rmtree(self.releases)

        self.gh(f'case "$1" in auth) echo {self.SECRET};; release) cat "{self.program}";; esac')
        run(by_gh)
        self.assert_installed("v1")
        self.assertIn(f"release download --repo {self.REPO} --pattern dev-install --output -\n", (self.root / "gh.txt").read_text())
        # Over an installed one, and with a pin.
        self.install("--tag", "v1")
        self.release("v2")
        self.assertIn("pinned to v1", self.sh("bash", "-uc", updating(by_gh), check=False).stderr)
        run(by_gh)
        self.assert_installed("v1")
        run(updating(by_gh))
        self.assert_installed("v2")
        gone()
        run(updating(by_gh))
        self.assert_installed("v2")
        # With curl, a file of before that others can read, and a repository that has another name since.
        self.gh()
        self.put("bin/curl", f'#!/bin/sh\necho "$*" >>"{self.root}/argv.txt"\nPATH="{os.environ["PATH"]}" exec curl "$@"\n')
        self.token.touch()
        self.token.chmod(0o644)
        for self.moved, typed in ((False, f"{self.SECRET}\n"), (True, f"\n  {self.SECRET} \n\n")):
            with self.subTest(typed=typed):
                gone()
                self.assertTrue(keep.endswith("\ncat > ~/.config/dev-cli/github-token\n"), "last, or it takes what is pasted after it")
                run(keep, given=typed)
                self.assertEqual((typed, 0o600), (self.token.read_text(), self.token.stat().st_mode & 0o777))
                run(by_curl)
                self.assert_installed("v2")
        self.assertIn("/repositories/1/contents/src/dev-install", [path for path, _ in self.asked])
        self.assertNotIn(self.SECRET, (self.root / "argv.txt").read_text())

    def test_the_api_is_asked_through_the_environments_proxy(self):
        self.token.write_text(self.SECRET)
        self.program.write_text(self.program.read_text().replace(f'"{self.api}"', '"http://api.example.invalid"'))
        self.install(ok=False, env={"http_proxy": self.api})
        self.assertIn(f"http://api.example.invalid/repos/{self.REPO}/releases/latest", [path for path, _ in self.asked])


class RunningTests(InstallCase):
    """What runs while dev is updated: the share server, herdr-core's server and the agents in it."""

    def real_herdr(self):
        """Releases with the real herdr-core, and a claude to run in it."""
        self.agent_setup()
        self.herdr = self.packed({"herdr-core": Path(shutil.which("herdr-core")).read_bytes()})

    def installed(self, tag="v1"):
        self.release(tag)
        self.install()
        self.program = self.link

    def command(self, pid):
        return self.sh("ps", "-ww", "-o", "command=", "-p", str(pid), check=False).stdout.strip()

    def index(self):
        return self.request("GET", "/")[2].decode()

    def server_log(self):
        return (self.data / "share/server.log").read_text()

    def hc_pid(self):
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(5)
            conn.connect(self.hc_env()["HC_SOCKET"])
            conn.sendall(b'{"jsonrpc":"2.0","id":1,"method":"server.status","params":{}}\n')
            return json.loads(conn.makefile().readline())["result"]["pid"]

    def poll(self, path):
        """Ask for path over and over, as an open page does; the list of what went wrong, filled as it does."""
        wrong, stop = [], threading.Event()

        def ask():
            while not stop.is_set():
                try:
                    status = self.request("GET", path)[0]
                    if status != 200:
                        wrong.append(status)
                except OSError as error:
                    wrong.append(error)
                time.sleep(0.02)

        thread = threading.Thread(target=ask)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(stop.set)
        return wrong

    def begin_upload(self, name, body):
        """Send the first half of body as an upload to feat's page; the connection, once the server writes it."""
        conn = socket.create_connection(("127.0.0.1", self.port), timeout=30)
        self.addCleanup(conn.close)
        conn.sendall(f"POST /proj/feat/upload?name={name} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n".encode())
        conn.sendall(body[:len(body) // 2])
        self.wait_for(lambda: list((self.wt("feat") / ".dev/share").glob(f"*{name}.part")), "the upload to begin")
        return conn

    @real_server
    def test_an_update_with_a_server_an_agent_and_an_upload_active(self):
        self.real_herdr()
        self.installed()
        self.dev("wt", "open", "feat")
        self.start_agent(self.pane_of("proj/feat"))
        [agent], hc, server = self.hc_live(), self.hc_pid(), self.server_pid()
        self.assertIn(str(self.releases / "v1/herdr-core"), self.command(hc))
        self.assertIn(str(self.releases / "v1/dev"), self.command(server))
        wrong = self.poll("/proj/feat/log")
        body = os.urandom(6 << 20)
        conn = self.begin_upload("big.bin", body)

        self.release("v2")
        self.assertIn("updated from v1 to v2", self.update())
        self.assertEqual("v2", self.version())
        # The server has looked for a new release by now, and stays with the upload.
        time.sleep(5)
        self.assertIn("<title>dev v1</title>", self.index())
        self.assertIn(str(self.releases / "v1/dev"), self.command(server))
        conn.sendall(body[len(body) // 2:])
        answer = b"".join(iter(lambda: conn.recv(65536), b""))
        self.assertIn(b" 200 ", answer.splitlines()[0])
        entry = json.loads(answer.partition(b"\r\n\r\n")[2])
        self.assertEqual(body, (self.wt("feat") / ".dev/share" / entry["file"]).read_bytes())
        self.assertEqual([entry], self.shared(self.wt("feat")))

        self.wait_for(lambda: "<title>dev v2</title>" in self.index(), "the new release's code")
        self.assertIn(b"<!-- v2 -->", self.request("GET", "/proj/feat/")[2])
        self.assertIn(str(self.releases / "v2/dev"), self.command(server))
        # The same process holds the same lock and port, and nobody saw it gone.
        self.assertEqual(server, self.server_pid())
        self.assertEqual({"pid": server, "port": self.port}, json.loads((self.data / "share/server.json").read_text()))
        self.dev("web", "url", cwd=self.wt("feat"))
        self.assertEqual(server, self.server_pid())
        self.assertEqual([], wrong)
        # The agent and its server went on, and take the new release's herdr-core.
        self.assertEqual((agent["pid"], hc), (self.hc_live()[0]["pid"], self.hc_pid()))
        window = self.sh("tmux", "new-window", "-P", "-F", "#{pane_id}", "-t", f"={self.full('proj/feat')}",
                         "-c", str(self.wt("feat"))).stdout.strip()
        self.start_agent(window)
        self.assertEqual(2, len(self.hc_live()))
        attached = str(self.releases / "v2/herdr-core") + " attach"
        self.wait_for(lambda: attached in self.sh("ps", "-A", "-ww", "-o", "command=").stdout, "the new client")
        # v1 stays while herdr-core's server runs from it, though two releases older.
        said, browser = self.terminal("/proj/feat/terminal")
        self.assertIn(" 101 ", said)
        self.release("v3")
        self.update()
        browser.settimeout(30)
        with contextlib.suppress(ConnectionResetError):
            shown = b"".join(iter(lambda: browser.recv(65536), b""))
            self.assertIn(b'"window"', shown)
            self.assertNotIn(b'"ended"', shown)  # By which the page would wait for you to open it again.
        self.assertEqual(["v1", "v2", "v3"], self.kept())
        self.wait_for(lambda: "<title>dev v3</title>" in self.index(), "the third release")
        self.assertEqual((server, agent["pid"], hc), (self.server_pid(), self.hc_live()[0]["pid"], self.hc_pid()))
        # The end is as ever: the last session closed, both servers go.
        self.dev("wt", "close", "-f", "feat")
        self.wait_for(lambda: self.server_pid() is None, "the share server to end")
        self.wait_for(lambda: not self.command(hc), "herdr-core's server to end")

    @real_server
    def test_a_release_whose_dev_does_not_run_leaves_the_server_serving(self):
        self.refused("dev")

    @real_server
    def test_a_release_with_a_broken_module_leaves_the_server_serving(self):
        self.refused("web/terminal.py")

    def refused(self, broken):
        """The server serves on when the next release's file broken is no Python."""
        self.installed()
        self.dev("wt", "open", "feat")
        server = self.server_pid()
        self.release("v2", lambda src: (src / broken).write_text("this is not python\n"))
        self.update()
        self.wait_for(lambda: "still serving from" in self.server_log(), "the server to refuse it")
        self.assertIn("<title>dev v1</title>", self.index())
        self.assertIn(b"<!-- v1 -->", self.request("GET", "/proj/feat/")[2])
        self.assertEqual(server, self.server_pid())
        # dev itself may be broken now: the installer by itself puts it right.
        self.install("--tag", "v1")
        self.assertEqual("v1", self.version())

    @real_server
    def test_a_release_that_fails_once_it_took_over_leaves_dev_able_to_start_one(self):
        self.installed()
        self.dev("wt", "open", "feat")
        server = self.server_pid()

        def spoil(src):
            text = (src / "web/server.py").read_text()
            (src / "web/server.py").write_text(text.replace("    if args:\n        lock, server", "    if args:\n        raise Fail('no')\n        lock, server"))

        self.release("v2", spoil)
        self.update()
        self.wait_for(lambda: self.server_pid() is None, "the server to fail")
        self.dev("web", "url", cwd=self.wt("feat"))
        self.assertNotIn(self.server_pid(), (None, server))
        self.assertIn("<title>dev v2</title>", self.index())

    @real_server
    def test_an_upload_begun_during_the_check_is_finished_first(self):
        self.installed()
        self.dev("wt", "open", "feat")
        server, gate = self.server_pid(), self.root / "gate"
        gate.touch()

        def gated(src):
            text, at = (src / "web/server.py").read_text(), '    if args == ["--check"]:\n'
            self.assertEqual(1, text.count(at))
            (src / "web/server.py").write_text(text.replace(at, f"{at}        while os.path.exists({str(gate)!r}):\n            time.sleep(0.05)\n"))

        def checking():
            return "__serve --check" in self.sh("ps", "-A", "-ww", "-o", "command=").stdout

        self.release("v2", gated)
        self.update()
        self.wait_for(checking, "the check")
        body = os.urandom(1 << 20)
        conn = self.begin_upload("late.bin", body)
        gate.unlink()
        self.wait_for(lambda: not checking(), "the check to end")
        time.sleep(2)  # What the server gives open requests, before it goes on as it was.
        self.assertIn("<title>dev v1</title>", self.index())
        conn.sendall(body[len(body) // 2:])
        answer = b"".join(iter(lambda: conn.recv(65536), b""))
        self.assertIn(b" 200 ", answer.splitlines()[0])
        entry = json.loads(answer.partition(b"\r\n\r\n")[2])
        self.assertEqual(body, (self.wt("feat") / ".dev/share" / entry["file"]).read_bytes())
        self.wait_for(lambda: "<title>dev v2</title>" in self.index(), "the new release's code")
        self.assertEqual(server, self.server_pid())

    def test_only_a_release_gives_way_and_only_to_a_release(self):
        for tag in ("v1", "v2"):
            self.release(tag)
            self.install("--tag", tag)
        script = ("import os, sys\nsys.path.insert(0, os.path.dirname(sys.argv[1]))\n"
                  "from web.server import other_release\nprint(other_release())")

        def seen_by(dev):
            return self.sh(sys.executable, "-c", script, str(dev)).stdout.strip()

        v1, v2, checkout = self.releases / "v1/dev", self.releases / "v2/dev", self.root / "source-v2/src/dev"
        self.assertEqual([str(v2), "None", "None"], [seen_by(dev) for dev in (v1, v2, checkout)])
        self.link.unlink()
        self.assertEqual("None", seen_by(v1))
        self.link.symlink_to(checkout)
        self.assertEqual("None", seen_by(v1))

    @real_server
    def test_a_server_from_a_checkout_stays_on_it(self):
        self.release("v1")
        self.install()
        self.dev("wt", "open", "feat")
        server = self.server_pid()
        time.sleep(5)  # A look or more.
        self.assertEqual(server, self.server_pid())
        self.assertIn(str(DEV), self.command(server))
        self.assertNotIn("<title>dev v1</title>", self.index())
        self.assertEqual("no release: run from a checkout", self.dev("--version").strip())
