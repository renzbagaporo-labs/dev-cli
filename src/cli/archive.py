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

from common.agents import RESUMED, again
from common.conversations import options_known
from common.names import claude_home, codex_home, codex_meta
from common.renames import FILE, conversations, write_notes
from common.repositories import repo
from common.runtime import ARCHIVE, DATA, Fail, say

BRANCH = ".branch"  # The file of an archive that has the branch it is of.
BESIDE = ".branch-of-dev"  # That in one that has a .branch of yours.


def new_archive(saved):
    """A folder name in saved, the folder of one worktree name's archives, that no archive has: the time
    now, then -2, -3 for a second dev wt rm in the same second."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in itertools.count(1):
        candidate = saved / (stamp if n == 1 else f"{stamp}-{n}")
        if not os.path.lexists(candidate) and not os.path.lexists(candidate.with_name(f"{candidate.name}-sessions")):
            return candidate


def branch_file(archive):
    """The file in which the archive has its branch, None without one."""
    return next((file for name in (BESIDE, BRANCH) if (file := archive / name).is_file() and not file.is_symlink()), None)


def note_branch(archive, branch, moved=False):
    """Have the archive, a folder, say of which branch it is, as several share the name of a folder; "" for one of whoever has that
    name, as of a worktree in which another branch was checked out. moved says that it was a .dev/ until now, in which a .branch
    is yours."""
    with contextlib.suppress(OSError):  # Without it, it is given to whoever has the name.
        if not moved and (file := branch_file(archive)):
            file.write_text(branch)
        elif archive.is_dir():
            with open(next(archive / name for name in (BRANCH, BESIDE) if not os.path.lexists(archive / name)), "x") as file:
                file.write(branch)


def branch_of(archive):
    """The branch the archive is of, as note_branch has it; None where nothing says."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        return file.read_text() if (file := branch_file(archive)) else None


def latest_archive(saved, branch):
    """The newest archive of the branch in saved, the folder of one worktree name's archives, else of those that do not say of
    which branch they are, or None."""
    return max((p for p in saved.iterdir() if p.is_dir() and branch_of(p) in (branch, "", None)),
               key=lambda p: (bool(branch) and branch_of(p) == branch, p), default=None) if saved.is_dir() else None


def set_up_dev(main, path, branch):
    dev, saved = path / ".dev", ARCHIVE / repo(main) / path.name
    if latest := latest_archive(saved, branch):
        unnamed = not branch_of(latest)
        shutil.move(str(latest), dev)
        if file := branch_file(dev):
            file.unlink()
        say(f"restored .dev/ from {latest}" + (", which does not say of which branch it is" if unnamed else ""))
        with contextlib.suppress(OSError):
            if count := sum("  " in line and not line.startswith("#") for line in (dev / "sessions/index.txt").read_text(errors="replace").splitlines()):
                say(f"{count} conversation{'s' * (count != 1)} of before: .dev/sessions/index.txt has the command that goes on with each")
    elif other := max((p for p in saved.iterdir() if p.is_dir()), default=None) if saved.is_dir() else None:
        say(f"{other} is the archive of {branch_of(other)}, whose worktree had the same folder name; it stays there")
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
# copy of each store database, made once per dev wt rm in DATA, on disk, rather than a RAM-backed /tmp.
SNAPSHOTS = {}


def snapshot(db):
    """A copy of the store database db, as <tmp>/<its folder's name>/<its name>."""
    if db not in SNAPSHOTS:
        DATA.mkdir(parents=True, exist_ok=True)
        # A dev wt rm killed while it ran left its copies behind.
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


class Whose:
    """Which sessions are the worktree's at path: those run in it or in a folder in it, but for another worktree's, and those
    dev wt rename noted as its own."""

    def __init__(self, main, path):
        # git names the worktree by the path it was given; an agent records the one getcwd() returns.
        self.paths = list(dict.fromkeys([str(path), os.path.realpath(path)]))
        self.own, self.folders, self.others = conversations(main, path)

    def has(self, session, cwd):
        return session in self.own or session not in self.others and under(cwd, self.paths)

    def now(self, cwd):
        """The folder cwd by the name it has since dev wt rename."""
        had = next((had for had in self.folders if under(cwd, [had])), None)
        return self.paths[0] + cwd[len(had):] if had and not under(cwd, self.paths) else cwd

    def there(self, cwd, command):
        """command, run from cwd when that is a folder in the worktree: Claude Code and Grok look a
        session up by the folder they run in."""
        cwd = self.now(cwd)
        if not under(cwd, self.paths) or cwd in self.paths:
            return command
        return f"cd {shlex.quote(cwd)} && {command}"


def claude_sessions(whose):
    # Claude Code keeps a folder per directory, its path with every other character than a letter
    # or digit made -, and in it <id>.jsonl per session, beside an <id>/ holding its subagents' logs.
    # Several paths make one name, feat.1 and feat-1 alike, and a folder in the worktree makes the
    # name and more, so the cwd the transcript records decides; a transcript recording none counts
    # only in the folder named for the worktree itself.
    projects = claude_home() / "projects"
    names = {re.sub(r"[^A-Za-z0-9]", "-", p) for p in whose.paths}
    # A name longer than 200 characters Claude Code cuts there and ends with a hash of the path.
    starts = {f"{n}-" for n in names} | {n[:200] for n in names if len(n) > 200}
    for folder in sorted(projects.iterdir()) if projects.is_dir() else []:
        near = folder.name in names or any(folder.name.startswith(start) for start in starts)
        if not near and not whose.own:
            continue
        for log in sorted(folder.glob("*.jsonl")):
            if not near and log.stem not in whose.own:
                continue
            try:
                cwd = first_cwd(log)
                when = log.stat().st_mtime
            except OSError:
                continue
            if whose.has(log.stem, cwd or (whose.paths[0] if folder.name in names else None)):
                yield {"cli": "claude", "id": log.stem, "copy": [log, folder / log.stem],
                       "resume": whose.there(cwd, f"claude --resume {log.stem}"), "when": when}


def codex_sessions(whose):
    # Codex files sessions by date; the first line of each names the folder it ran in and whether it is one of yours.
    codex = codex_home()
    for log in sorted(itertools.chain((codex / "sessions").glob("*/*/*/rollout-*.jsonl"),
                                      (codex / "archived_sessions").glob("rollout-*.jsonl"))):
        meta = codex_meta(log)
        try:
            when = log.stat().st_mtime
        except OSError:
            continue
        cwd, sid = meta.get("cwd"), meta.get("id")
        if isinstance(sid, str) and whose.has(sid, cwd):
            # Of a session from before dev wt rename it would ask which folder, with the one that is gone first.
            where = f"-C {shlex.quote(whose.now(cwd))} " if sid in whose.own and isinstance(cwd, str) else ""
            yield {"cli": "codex", "id": sid, "copy": [log], "resume": None if meta["sub"] else f"codex resume {where}{sid}",
                   "when": when}


def grok_sessions(whose):
    # Grok keeps a folder per directory, its path URL-encoded, holding a folder per session with its
    # subagents' sessions inside.
    root = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok") / "sessions"
    for folder in sorted(root.iterdir() if root.is_dir() else []):
        cwd = unquote(folder.name)
        if folder.is_dir() and (whose.own or under(cwd, whose.paths)):
            for one in sorted(f for f in folder.iterdir() if f.is_dir() and whose.has(f.name, cwd)):
                try:
                    when = one.stat().st_mtime
                except OSError:
                    continue
                yield {"cli": "grok", "id": one.name, "copy": [one], "resume": whose.there(cwd, f"grok --resume {one.name}"),
                       "when": when}


def agy_sessions(whose):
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
        if any(whose.has(cid, f) for f in folders):
            try:
                when = max(f.stat().st_mtime for f in (db, agy / "brain" / cid) if f.exists())
            except (OSError, ValueError):
                continue
            yield {"cli": "agy", "id": cid, "copy": [db, agy / "annotations" / f"{cid}.pbtxt", agy / "brain" / cid],
                   "resume": None if parent else f"agy --conversation {cid}", "when": when}


def opencode_sessions(whose):
    # opencode keeps every session in one database, so each is kept as its export, which opencode
    # makes from the copy dev reads, its data and state folders there and no plugins loaded.
    db = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode/opencode.db"
    for sid, parent, directory, updated in read_db(db, "SELECT id, parent_id, directory, time_updated FROM session"):
        if isinstance(sid, str) and re.fullmatch(r"[\w-]+", sid) and whose.has(sid, directory):
            when = updated / 1000 if isinstance(updated, (int, float)) else time.time()
            home = snapshot(db).parent.parent
            # It goes on with a session only in the folder it has for it, which an import makes the one it runs in.
            moved = whose.now(directory) != directory
            resume = f"opencode import .dev/sessions/opencode/{sid}.json && opencode -s {sid}" if moved else f"opencode -s {sid}"
            yield {"cli": "opencode", "export": ["opencode", "export", "--pure", sid], "id": sid,
                   "env": {"XDG_DATA_HOME": str(home), "XDG_STATE_HOME": str(home / "state")},
                   "resume": None if parent else resume, "when": when}


def with_options(one, known):
    """The command that goes on with the session one, as agent_sessions has it, with the options its agent was started with, where
    known, {a session: those}, has them."""
    kind = one["cli"]
    if one["resume"] and kind in RESUMED and (args := known.get(one["id"])):
        with contextlib.suppress(Fail):  # One that dev does not know.
            given, folder = again(kind, args, one["id"], "")
            options = given[len(RESUMED[kind](one["id"], folder)):]
            if options and len(shlex.join(options).splitlines()) == 1:  # index.txt has a line for each.
                return f"{one['resume']} {shlex.join(options)}"
    return one["resume"]


def agent_sessions(main, path):
    """Each claude, codex, grok, agy and opencode session of the worktree of main at path, as Whose has it.

    A dict per session: cli; id; copy, the files and folders to copy; export, a command printing the
    session to keep in <id>.json; resume, the command resuming it, None for a subagent's; when.
    A store that cannot be read is skipped with a warning.
    """
    whose, found = Whose(main, path), []
    for reader in (claude_sessions, codex_sessions, grok_sessions, agy_sessions, opencode_sessions):
        try:
            found.extend(reader(whose))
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


def archive_sessions(main, path, target):
    """Copy the agent sessions of the worktree of main at path to target/sessions/.

    Return the lines of its index.txt, oldest first, and how many sessions with a resume command
    this run copied. A file that fails to copy is left out with a warning; the rest of its session
    is still copied.
    """
    try:
        return copy_sessions(main, path, target)
    finally:
        drop_snapshots()


def copy_sessions(main, path, target):
    found = sorted(agent_sessions(main, path), key=lambda one: one["when"])
    own, folders, _ = conversations(main, path)
    if not found and not own:
        return [], 0
    # All exports together get five minutes, so a hung opencode holds dev wt rm up that long at most.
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
    # What dev wt rename noted goes with them, for the worktree dev wt open <branch> restores and against one with the old name.
    if own:
        write_notes(sessions / FILE, {"conversations": sorted(own), "folders": folders})
    copied = {}  # Of a session kept in two places the later one, as its copy.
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
            copied[found_one["cli"], found_one["id"]] = found_one
    if not copied:
        return [], 0
    copied = copied.values()
    index = sessions / "index.txt"
    # A .dev/ restored from the archive brings the sessions archived before; they stay listed.
    lines = [line for line in (index.read_text(encoding="utf-8", errors="replace").splitlines() if index.is_file() else [])
             if "  " in line and not line.startswith("#")]
    known = options_known(path)
    for one in copied:
        had = next((line for line in lines if re.search(rf" {re.escape(one['id'])}( |$)", line)), "")
        lines = [line for line in lines if line != had]
        if resume := with_options(one, known):
            before = had.partition("  ")[2]  # With options that nothing else has any more.
            lines.append(f"{stamp(one['when'])}  {before if before.startswith(f'{resume} ') else resume}")
    lines.sort()
    try:
        index.write_text(
            f"# Agent sessions run in {path}; run a command there to resume one. Each CLI resumes from its\n"
            f"# own store: to resume one it has since deleted, copy the session back from beside this file,\n"
            f"# or for opencode, opencode import opencode/<id>.json. Subagents' sessions are kept, not listed.\n"
            + "".join(f"{line}\n" for line in lines), encoding="utf-8")
    except OSError as error:
        print(f"dev: warning: the sessions are copied, but {index} is not written: {error}", file=sys.stderr)
    return lines, sum(bool(f["resume"]) for f in copied)
