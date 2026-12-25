"""The archive of a worktree's .dev/, with the agent sessions run in the worktree, and restoring it."""

import contextlib
import itertools
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from common.repositories import repo
from common.runtime import ARCHIVE, DATA

def new_archive(saved):
    """A folder name in saved, the folder of one worktree name's archives, that no archive has: the time
    now, then -2, -3 for a second dev rm in the same second."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in itertools.count(1):
        candidate = saved / (stamp if n == 1 else f"{stamp}-{n}")
        if not os.path.lexists(candidate) and not os.path.lexists(candidate.with_name(f"{candidate.name}-sessions")):
            return candidate


def latest_archive(saved):
    """The newest archive in saved, the folder of one worktree name's archives, or None."""
    return max((p for p in saved.iterdir() if p.is_dir()), default=None) if saved.is_dir() else None


def set_up_dev(main, path):
    dev = path / ".dev"
    latest = latest_archive(ARCHIVE / repo(main) / path.name)
    if latest:
        shutil.move(str(latest), dev)
        print(f"dev: restored .dev/ from {latest}", file=sys.stderr)
    # An archive holds what .dev/ held, or only sessions/ when the worktree had no .dev/.
    for name in ("notes", "resources", "outputs", "tmp"):
        if not os.path.lexists(dev / name):
            (dev / name).mkdir(parents=True)
    if not os.path.lexists(dev / ".gitignore"):
        with os.fdopen(os.open(dev / ".gitignore", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "w") as ignore:
            ignore.write("outputs/\ntmp/\nshare/\nsessions/\n")
    ignore_sessions(dev)


def ignore_sessions(dev):
    """Add sessions/ to dev/.gitignore, so a nested .dev repo does not take in the transcripts."""
    ignore = dev / ".gitignore"
    try:
        if ignore.is_file() and not ignore.is_symlink():  # Never written through: it may be any file.
            text = ignore.read_text(errors="replace")
            if "sessions/" not in text.splitlines():
                ignore.write_text(text + ("" if text.endswith("\n") or not text else "\n") + "sessions/\n")
    except OSError as error:
        print(f"dev: warning: could not add sessions/ to {ignore}: {error}", file=sys.stderr)


def under(cwd, paths):
    """Whether the folder cwd, a string from an agent's store, is one of paths or in one."""
    return isinstance(cwd, str) and any(cwd == str(p) or cwd.startswith(f"{p}/") for p in paths)


def db_files(db):
    """The files of the SQLite database db that exist: it and its write-ahead log. The shared memory
    file is left out; SQLite makes it again."""
    return [f for f in (db, db.with_name(f"{db.name}-wal")) if f.is_file()]


# SQLite, and opencode export, write beside a database they open, even read-only, so dev reads a
# copy of each store database, made once per dev rm in DATA, on disk, rather than a RAM-backed /tmp.
SNAPSHOTS = {}


def snapshot(db):
    """A copy of the store database db, as <tmp>/<its folder's name>/<its name>."""
    if db not in SNAPSHOTS:
        DATA.mkdir(parents=True, exist_ok=True)
        # A dev rm killed while it ran left its copies behind.
        for stale in DATA.glob(".db-*"):
            try:
                if time.time() - stale.stat().st_mtime > 3600:
                    shutil.rmtree(stale, ignore_errors=True)
            except OSError:
                pass
        size = sum(f.stat().st_size for f in db_files(db))
        if shutil.disk_usage(DATA).free < 2 * size:
            raise OSError(f"{size >> 20} MB to copy, too little free space in {DATA}")
        copy = Path(tempfile.mkdtemp(prefix=".db-", dir=DATA)) / db.parent.name / db.name
        SNAPSHOTS[db] = copy
        copy.parent.mkdir()
        for f in db_files(db):
            shutil.copy2(f, copy.parent)
    return SNAPSHOTS[db]


def drop_snapshots():
    for copy in SNAPSHOTS.values():
        shutil.rmtree(copy.parent.parent, ignore_errors=True)
    SNAPSHOTS.clear()


def read_db(db, query, *args):
    """The rows of a query on a copy of the SQLite database db; [] when it is missing, with a warning
    when it cannot be read."""
    if not db.is_file():
        return []
    try:
        with contextlib.closing(sqlite3.connect(snapshot(db))) as conn:
            return conn.execute(query, args).fetchall()
    except (OSError, sqlite3.Error) as error:
        print(f"dev: warning: could not read {db}: {error}", file=sys.stderr)
        return []


def first_cwd(log, lines=200):
    """The first cwd a Claude Code transcript records, or None."""
    with log.open(errors="replace") as file:
        for line in itertools.islice(file, lines):
            try:
                cwd = json.loads(line).get("cwd")
            except (ValueError, AttributeError):
                continue
            if isinstance(cwd, str):
                return cwd
    return None


def in_folder(cwd, paths, command):
    """command, run from cwd when that is a folder in the worktree: Claude Code and Grok look a
    session up by the folder they run in."""
    if not cwd or cwd in paths:
        return command
    return f"cd {shlex.quote(cwd)} && {command}"


def claude_sessions(paths):
    # Claude Code keeps a folder per directory, its path with every other character than a letter
    # or digit made -, and in it <id>.jsonl per session, beside an <id>/ holding its subagents' logs.
    # Several paths make one name, feat.1 and feat-1 alike, and a folder in the worktree makes the
    # name and more, so the cwd the transcript records decides; a transcript recording none counts
    # only in the folder named for the worktree itself.
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    names = {re.sub(r"[^A-Za-z0-9]", "-", str(p)) for p in paths}
    # A name longer than 200 characters Claude Code cuts there and ends with a hash of the path.
    starts = {f"{n}-" for n in names} | {n[:200] for n in names if len(n) > 200}
    folders = [f for f in (sorted(projects.iterdir()) if projects.is_dir() else [])
               if f.name in names or any(f.name.startswith(start) for start in starts)]
    for folder in folders:
        for log in sorted(folder.glob("*.jsonl")):
            try:
                cwd = first_cwd(log)
                when = log.stat().st_mtime
            except OSError:
                continue
            if under(cwd, paths) if cwd else folder.name in names:
                yield {"cli": "claude", "copy": [log, folder / log.stem],
                       "resume": in_folder(cwd, paths, f"claude --resume {log.stem}"), "when": when}


def codex_sessions(paths):
    # Codex files sessions by date; the first line of each names the folder it ran in and, for a
    # subagent's, the session that started it.
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for log in sorted(itertools.chain((codex / "sessions").glob("*/*/*/rollout-*.jsonl"),
                                      (codex / "archived_sessions").glob("rollout-*.jsonl"))):
        try:
            with log.open(errors="replace") as file:
                meta = json.loads(file.readline()).get("payload")
            when = log.stat().st_mtime
        except (OSError, ValueError, AttributeError):
            continue
        if not isinstance(meta, dict) or not under(meta.get("cwd"), paths) or not isinstance(meta.get("id"), str):
            continue
        source = meta.get("source")
        sub = (isinstance(source, dict) and "subagent" in source) or meta.get("parent_thread_id") not in (None, "", meta["id"])
        yield {"cli": "codex", "copy": [log], "resume": None if sub else f"codex resume {meta['id']}",
               "when": when}


def grok_sessions(paths):
    # Grok keeps a folder per directory, its path URL-encoded, holding a folder per session with its
    # subagents' sessions inside.
    root = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok") / "sessions"
    for folder in sorted(root.iterdir() if root.is_dir() else []):
        cwd = unquote(folder.name)
        if folder.is_dir() and under(cwd, paths):
            for one in sorted(f for f in folder.iterdir() if f.is_dir()):
                try:
                    when = one.stat().st_mtime
                except OSError:
                    continue
                yield {"cli": "grok", "copy": [one], "resume": in_folder(cwd, paths, f"grok --resume {one.name}"),
                       "when": when}


def agy_sessions(paths):
    # agy lists its conversations, each with the folders it worked in, in one database, and keeps
    # each in its own database, notes and folder.
    agy = Path.home() / ".gemini/antigravity-cli"
    for cid, uris, parent in read_db(agy / "conversation_summaries.db", "SELECT conversation_id, workspace_uris, "
                                     "parent_conversation_id FROM conversation_summaries"):
        if not isinstance(cid, str) or not re.fullmatch(r"[\w-]+", cid):
            continue
        try:
            folders = [unquote(urlsplit(uri).path) for uri in json.loads(uris)
                       if isinstance(uri, str) and uri.startswith("file://")]
        except (TypeError, ValueError):
            continue
        db = agy / "conversations" / f"{cid}.db"
        if any(under(f, paths) for f in folders):
            try:
                when = max(f.stat().st_mtime for f in (db, agy / "brain" / cid) if f.exists())
            except (OSError, ValueError):
                continue
            yield {"cli": "agy", "copy": [db, agy / "annotations" / f"{cid}.pbtxt", agy / "brain" / cid],
                   "resume": None if parent else f"agy --conversation {cid}", "when": when}


def opencode_sessions(paths):
    # opencode keeps every session in one database, so each is kept as its export, which opencode
    # makes from the copy dev reads, its data and state folders there and no plugins loaded.
    db = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode/opencode.db"
    for sid, parent, directory, updated in read_db(db, "SELECT id, parent_id, directory, time_updated FROM session"):
        if isinstance(sid, str) and re.fullmatch(r"[\w-]+", sid) and under(directory, paths):
            when = updated / 1000 if isinstance(updated, (int, float)) else time.time()
            home = snapshot(db).parent.parent
            yield {"cli": "opencode", "export": ["opencode", "export", "--pure", sid], "id": sid,
                   "env": {"XDG_DATA_HOME": str(home), "XDG_STATE_HOME": str(home / "state")},
                   "resume": None if parent else f"opencode -s {sid}", "when": when}


def agent_sessions(path):
    """Each claude, codex, grok, agy and opencode session run in the worktree at path, or in a folder in it.

    A dict per session: cli; copy, the files and folders to copy; export, a command printing the
    session to keep in <id>.json; resume, the command resuming it, None for a subagent's; when.
    A store that cannot be read is skipped with a warning.
    """
    # git names the worktree by the path it was given; an agent records the one getcwd() returns.
    paths = list(dict.fromkeys([str(path), os.path.realpath(path)]))
    found = []
    for reader in (claude_sessions, codex_sessions, grok_sessions, agy_sessions, opencode_sessions):
        try:
            found.extend(reader(paths))
        except Exception as error:
            print(f"dev: warning: could not read the {reader.__name__.split('_')[0]} sessions: {error}",
                  file=sys.stderr)
    return found


def copy_into(source, folder):
    """Copy a file, a folder or a SQLite database with its write-ahead log into folder; whether
    source existed."""
    dest = folder / source.name
    if dest.is_symlink():
        dest.unlink()  # Never written through: it may lead to the store itself.
    if source.is_dir():
        # An earlier archive's copy keeps what the store has since dropped, but a file or link of it
        # copytree would write over goes first, since the store's mode, read-only say, came with it.
        if dest.is_dir() and not dest.is_symlink():
            for d in [dest, *(d for d in dest.rglob("*") if d.is_dir() and not d.is_symlink())]:
                d.chmod(d.stat().st_mode | 0o700)
            for item in source.rglob("*"):
                stale = dest / item.relative_to(source)
                if stale.is_symlink() or (os.path.lexists(stale) and not stale.is_dir()):
                    stale.unlink()
        try:
            shutil.copytree(source, dest, dirs_exist_ok=True, symlinks=True)
        finally:
            # copytree copies what it can before it fails on the rest.
            for item in source.rglob("*"):
                drop_stale_log(item, dest / item.relative_to(source))
    elif source.is_file():
        # A database's files as they are: opening it, even read-only, would write beside it.
        for f in db_files(source) if source.suffix == ".db" else [source]:
            if os.path.lexists(folder / f.name):
                (folder / f.name).unlink()
            shutil.copy2(f, folder / f.name)
        drop_stale_log(source, dest)
    else:
        return False
    return True


def drop_stale_log(source, dest):
    """Remove the write-ahead log and shared memory an earlier archive left beside dest, a copy of
    source, when source has none now: SQLite would replay the old log over the newer database."""
    for suffix in ("-wal", "-shm"):
        stale = dest.with_name(f"{dest.name}{suffix}")
        if not os.path.lexists(source.with_name(f"{source.name}{suffix}")) and os.path.lexists(stale) \
                and not stale.is_dir():
            stale.unlink()


class Stop(OSError):
    """An export failure that every later export of the same command would repeat."""


def export(command, out, env, seconds):
    """Write what command prints to out, failing with what it said."""
    try:
        result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=seconds,
                                env={**os.environ, **env})
    except FileNotFoundError:
        raise Stop(f"{command[0]} is not installed")
    except subprocess.TimeoutExpired:
        raise Stop(f"{' '.join(command)} took over {seconds:.0f} s")
    if result.returncode:
        raise OSError(result.stderr.decode(errors="replace").strip() or f"{' '.join(command)} exited {result.returncode}")
    try:
        json.loads(result.stdout)
    except ValueError:
        raise OSError(f"{' '.join(command)} printed no JSON")
    out.write_bytes(result.stdout)


def stamp(when):
    """when, seconds since the epoch, as the index dates it."""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(when))
    except (OverflowError, OSError, ValueError, TypeError):
        return "????-??-?? ??:??"


def archive_sessions(path, target):
    """Copy the agent sessions run in the worktree at path to target/sessions/.

    Return the lines of its index.txt, oldest first, and how many sessions with a resume command
    this run copied. A file that fails to copy is left out with a warning; the rest of its session
    is still copied.
    """
    try:
        return copy_sessions(path, target)
    finally:
        drop_snapshots()


def copy_sessions(path, target):
    found = agent_sessions(path)
    if not found:
        return [], 0
    # All exports together get five minutes, so a hung opencode holds dev rm up that long at most.
    deadline = time.monotonic() + 300
    stopped = None
    if any("export" in f for f in found):
        print(f"dev: archiving {len(found)} agent session(s); exporting the opencode ones can take a while",
              file=sys.stderr)
    sessions = target / "sessions"
    # Transcripts are as private as the stores they come from.
    sessions.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A .dev/ made before dev archived sessions, which a refusal now may leave in place.
    ignore_sessions(target)
    copied = []
    for found_one in found:
        folder = sessions / found_one["cli"]
        done = False
        for source in found_one.get("copy", []) + ([None] if "export" in found_one else []):
            try:
                folder.mkdir(mode=0o700, exist_ok=True)
                if source is None:
                    if stopped:
                        raise OSError(f"skipped: {stopped}")
                    seconds = min(120, deadline - time.monotonic())
                    if seconds < 1:
                        raise OSError("skipped: the exports took five minutes already")
                    try:
                        export(found_one["export"], folder / f"{found_one['id']}.json", found_one["env"], seconds)
                    except Stop as error:
                        stopped = error
                        raise
                    done = True
                else:
                    done = copy_into(source, folder) or done
            except Exception as error:
                print(f"dev: warning: {found_one['cli']}: could not archive part of a session: {error}",
                      file=sys.stderr)
        if done:
            copied.append(found_one)
    if not copied:
        return [], 0
    index = sessions / "index.txt"
    # A .dev/ restored from the archive brings the sessions archived before; they stay listed.
    kept = {line.split("  ", 1)[1]: line for line in
            (index.read_text(encoding="utf-8", errors="replace").splitlines() if index.is_file() else [])
            if "  " in line and not line.startswith("#")}
    for found_one in copied:
        if found_one["resume"]:
            kept[found_one["resume"]] = f"{stamp(found_one['when'])}  {found_one['resume']}"
    lines = sorted(kept.values())
    try:
        index.write_text(
            f"# Agent sessions run in {path}; run a command there to resume one. Each CLI resumes from its\n"
            f"# own store: to resume one it has since deleted, copy the session back from beside this file,\n"
            f"# or for opencode, opencode import opencode/<id>.json. Subagents' sessions are kept, not listed.\n"
            + "".join(f"{line}\n" for line in lines), encoding="utf-8")
    except OSError as error:
        print(f"dev: warning: the sessions are copied, but {index} is not written: {error}", file=sys.stderr)
    return lines, sum(bool(f["resume"]) for f in copied)
