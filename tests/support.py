"""What dev's tests share: a home, repositories and a tmux server of each test's own.

Every test works in a temporary directory: a private HOME, git config and
tmux server, bare repositories standing in for the remotes origin and
upstream, and a clone of origin, proj, as the main checkout. The global git
excludes are left empty on purpose: dev has to keep .dev/ out of git itself.
"""

import contextlib
import fcntl
import hashlib
import http.client
import importlib.util
import json
import os
import pty
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import types
import unittest
from pathlib import Path

DEV = Path(__file__).resolve().parent.parent / "src/dev"
LOCK = "use dev rm, which archives .dev"
# No test asks the systemd user manager of who runs them, which answers in this folder, nor starts a unit there: neither a
# program with the environment of these tests nor, by DevCase.env, one with a test's own.
os.environ["XDG_RUNTIME_DIR"] = "/nonexistent"
os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
GITCONFIG = """\
[user]
\tname = Test
\temail = test@example.invalid
[init]
\tdefaultBranch = main
[protocol "file"]
\tallow = always
[advice]
\tdetachedHead = false
"""


# A claude, codex, agy and the like for the agent tests: reports its state to hc through OSC 7501 as Claude Code does, notes the
# environment it was given and each line typed into it, and answers. "title x" gives it that terminal title, "run x"
# has it run a command, "work" keeps it working until "rest", a line with block in it leaves it blocked,
# and "limit" ends its turn in an error.
FAKE_AGENT = r"""#!/usr/bin/env python3
import fcntl, os, subprocess, sys
if "--help" in sys.argv:
    print("--no-daemon --no-server --settings")
    sys.exit(0)
if "--version" in sys.argv:
    print("fake claude 1.0")
    sys.exit(0)
with open(".dev/agent_env.txt", "w") as f:
    f.write(f"FOO={os.environ.get('FOO', '')}\nTMUX_PANE={os.environ.get('TMUX_PANE', '')}\n")
def status(state):
    sys.stdout.write(f"\033]7501;state={state}:app=claude-code{globals().get('SHOWN', '')}\033\\")
    sys.stdout.flush()
status("idle")
got = open(f".dev/got_{os.path.basename(sys.argv[0])}.txt", "a", buffering=1)
for line in sys.stdin:
    does = line.split()[:1] not in (["open"], ["title"])  # What it does by itself, and not for a prompt.
    if does:
        status("working")
    print("got: " + line.strip(), flush=True)
    got.write(line)
    word, _, rest = line.strip().partition(" ")
    if word == "open":
        got.held = [*getattr(got, "held", []), open(rest)]
        if rest.endswith(".lock"):
            fcntl.flock(got.held[-1], fcntl.LOCK_EX)
    if word == "title":
        print(f"\033]2;{rest}\007", end="", flush=True)
    if word == "run":
        with open(".dev/ran.txt", "w") as out:
            code = subprocess.run(rest, shell=True, stdout=out, stderr=out).returncode
        os.replace(".dev/ran.txt", f".dev/ran_{code}.txt")
    if does and word != "work":
        status("blocked" if "block" in line else "error" if word == "limit" else "done")
"""


class Terminal:
    """A command on a terminal of its own, outside tmux: what it wrote so far, and what is typed."""

    def __init__(self, case, *command, size=(40, 120), cwd=None):
        self.said = b""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
                os.chdir(cwd or case.main)
                os.execve(command[0], command, case.env)
            finally:
                os._exit(1)
        threading.Thread(target=self.read, daemon=True).start()
        case.addCleanup(self.close)

    def read(self):
        with contextlib.suppress(OSError):
            while more := os.read(self.fd, 4096):
                self.said += more
        os.close(self.fd)  # Only here: another file would get its number while this still reads.

    def text(self):
        return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", self.said.decode(errors="replace")).replace("\r", "")

    def type(self, text):
        os.write(self.fd, text.encode())

    def close(self):
        if self.pid:
            with contextlib.suppress(OSError):
                os.kill(self.pid, signal.SIGKILL)
            with contextlib.suppress(OSError):
                os.waitpid(self.pid, 0)
        self.pid = 0


def fresh(name, **stands_in):
    """The module name of dev's, src/<name>.py, loaded anew, with stands_in in place of names of its own. Tests run beside
    each other in one process: what one replaces in a module they share, or in one of Python's, the others get too."""
    spec = importlib.util.spec_from_file_location(name, DEV.parent / f"{name.replace('.', '/')}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vars(module).update(stands_in)
    return module


def but(module, **others):
    """What stands in for the module, one of Python's: the same, but for others."""
    return types.SimpleNamespace(**{**vars(module), **others})


def real_server(test):
    """For a test that uses the share server: elsewhere dev finds its lock held, so starts none."""
    test.real_server = True
    return test


@unittest.skipUnless(shutil.which("git") and shutil.which("tmux") and shutil.which("pgrep"),
                     "needs git, tmux and pgrep")
class DevCase(unittest.TestCase):
    """The temporary directory and the helpers, for every test of dev."""
    program = DEV  # The dev under test.
    keeps = False  # Whether dev __keep runs: elsewhere dev finds its lock held, so starts none.

    def setUp(self):
        # In /tmp whatever TMPDIR says: on macOS that is so long that herdr-core's socket would not fit in it.
        self.root = Path(tempfile.mkdtemp(prefix="dev-", dir="/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.root / "bin").mkdir()
        (self.root / "gitconfig").write_text(GITCONFIG)
        # Every tmux call, dev's included, goes to this test's own socket: -S
        # wins over a TMUX that leaks in, which would name the developer's server.
        tmux = self.root / "bin/tmux"
        tmux.write_text(f'#!/bin/sh\nexec "{shutil.which("tmux")}" -S "{self.root / "tmux.sock"}" "$@"\n')
        tmux.chmod(0o755)
        # Built from nothing, so neither the TMUX of a session running the
        # tests nor the developer's own git config leaks in.
        self.env = {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "HOME": str(self.home),
            # dev keeps its archive and hooks under the XDG base directories.
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "XDG_RUNTIME_DIR": os.environ["XDG_RUNTIME_DIR"],
            # The root is outside any repo even when the temporary directory is in one.
            "GIT_CEILING_DIRECTORIES": str(self.root.parent),
            "SHELL": "/bin/sh",
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
        }
        self.addCleanup(self.sh, "tmux", "kill-server", check=False)
        # The share server's port: a free one, never the developer's 8765.
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.configure()
        if getattr(getattr(self, self._testMethodName), "real_server", False):
            self.addCleanup(self.stop_server)
        else:
            state = self.home / ".local/share/dev-cli/share/server.json"
            state.parent.mkdir(parents=True)
            held = state.open("a")
            self.addCleanup(held.close)
            fcntl.flock(held, fcntl.LOCK_EX)
        if not self.keeps:
            lock = self.home / ".local/share/dev-cli/locks" / f"keep-{hashlib.sha256(str(self.root / 'tmux.sock').encode()).hexdigest()[:8]}"
            lock.parent.mkdir(parents=True, exist_ok=True)
            kept = lock.open("a")
            self.addCleanup(kept.close)
            fcntl.flock(kept, fcntl.LOCK_EX)
        # The pages open without a password, as after dev web password --off.
        (config := self.home / ".config/dev-cli").mkdir(parents=True, exist_ok=True)
        (config / "password").write_text("off\n")
        for bare in ("origin.git", "upstream.git"):
            self.sh("git", "init", "-q", "--bare", bare)
        self.sh("git", "clone", "-q", "origin.git", "seed")
        self.commit("seed", "first")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main")
        self.sh("git", "clone", "-q", "origin.git", "proj")
        self.main = self.root / "proj"
        self.git("remote", "add", "upstream", str(self.root / "upstream.git"))

    # Helpers.

    def configure(self, url=""):
        """$XDG_CONFIG_HOME/dev-cli/share.json, as an installer writes it."""
        config = self.home / ".config/dev-cli/share.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"url": url, "port": self.port}))

    def server_pid(self):
        """The pid of the share server running, or None; it holds a lock on server.json while it runs."""
        state = self.home / ".local/share/dev-cli/share/server.json"
        if not state.exists():
            return None
        with state.open() as file:
            try:
                # Shared, as dev's own probe: an exclusive one could keep a starting server out.
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
                return None
            except BlockingIOError:
                deadline = time.monotonic() + 5
                while not (text := Path(state).read_text()).strip() and time.monotonic() < deadline:
                    time.sleep(0.05)
                return json.loads(text)["pid"]

    def stop_server(self):
        pid = self.server_pid()
        if pid:
            os.kill(pid, signal.SIGTERM)
            self.wait_for(lambda: self.server_pid() is None, "the share server to stop")

    def sh(self, *command, cwd=None, check=True, env=None, stdin=subprocess.DEVNULL, given=None):
        result = subprocess.run(command, cwd=cwd or self.root, env={**self.env, **(env or {})},
                                capture_output=True, text=True, timeout=120,
                                **({"stdin": stdin} if given is None else {"input": given}))
        if check and result.returncode:
            self.fail(f"{command} exited {result.returncode}:\n{result.stdout}{result.stderr}")
        return result

    def git(self, *args, where=None, check=True):
        return self.sh("git", "-C", str(where or self.main), *args, check=check)

    def dev(self, *args, cwd=None, ok=True, env=None, tty=False):
        """Run dev; tty gives it a terminal on stdin, as in a pane or popup."""
        stdin = subprocess.DEVNULL
        if tty:
            primary, stdin = pty.openpty()
            self.addCleanup(os.close, primary)
            self.addCleanup(os.close, stdin)
        result = self.sh(sys.executable, str(self.program), *args, cwd=cwd or self.main, check=False, env=env,
                         stdin=stdin)
        self.assertEqual(0 if ok else 1, result.returncode, result.stdout + result.stderr)
        # A crash exits 1 too: a refusal is dev's own message, never a traceback.
        self.assertNotIn("Traceback (most recent call last)", result.stderr)
        return result.stdout + result.stderr

    def login(self, password):
        """dev web password with password on standard input, as a setup program gives it."""
        return self.sh(sys.executable, str(self.program), "web", "password", given=password).stdout

    def commit(self, where, message):
        path = self.root / where
        (path / f"{message}.txt").write_text(message)
        self.sh("git", "-C", str(path), "add", "-A")
        self.sh("git", "-C", str(path), "commit", "-q", "-m", message)
        return self.sh("git", "-C", str(path), "rev-parse", "HEAD").stdout.strip()

    def wt(self, name):
        return self.home / ".local/share/dev-cli/worktrees/proj" / name

    def entries(self):
        blocks = self.git("worktree", "list", "--porcelain").stdout.strip().split("\n\n")
        return [dict(line.partition(" ")[::2] for line in block.splitlines()) for block in blocks]

    def entry(self, path):
        return next((e for e in self.entries() if e["worktree"] == os.path.realpath(path)), None)

    def sessions(self):
        return self.sh("tmux", "list-sessions", "-F", "#{session_name}", check=False).stdout.splitlines()

    def full(self, name):
        """The session dev made for name, "<key> <name>", or None."""
        return next((s for s in self.sessions() if s[:1] == "d" and s[2:3] == " " and s[3:] == name), None)

    def has_session(self, name):
        return self.full(name) is not None

    def ls(self, *flags, **kwargs):
        """dev wt ls as {worktree: {key, worktree, branch, age, [size, .dev,] state}}, read by the header's columns."""
        out = self.dev("wt", "ls", *flags, **kwargs).split("\n\n")[0]
        head, *lines = [line for line in out.splitlines() if not line.startswith("dev: ")]
        titles = [title for title in ("KEY", "WORKTREE", "BRANCH", "AGE", "SIZE", ".DEV", "STATE") if title in head]
        starts = [head.index(title) for title in titles]
        rows = {}
        for line in lines:
            cells = [line[a:b].strip() for a, b in zip(starts, starts[1:] + [None])]
            rows[cells[1]] = dict(zip((t.lower() for t in titles), cells))
        return rows

    def half_made(self, where=None):
        """A worktree as git leaves it for an instant while it adds one, on which git worktree list fails; its folder."""
        half = (where or self.main) / ".git/worktrees/half"
        half.mkdir(parents=True)
        (half / "gitdir").write_text(f"{self.root}/half/.git\n")
        (half / "HEAD").write_text("ref: refs/heads/half\n")
        (half / "commondir").touch()
        return half

    def branch_exists(self, name):
        return self.git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False).returncode == 0

    def wait_for(self, predicate, what):
        deadline = time.monotonic() + 15
        while not predicate():
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {what}")
            time.sleep(0.1)

    def add_submodule(self):
        """libs/sub in origin's main, pinned to a commit that only the tag t2 reaches."""
        self.sh("git", "init", "-q", "--bare", "sub.git")
        self.sh("git", "clone", "-q", "sub.git", "subseed")
        self.commit("subseed", "c1")
        self.sh("git", "-C", "subseed", "push", "-q", "origin", "main")
        self.sh("git", "-C", "subseed", "switch", "-q", "-c", "side")
        self.commit("subseed", "c2")
        self.sh("git", "-C", "subseed", "tag", "t2")
        self.sh("git", "-C", "subseed", "push", "-q", "origin", "t2")
        self.sh("git", "-C", "seed", "submodule", "add", "-q", str(self.root / "sub.git"), "libs/sub")
        self.sh("git", "-C", "seed/libs/sub", "checkout", "-q", "t2")
        self.sh("git", "-C", "seed", "add", "-A")
        self.sh("git", "-C", "seed", "commit", "-q", "-m", "add libs/sub")
        self.sh("git", "-C", "seed", "push", "-q", "origin", "main")
        self.git("pull", "-q")

    def attach(self, name):
        """A tmux client on a pseudo-terminal, attached to the session name; the function that types text in it."""
        pid, fd = pty.fork()
        if pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
                os.execve(shutil.which("tmux", path=self.env["PATH"]),
                          ["tmux", "attach-session", "-t", f"={self.full(name)}"], self.env)
            finally:
                os._exit(1)

        def drain():
            try:
                while os.read(fd, 4096):
                    pass
            except OSError:
                pass

        threading.Thread(target=drain, daemon=True).start()

        def close():
            self.sh("tmux", "kill-server", check=False)
            os.waitpid(pid, 0)
            os.close(fd)

        self.addCleanup(close)
        self.wait_for(lambda: self.client_session() == name, f"a client on {name}")
        return lambda text: os.write(fd, text.encode())

    def client_session(self):
        """The client's session, without the key dev puts in front."""
        name = self.sh("tmux", "list-clients", "-F", "#{client_session}", check=False).stdout.strip()
        return name[3:] if name[:1] == "d" and name[2:3] == " " else name

    def inside_tmux(self):
        """The environment of a command run in tmux, as the client's shell would have it."""
        socket = self.sh("tmux", "display-message", "-p", "#{socket_path}").stdout.strip()
        return {"TMUX": f"{socket},1,0"}

    def named_sleeper(self, path):
        """A sleeping executable whose process name is the agent name under test."""
        if sys.platform == "darwin":
            # macOS can kill a renamed copy of its system sleep before the test can observe it.
            self.sh("/usr/bin/cc", "-x", "c", "-", "-o", str(path), given="""#include <stdlib.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    sleep(atoi(argv[1]));
    return 0;
}
""")
        else:
            shutil.copy(shutil.which("sleep"), path)

    def type_in_new_window(self, name, command, cwd=None):
        """Type command at the shell of a new window of session name; wait until the shell runs it.

        Returns the shell's pid. Typed rather than given to new-window, so the
        command is a child of an interactive shell, whatever SHELL is. Waits for
        a child whose command line has the command's first word, not just any:
        a login shell's start-up runs commands of its own, as sh does id -u for
        /etc/profile. The command line, pgrep -f, rather than the process name,
        which for a script can be its interpreter's.
        """
        pane, pid = self.sh("tmux", "new-window", "-d", "-P", "-F", "#{pane_id} #{pane_pid}",
                            "-t", f"={self.full(name)}:", *(["-c", str(cwd)] if cwd else [])).stdout.split()
        self.sh("tmux", "send-keys", "-t", pane, command, "Enter")
        word = re.escape(os.path.basename(command.split()[0]))
        self.wait_for(lambda: self.sh("pgrep", "-P", pid, "-f", word, check=False).returncode == 0, command)
        return pid

    def pane_of(self, name):
        return self.sh("tmux", "list-panes", "-t", f"={self.full(name)}", "-F", "#{pane_id}").stdout.split()[0]

    SSH = {"SSH_CONNECTION": "192.0.2.10 41000 198.51.100.23 22"}

    def base(self):
        return f"http://198.51.100.23:{self.port}"

    def shared(self, wt):
        """The lines of wt's .dev/share/log.jsonl."""
        return [json.loads(line) for line in (wt / ".dev/share/log.jsonl").read_text().splitlines()]

    def terminal(self, path, **headers):
        """(status line, socket) of a WebSocket asked for at path, as a browser does; its frames come unread."""
        conn = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(conn.close)
        lines = {"Host": f"127.0.0.1:{self.port}", "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
                 "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", **{k.replace("_", "-"): v for k, v in headers.items()}}
        conn.sendall(f"GET {path} HTTP/1.1\r\n{''.join(f'{k}: {v}' + chr(13) + chr(10) for k, v in lines.items())}\r\n".encode())
        said = b""
        while b"\r\n\r\n" not in said:
            data = conn.recv(1)
            if not data:
                break
            said += data
        return said.decode(), conn

    def request(self, method, path, headers=None, body=None):
        """(status, headers, body) of a request to the share server."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    # Agents in hc terminals (dev __agent), against a real herdr-core and a stand-in claude.

    def agent_setup(self):
        """herdr-core on PATH, and one of each agent as FAKE_AGENT has them."""
        hc = os.environ.get("DEV_TEST_HERDR_CORE") or shutil.which("herdr-core")
        if not hc:
            self.skipTest("needs herdr-core (DEV_TEST_HERDR_CORE or on PATH)")
        (self.root / "bin/herdr-core").symlink_to(hc)
        for kind in ("claude", "codex", "agy", "opencode", "grok"):
            fake = self.root / "bin" / kind
            fake.write_text(FAKE_AGENT)
            fake.chmod(0o755)
        self.addCleanup(self.sh, "herdr-core", "server", "stop", env=self.hc_env(), check=False)

    def hc_env(self):
        state = self.home / ".local/state/dev-cli/hc"
        return {"HC_SOCKET": str(state / "core.sock"), "HC_SESSION": "dev-cli", "XDG_RUNTIME_DIR": str(state / "run")}

    def hc_live(self):
        """dev's hc server's live terminals, [] while none runs."""
        return [t for t in self.hc_said("terminal.list").get("terminals", []) if t["state"] == "live"]

    def hc_said(self, method):
        """What dev's hc server answers to method, {} while none runs; asked over its socket, which starts none."""
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                conn.settimeout(5)
                conn.connect(self.hc_env()["HC_SOCKET"])
                conn.sendall(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}).encode() + b"\n")
                with conn.makefile() as stream:
                    for line in stream:
                        message = json.loads(line)
                        if message.get("id") == 1:
                            return message["result"]
        except OSError:
            pass
        return {}

    def started_by(self, ref, other):
        """Have dev's hc server say of the agent ref what it says of one that the agent other started."""
        own = next(t["labels"]["dev.id"] for t in self.hc_live() if t["name"] == other)
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(5)
            conn.connect(self.hc_env()["HC_SOCKET"])
            params = {"terminal": ref, "labels": {"dev.by": json.dumps({"id": own, "call": "x"})}}
            conn.sendall(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "terminal.label", "params": params}).encode() + b"\n")
            self.assertIn("result", json.loads(conn.makefile().readline()))

    def silence_hc(self):
        """Have dev's hc server run and give no answer, until the test ends."""
        # The server and what holds its terminals, as it has them: its command line does not tell whose it is.
        status = self.hc_said("server.status")
        serves = [str(one["pid"]) for one in (status, *status["holders"])]
        self.sh("kill", "-STOP", *serves)
        self.addCleanup(self.sh, "kill", "-CONT", *serves, check=False)  # Before it is told to stop.

    def start_agent(self, target, prefix="", kind="claude"):
        """Type dev __agent <kind> into the tmux pane target, as the shell function does, and wait for it; its name."""
        before = {t["name"] for t in self.hc_live()}
        fresh = lambda: [t["name"] for t in self.hc_live() if t["name"] not in before and (t.get("status") or {}).get("state") == "idle"]
        # A pane's login shell sets its own PATH: the test's bin, with claude and herdr-core, goes first again.
        line = f"export PATH={self.root / 'bin'}:$PATH; {prefix}{sys.executable} {self.program} __agent {kind}"
        self.sh("tmux", "send-keys", "-t", target, line, "Enter")
        try:
            self.wait_for(fresh, "the agent to report idle")
        except AssertionError:
            screen = self.sh("tmux", "capture-pane", "-p", "-t", target, check=False).stdout.strip()
            self.fail(f"the agent did not report idle; hc has {self.hc_live()}; the pane shows:\n{screen}")
        return fresh()[0]

    def archives(self, name="feat"):
        folder = self.home / ".local/share/dev-cli/archive/proj" / name
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def write(self, path, *entries):
        """A file under the home, entries its JSON lines."""
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
        return path
