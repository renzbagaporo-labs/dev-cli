"""What everything in dev stands on: where it keeps its files, running git and tmux, names and locks."""

import contextlib
import fcntl
import json
import math
import os
import re
import signal
import subprocess
import sys
import termios
import threading
from pathlib import Path

# The folder of the release or checkout this dev is in, and dev itself there, which whatever runs dev again runs.
HERE = Path(__file__).resolve().parent.parent
ENTRY = HERE / "dev"
# The reason git keeps with each worktree dev made, by which dev knows it: other words here, and it knows none of those there are.
LOCK = "use dev rm, which archives .dev"
WEB = "web-"  # What the tmux sessions of browsers' terminals are called, before a random part.
BROWSER = "@dev-browser"  # And the option such a one has: you may call one of yours the same.
# XDG base directories, under the dev-cli name so nothing else shares them.
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "dev-cli"
WORKTREES = DATA / "worktrees"
ARCHIVE = DATA / "archive"
# One file per repository name, holding the main checkout that owns it.
NAMES = DATA / "names"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "dev-cli"
HOOKS = CONFIG / "hooks"
# The share server's lock and log.
SHARE = DATA / "share"
# dev-install puts each release in a folder of its own, named for its tag, and links to the installed one's dev.
RELEASES = DATA / "releases"
LINK = Path.home() / ".local/bin/dev"
# What a coding agent sets for the commands it runs to say whose they are and how they reach it, and no setting of yours,
# such as CODEX_HOME or CLAUDE_CODE_USE_BEDROCK: herdr-core's, Claude Code's, Codex's, then the others'.
MARKS = re.compile(r"""
    HC_(TERMINAL_ID|TERMINAL_SOCKET|SCOPE|SOCKET|SESSION)
    |CLAUDECODE|AI_AGENT|CLAUDE_(PID|EFFORT)
    |CLAUDE_CODE_(SESSION_ID|CHILD_SESSION|SESSION_ATTENDED|ENTRYPOINT|EXECPATH|MESSAGING_SOCKET|MESSAGING_TOKEN
        |CHILD_NOTES_DIR|PERSONS_COREDUMP_FILTER|STARTER_READS_FOLDER_SETTINGS)
    |CODEX_(CI|VERSION|TOOL_CALL_ID|SANDBOX|SANDBOX_NETWORK_DISABLED|APPLY_PATCH_PRESERVE_LINE_ENDINGS)
    |(ANTIGRAVITY|CURSOR)_(AGENT|TRAJECTORY_ID|TRACE_ID)|OPENCODE(_PID)?
    |(CODEX|CURSOR|OPENCODE|ANTIGRAVITY)(_\w+)?_(SESSION|THREAD|CONVERSATION)_ID
    """, re.VERBOSE)
SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "tcsh", "csh"}


class Fail(Exception):
    pass


def unmarked():
    """dev's environment without MARKS: for what outlives the command dev runs as, such as a tmux server, in whose
    shells you would else pass for the agent that ran dev."""
    return {name: value for name, value in os.environ.items() if not MARKS.fullmatch(name)}


def run(*command, check=True, timeout=None, env=None):
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout, env=env)
    except FileNotFoundError:
        raise Fail(f"{command[0]} is not installed")
    except subprocess.TimeoutExpired:
        raise Fail(f"{' '.join(command)} gave no answer in {timeout} s")
    if check and result.returncode:
        raise Fail(result.stderr.strip() or f"{' '.join(command)} exited {result.returncode}")
    return result


def processes():
    """{pid: (its parent's, the words of its command line)} of all that run."""
    found = {}
    for line in run("ps", "-A", "-ww", "-o", "pid=,ppid=,command=", check=False).stdout.splitlines():
        pid, parent, *command = line.split(None, 2)
        found[pid] = parent, command[0].split() if command else []
    return found


def commandline(pid):
    """The words of the process's command line. Where only ps tells, as on macOS, one with a space in it is several."""
    with contextlib.suppress(OSError):
        return Path(f"/proc/{pid}/cmdline").read_text(errors="replace").rstrip("\0").split("\0")
    return run("ps", "-ww", "-o", "command=", "-p", str(pid), check=False).stdout.split()


def parents():
    """(pid, the words of its command line) of the processes dev runs under, the nearest first. The first process counts:
    in Codex's sandbox it is Codex's."""
    all_, pid = processes(), str(os.getppid())
    while pid in all_:
        parent, words = all_.pop(pid)
        yield pid, words
        pid = parent


# Every git command names its repository: dev wt rm may delete the directory
# dev was started in, after which git run from there fails.
def git(where, *args, check=True, timeout=None):
    return run("git", "-C", str(where), *args, check=check, timeout=timeout)


def tmux(*args, check=True, env=None):
    return run("tmux", *args, check=check, env=env)


def ident(name):
    """name as a C identifier: every other character _, and _ before a leading digit."""
    name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return f"_{name}" if name[:1].isdigit() else name


def slug(name):
    """name as a tmux session name, which allows no . or :; @ and + stay, as in hello@work."""
    return re.sub(r"[^A-Za-z0-9_@+-]", "-", name)


# git stores a worktree's real path, symlinks resolved.
def same(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def lock_file(name):
    """The file of dev's own lock name, $XDG_DATA_HOME/dev-cli/locks/<name>, made when missing."""
    file = DATA / "locks" / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.touch()
    return file


@contextlib.contextmanager
def held(name, waiting=None):
    """An exclusive lock of dev's own held for the with block; waiting, when given, says what a dev that has to wait for it
    waits for."""
    with open(lock_file(name), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if waiting:
                print(f"dev: waiting for {waiting}", file=sys.stderr)
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def put(file, entry, new=None):
    """Put entry, an object, in file as JSON, readable by you alone, whole or not at all, and on the disk itself before this
    returns. new is the file it is first written to, for one that several write at once."""
    new = new or file.with_name(f"{file.name}.new")
    with open(new, "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
        json.dump(entry, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(new, file)
    folder = os.open(file.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def signals_as_found():
    """Have what this process turns into end by the signals that Python ignores, as a yes in a pipe does."""
    for number in (signal.SIGPIPE, getattr(signal, "SIGXFSZ", None)):
        if number:
            signal.signal(number, signal.SIG_DFL)


def other_release():
    """The installed release's dev when that is not this one, else None; None too when this dev is in no
    release folder, as one run from a checkout."""
    own, installed = (Path(os.path.realpath(path)) for path in (ENTRY, LINK))
    releases = Path(os.path.realpath(RELEASES))
    return installed if own != installed and own.parent.parent == installed.parent.parent == releases else None


def finite(number):
    """A JSON number's float; ValueError for NaN and the infinities, which Python reads and writes and browsers refuse."""
    value = float(number)
    if not math.isfinite(value):
        raise ValueError(number)
    return value


def read_lines(path):
    """objects_in a file, none of one that is not there."""
    try:
        return objects_in(path.read_text(errors="replace"))
    except FileNotFoundError:
        return []


def objects_in(text):
    """The objects of JSON Lines, without the lines that are none."""
    entries = []
    for line in text.splitlines():
        with contextlib.suppress(ValueError, RecursionError):
            entries.append(json.loads(line, parse_constant=finite, parse_float=finite))
    return [entry for entry in entries if isinstance(entry, dict)]


def refuse(text, message):
    if text.strip():
        raise Fail(f"{message}\n{text.strip()}")


def version():
    """The tag of the release this dev is, from the file version beside dev, which a checkout has none of."""
    try:
        return (HERE / "version").read_text().strip()
    except FileNotFoundError:
        return "no release: run from a checkout"


SAID = []  # What say said, for the first pane of the session it is said of.


def say(text):
    """Say what dev did as it made a worktree, here and, once that opens, in the first pane of its session."""
    print(f"dev: {text}", file=sys.stderr)
    SAID.append(f"dev: {text}")


def sane():
    """Have the terminal take what you type line by line and show it so, before you are asked: a tmux that was killed leaves it raw."""
    with contextlib.suppress(OSError, ValueError, termios.error):
        mode = termios.tcgetattr(sys.stdin.fileno())
        mode[0] |= termios.ICRNL | termios.IXON
        mode[1] |= termios.OPOST | termios.ONLCR
        mode[3] |= termios.ICANON | termios.ISIG | termios.ECHO | termios.ECHOE | termios.ECHOK | termios.IEXTEN
        termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, mode)


@contextlib.contextmanager
def patience(what):
    """Say on a terminal what goes on during the with block once that has taken a second."""
    timer = threading.Timer(1, lambda: print(f"dev: {what}; this takes a while here", file=sys.stderr, flush=True))
    timer.daemon = True
    if sys.stderr.isatty():
        timer.start()
    try:
        yield
    finally:
        timer.cancel()
