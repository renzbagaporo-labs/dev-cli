"""The yes to whether an agent is to trust the folder of its worktree, which dev agent start gives for the one it opens: who asks for an
agent there means it to run. It is for that folder alone, and for nothing else an agent asks: not about the repository's own MCP
servers and hooks, not to sign in, and not for a permission."""

import contextlib
import json
import os
import stat
import sys
import time
from pathlib import Path

from common.names import claude_home
from common.runtime import run

KEY = "hasTrustDialogAccepted"


def trusting(kind, real, path, main):
    """What the agent of this kind, the program real, is to be started with besides to trust the worktree at path, one of the
    checkout main's. Claude Code has no option for that, so its own file gets an entry; but none for the main checkout, which it
    takes for the whole repository: there it asks."""
    path = os.path.realpath(path)
    if kind == "codex":  # As a table, since a path in a dotted key is cut at each dot of it.
        return ["-c", f'projects={{{json.dumps(path, ensure_ascii=False)}={{trust_level="trusted"}}}}']
    if kind == "agy":
        said = run(real, "--help", check=False, timeout=20)
        return ["--settings", json.dumps({"trustedWorkspaces": [path]})] if "--settings" in said.stdout + said.stderr else []
    if kind == "claude" and path != os.path.realpath(main):
        def add(projects):
            if projects.get(os.path.realpath(main), {}).get(KEY) is not True:
                projects.setdefault(path, {})[KEY] = True

        change(add)
    return []


def moved(old, new=""):
    """Have Claude Code's yes for the worktree that was at old be for the one at new, or go without one: another worktree that is
    made there is not to be trusted for it. What else Claude Code has of the folder stays. Says so when it cannot."""
    old, file = os.path.realpath(old), claude_file()
    try:
        if json.dumps(old, ensure_ascii=False).encode() not in file.read_bytes():
            return
    except OSError:
        return

    def move(projects):
        if projects.get(old, {}).get(KEY) is True:
            del projects[old][KEY]
            if not projects[old]:
                del projects[old]
            if new:
                projects.setdefault(os.path.realpath(new), {})[KEY] = True

    if not change(move):
        print(f"dev: Claude Code may trust the folder {old} still, as {file} could not be changed; that is {KEY} there, under projects",
              file=sys.stderr)


def claude_file():
    """The file Claude Code keeps its projects in."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"


def change(edit):
    """Have edit change the projects in claude_file, and nothing else of it; whether they are as edit has them. Running ones
    write that too, each time under the lock beside it, after reading it anew, and by putting another file in its place: so does
    this. A file that is not there, or not as it is known, or whose lock is not free soon, stays as it is."""
    file = claude_file()
    if (claude_home() / ".config.json").exists():  # Which it uses instead, of a version long ago.
        return False
    with contextlib.suppress(OSError, ValueError, AttributeError, TypeError, RecursionError), lock(Path(f"{file}.lock")) as held:
        target = Path(os.path.realpath(file))
        was = os.stat(target)
        text = target.read_bytes().decode()
        entry = json.loads(text)
        projects = entry.setdefault("projects", {})
        before = json.dumps(projects)
        edit(projects)
        if json.dumps(projects) == before:
            return True
        if not stat.S_ISREG(was.st_mode) or was.st_uid != os.geteuid() or was.st_nlink != 1:
            return False
        new = target.with_name(f"{target.name}.dev-{os.getpid()}")
        try:
            with open(new, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
                out.write(json.dumps(entry, ensure_ascii=False, indent=2 if text.startswith("{\n") else None) + "\n" * text.endswith("\n"))
                out.flush()
                os.fchmod(out.fileno(), stat.S_IMODE(was.st_mode))
                os.fsync(out.fileno())
            now = os.stat(target)
            if (now.st_ino, now.st_mtime_ns, now.st_size) == (was.st_ino, was.st_mtime_ns, was.st_size) and held():
                os.replace(new, target)
                return True
        finally:
            new.unlink(missing_ok=True)
    return False


@contextlib.contextmanager
def lock(folder):
    """Claude Code's lock, a folder that whoever holds the lock has made, for the with block; OSError when it is not free within
    some seconds. Gives what tells whether it is surely still held: one of ten seconds ago is taken for that of a dead process."""
    until = time.monotonic() + 3
    while True:
        try:
            folder.mkdir()
            break
        except FileExistsError:
            if time.monotonic() > until:
                raise
            time.sleep(0.05)
    begun = time.monotonic()
    try:
        yield lambda: time.monotonic() - begun < 5
    finally:
        if time.monotonic() - begun < 5:  # Else it may be another's by now, and this one's goes the same way.
            folder.rmdir()
