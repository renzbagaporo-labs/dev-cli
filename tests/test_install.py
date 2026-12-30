"""dev-install and dev update, src/dev-install, against releases built here by scripts/build_release.py.

A server on the loopback serves the releases from a folder, at the addresses
GitHub has them at, and the herdr-core they name.
"""

import hashlib
import http.server
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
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
        with (self.github / "releases/v1/dev-install").open() as script:
            self.sh(sys.executable, "-", "--tag", "v1", stdin=script)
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
                  'claude a "b c"; codex; agy x')
        self.assertEqual(["__dev_prompt_pwd; echo theirs", "theirs", "dev:|proj/feat", "theirs", "|~", "theirs",
                          "|~/.local", "theirs", "|/", "dev __agent claude a b c", "dev __agent codex", "dev __agent agy x"],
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
        self.dev("feat")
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
        self.dev("share", cwd=self.wt("feat"))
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
        self.release("v3")
        self.update()
        self.assertEqual(["v1", "v2", "v3"], self.kept())
        self.wait_for(lambda: "<title>dev v3</title>" in self.index(), "the third release")
        self.assertEqual((server, agent["pid"], hc), (self.server_pid(), self.hc_live()[0]["pid"], self.hc_pid()))
        # The end is as ever: the last session closed, both servers go.
        self.dev("close", "-f", "feat")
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
        self.dev("feat")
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
        self.dev("feat")
        server = self.server_pid()

        def spoil(src):
            text = (src / "web/server.py").read_text()
            (src / "web/server.py").write_text(text.replace("    if args:\n        lock, server", "    if args:\n        raise Fail('no')\n        lock, server"))

        self.release("v2", spoil)
        self.update()
        self.wait_for(lambda: self.server_pid() is None, "the server to fail")
        self.dev("share", cwd=self.wt("feat"))
        self.assertNotIn(self.server_pid(), (None, server))
        self.assertIn("<title>dev v2</title>", self.index())

    @real_server
    def test_an_upload_begun_during_the_check_is_finished_first(self):
        self.installed()
        self.dev("feat")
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
        self.dev("feat")
        server = self.server_pid()
        time.sleep(5)  # A look or more.
        self.assertEqual(server, self.server_pid())
        self.assertIn(str(DEV), self.command(server))
        self.assertNotIn("<title>dev v1</title>", self.index())
        self.assertEqual("no release: run from a checkout", self.dev("--version").strip())
