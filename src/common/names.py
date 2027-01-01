"""What each running agent is about and is called: its session's title and its names."""

import contextlib
import functools
import itertools
import json
import os
import re
import socket
import sqlite3
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

from common.agents import (
    AGENTS, LASTING, NAMED, TIME, attach, by_of, hc_agents, headless, named, options_of, record,
)
from common.blocked import state_of
from common.runtime import Fail, commandline, processes, read_lines, refuse, run, slug, tmux
from common.sessions import ancestors, busy_lines, dev_sessions, is_dev_session, keyed

# An agent's names, and what else its terminal title says besides the task, when a part of the title is only that.
KINDS = {"claude": "claude|claude code", "codex": "codex|openai codex", "agy": "agy|antigravity", "grok": "grok|grok build",
         "opencode": "opencode|oc", "cursor": "cursor|cursor agent|agent"}
NO_TASK = "|".join(KINDS.values()) + "|ready|idle|working|thinking|running|waiting|starting|resume|action required" \
    r"|(\d+ awaiting input\W*)?claude agents|\d+ awaiting input"
TITLE_MAX = 120
# The first part of a session's id, or all of it, as Codex's terminal title has it.
CODEX_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{5})(?:\.\.\.|[0-9a-f]{7})")
# How much of a title goes in a name.
NAME_WORDS, NAME_MAX = 5, 40


def clean(text):
    """A title from a terminal or an agent's file, which is any text at all, as one plain line of at most TITLE_MAX."""
    text = "".join(" " if c.isspace() else c for c in str(text) if c.isspace() or unicodedata.category(c)[0] != "C")
    text = " ".join(text.split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


def task_in(title, places=()):
    """The task a terminal title names, "" when it names none: without a spinner or status sign, and the agent's name,
    its state and places, the folder and the like, at either end."""
    def said(part):
        word = part.strip("[]()!.\N{HORIZONTAL ELLIPSIS} ").lower()
        return (not word or word in known or " " not in word and slug(word) in known or re.fullmatch(NO_TASK, word)
                or re.fullmatch(r"[~/]\S*", part)
                or re.match(AGENTS + r"(-agent)? (resume\b|-)", word))  # Or its title for a command.

    if re.match(r"\S+@\S+: ?[~/]", title):  # A shell's own title.
        return ""
    known = {str(place).lower() for place in places}
    text = clean(title)
    # Symbols, and what is drawn with punctuation; a bracket, a quote, #, @, $ or / may begin a task.
    signs = lambda c: unicodedata.category(c) in ("So", "Sk") or c in " *\u00b7\u2022\u2026-\u2013\u2014|:"
    text = "".join(itertools.dropwhile(signs, text))
    parts = re.split(r"( [-|\u00b7\u2022\u2013\u2014] |: )", text)  # Each second one a separator.
    while parts and said(parts[0]):
        parts = parts[2:]
    while parts and said(parts[-1]):
        parts = parts[:-2]
    return "".join(parts).strip(" |")


def titles_in(file, start, end):
    """{custom-title: the title given to the session, ai-title: the one Claude Code made} of the part of a transcript, a
    file, from start to end, the latest of each. Read from its end, in growing steps, until one that was given."""
    found, rest, step = {}, b"", 1 << 18
    while end > start and "custom-title" not in found:
        at = max(start, end - step)
        file.seek(at)
        text = file.read(end - at) + rest
        rest, _, text = text.partition(b"\n") if at > start else (b"", b"", text)  # A line that begins further back.
        for line in reversed(text.split(b"\n")) if b'-title"' in text else ():
            if b'-title"' in line[:200]:
                with contextlib.suppress(ValueError, AttributeError, TypeError, RecursionError):
                    entry = json.loads(line)
                    if title := entry.get("customTitle") or entry.get("aiTitle"):
                        found.setdefault(entry.get("type"), title)
        end, step = at, min(step * 4, 1 << 24)
    return found


def codex_titles(index):
    """{session id: its names}, the latest last, of Codex's session_index.jsonl, to which a new name is appended."""
    found = {}
    for entry in read_lines(index):
        if isinstance(entry.get("id"), str) and (name := clean(entry.get("thread_name") or "")):
            found.setdefault(entry["id"], []).append(name)
    return found


def codex_on_screen(title, names, places):
    """The one of names, those Codex gave its sessions, that is a field of its terminal title. Which fields there are, in
    which order, is up to a setting of Codex; by default they are the name and the project. The project is the first
    of places that is a field, and that one field is no name, though a session may be called the same. "" without a
    name, or with two."""
    def same(field, name):  # A long one is cut short with three dots.
        return field == name or field.endswith("...") and len(field) > 20 and name.startswith(field[:-3])

    bare = lambda field: re.sub(r"^[^\w\s] ", "", field)  # Without a spinner, which a name may begin like.
    fields, found = clean(title).split(" | "), set()
    for place in filter(None, places):
        if at := [n for n, field in enumerate(fields) if same(bare(field), place)]:
            fields[at[-1]] = None
            break
    for size in range(len(fields), 0, -1):  # A name with a | in it is several fields, and none of them is another.
        for at in range(len(fields) - size + 1):
            if None in (run := fields[at:at + size]):
                continue
            for text in (" | ".join(run), bare(" | ".join(run))):
                fit = {name for name in names if same(text, name)}
                if fit:  # One that is a name as it stands may still be another, cut short.
                    found.add(text if fit == {text} else text[:-3].rstrip() + "\N{HORIZONTAL ELLIPSIS}")
                    fields[at:at + size] = [None] * size
                    break
    return found.pop() if len(found) == 1 else ""


def agy_titles(db):
    """{conversation id: title} of Antigravity's conversation_summaries.db, without its subagents': the title given with
    /rename, else the one Antigravity made."""
    with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
        rows = conn.execute("SELECT conversation_id, title, parent_conversation_id FROM conversation_summaries")
        return {cid: title or "" for cid, title, parent in rows if not parent}


def agy_folders(db):
    """{conversation id: the folders it works in} of the same."""
    with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
        return {own: [unquote(urlsplit(uri).path) for uri in json.loads(uris or "[]") if str(uri).startswith("file://")]
                for own, uris in conn.execute("SELECT conversation_id, workspace_uris FROM conversation_summaries")}


def opencode_db():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode/opencode.db"


def opencode_sessions(db):
    """{session id: (title, folder)} of OpenCode's database; the title "" until OpenCode made one."""
    with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
        return {own: ("" if re.match(r"(New|Child) session - \d{4}-", title or "") else title or "", folder)
                for own, title, folder in conn.execute("SELECT id, title, directory FROM session")}


def opencode_shown(terminal):
    """The id of the session on the screen of the OpenCode in the herdr-core terminal, as dev's plugin in it reports: "" for none
    yet, None where it reports nothing."""
    said = (terminal.get("status") or {}).get("msg") or ""
    return "" if said == "no session" else said if re.fullmatch(r"ses_\w+", said) else None


def agy_open(pid):
    """(whether process pid has Antigravity's list of conversations open, as Antigravity itself does from its start; the
    conversations it has for itself, by the lock it holds from the first prompt on the one on its screen; all it has loaded)."""
    found = opened(pid, rf"^{re.escape(os.path.realpath(Titles.AGY))}/(presence/|conversations/|)([\w-]+)\.(?:lock|db)$", ask=True)
    return ("", "conversation_summaries") in found, {own for kind, own in found if kind == "presence/"}, {own for kind, own in found if kind}


def opened(pid, pattern, ask=False):
    """What pattern's groups match in the paths of the files the process holds open; nothing where the system does
    not tell. ask is whether to have lsof say it there, as on macOS, which takes a moment."""
    found = set()
    if ask and not os.path.isdir("/proc/self/fd"):
        with contextlib.suppress(OSError, Fail):
            for line in run("lsof", "-n", "-P", "-a", "-p", str(pid), "-Fn", check=False).stdout.splitlines():
                found |= set(re.findall(pattern, line[1:]))
        return found
    with contextlib.suppress(OSError):
        for link in os.scandir(f"/proc/{pid}/fd"):
            with contextlib.suppress(OSError):
                found |= set(re.findall(pattern, os.readlink(link.path)))
    return found


def lock_device(folder):
    """The device of the file system the folder is on, as /proc/locks has it, "00:2f" say; "" where nothing tells. On Btrfs
    and some overlays stat gives another."""
    with contextlib.suppress(OSError):
        at = os.open(folder, os.O_RDONLY)
        try:
            mount = re.search(r"^mnt_id:\s*(\d+)|\Z", Path(f"/proc/self/fdinfo/{at}").read_text(), re.M)[1]
        finally:
            os.close(at)
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            words = line.split()  # <mount> <its parent> <major>:<minor>, in decimal.
            if words[0] == mount:
                return "{:02x}:{:02x}".format(*map(int, words[2].split(":")))
    return ""


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def codex_loaded(pid):
    """(Codex's folder, the ids of the sessions the process has loaded, those of the sessions other processes have), by the
    locks held on them; those of a Codex on the server several share are the server's."""
    folder = next(iter(opened(pid, r"^(.*)/thread-writer-locks/[^/]*$")), None)  # Newer ones show it, older ones do not.
    folder = Path(folder or codex_home())
    held = {}
    with contextlib.suppress(OSError):  # There is none on macOS.
        for line in Path("/proc/locks").read_text().splitlines():
            words = line.split()  # 4: FLOCK ADVISORY WRITE <pid> <device>:<inode> 0 EOF
            if words[1:2] == ["FLOCK"]:
                held.setdefault(words[5], set()).add(words[4])  # A file can have several.
    ours, others = set(), set()
    device = lock_device(folder / "thread-writer-locks") if held else ""
    for file in (folder / "thread-writer-locks").glob("*.lock") if device else ():
        with contextlib.suppress(OSError):
            if pids := held.get(f"{device}:{file.stat().st_ino}"):
                (ours if str(pid) in pids else others).add(file.stem)
    return folder, ours, others


def codex_others(session, own):
    """Whether another Codex than the processes that own gives has the session open, by the lock on it, where the system tells who has one;
    not the server that several share, which has theirs."""
    with contextlib.suppress(OSError):
        folder = codex_home() / "thread-writer-locks"
        at = f"{lock_device(folder)}:{(folder / f'{session}.lock').stat().st_ino}"
        pids = {words[4] for words in map(str.split, Path("/proc/locks").read_text().splitlines())
                if words[1:2] == ["FLOCK"] and words[5] == at}
        return bool(pids) and not pids & {*own()} and not any(serves(commandline(pid)) for pid in pids)
    return False


def codex_log(folder, session):
    """The log of a session in Codex's folder, None before its first prompt."""
    return next(folder.glob(f"sessions/*/*/*/rollout-*-{session}.jsonl"), None)


def codex_shown(title):
    """The id, whole, of the session on the screen of the Codex with this terminal title, which dev has end in the first part of
    it; "" where it does not."""
    shown = {match[1] for field in str(title or "").split(" | ") if (match := CODEX_ID.fullmatch(field))}
    if len(shown) != 1:
        return ""
    [start], home = shown, codex_home()
    # The log is there from the first prompt on, the lock from the start.
    found = {log.stem[-36:] for log in home.glob(f"sessions/*/*/*/rollout-*-{start}*.jsonl")} \
        or {lock.stem for lock in home.glob(f"thread-writer-locks/{start}*.lock")}
    return found.pop() if len(found) == 1 else ""


def codex_meta(log):
    """What the first line of a Codex session's log says of it, forked_from_id and cwd say, with "kind" added: "user" for an
    ordinary one, "side" for a side chat, "hidden" for one Codex has for itself or for a subagent, which is never on the
    screen, and "" for any other and where the line cannot be read; and "sub", whether another session or Codex began it."""
    meta = {}
    with contextlib.suppress(OSError, ValueError, AttributeError, RecursionError), log.open(errors="replace") as file:
        meta = json.loads(file.readline()).get("payload")
    meta = meta if isinstance(meta, dict) else {}
    # An older Codex wrote no thread_source, and a session it began has none when a newer one goes on with it: then source
    # tells, which is an object for a session that is not one of yours.
    began = meta.get("source")
    sub = isinstance(began, dict) and "subagent" in began or meta.get("parent_thread_id") not in (None, "", meta.get("id"))
    source = meta.get("thread_source", "user" if began in ("cli", "vscode", "exec", "mcp") else "")
    kind = {"user": "user", "tui_side_chat": "side", "subagent": "hidden", "guardian_review": "hidden",
            "memory_consolidation": "hidden"}.get(source if isinstance(source, str) else "", "")
    return {**meta, "kind": kind, "sub": sub or kind == "hidden"}


def called(names, shown):
    """Whether shown, what codex_on_screen found, is one of names, or the beginning of one where it was cut short."""
    return shown in names or shown.endswith("\N{HORIZONTAL ELLIPSIS}") and any(name.startswith(shown[:-1]) for name in names)


def claude_record(pid):
    """(the file in which the Claude Code that is the process pid keeps up to date what its session is, what reads it)."""
    def parse(path):
        own = json.loads(path.read_text())
        return own if isinstance(own, dict) and str(own.get("pid")) == str(pid) and isinstance(own.get("sessionId"), str) else {}

    return claude_home() / "sessions" / f"{pid}.json", parse


def begun_with(own, pid, since=0):
    """Whether own, what claude_record's file has, is of the process that has the number pid now. One that was killed leaves its
    own, and a later one can get its number. since is when the terminal it runs in was made, in ms, where it is known."""
    with contextlib.suppress(OSError, IndexError):  # In ticks of the system's clock, which Claude Code notes too.
        if str(own.get("procStart", "")).isdigit():
            return own["procStart"] == Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()[19]
    return own.get("startedAt", since) >= since - 1000


def claude_session(pid, since=0):
    """What claude_record's file has, {} without one, and when it is of a process before, as begun_with has it."""
    return Titles().claude_own(pid, since)


def claude_jobs():
    """{the id of each session that Claude Code runs in the background: its record}, but for one it only has ready."""
    found = {}
    for file in claude_home().glob("sessions/*.json"):
        own = claude_session(file.stem)
        with contextlib.suppress(OSError, ValueError):
            if own.get("kind") == "bg" and own.get("jobId") and not own.get("spare") and kind_in(commandline(file.stem)) == "claude":
                os.kill(int(file.stem), 0)
                found[str(own["jobId"])] = own
    return found


def claude_moved(job):
    """(the session that the job has, the one that it goes on with, as the left arrow made it), each "" where nothing tells."""
    kept = {}
    with contextlib.suppress(OSError, ValueError):
        kept = json.loads((claude_home() / f"jobs/{job}/state.json").read_text())
    kept = kept if isinstance(kept, dict) else {}
    return claude_jobs().get(job, {}).get("sessionId") or kept.get("sessionId") or "", kept.get("movedFromSessionId") or ""


class Titles:
    """The names agents' own files give their sessions, each file read again only when it changed."""
    AGY = Path.home() / ".gemini/antigravity-cli"

    def __init__(self):
        self.files, self.logs, self.metas, self.found = {}, {}, {}, {}

    def read(self, path, parse, default):
        try:
            stamp = [(stat.st_mtime_ns, stat.st_size) for stat in (path.stat(), *(
                log.stat() for log in [path.with_name(path.name + "-wal")] if log.exists()))]  # A database's latest.
            if self.files.get(path, (None,))[0] != stamp:
                self.files[path] = stamp, parse(path)
            return self.files[path][1]
        except (OSError, ValueError, TypeError, RecursionError, sqlite3.Error):
            return default

    def claude_own(self, pid, since=0):
        own = self.read(*claude_record(pid), {})
        return own if own and begun_with(own, pid, since) else {}

    def claude_log(self, session, again=0):
        """The transcript of the Claude Code session with this id, None before its first prompt. By the id alone: its folder is
        named for the one Claude Code ran in, in more ways than one. What was not there is looked for again after so many
        seconds."""
        log, when = self.found.get(session, (None, 0))
        if not (log.exists() if log else when and time.monotonic() - when < again):
            log = None
            with contextlib.suppress(OSError):  # One went meanwhile.
                log = max(claude_home().glob(f"projects/*/{session}.jsonl"), key=lambda log: log.stat().st_mtime, default=None)
            self.found[session] = log, time.monotonic()
        return log

    def of_session(self, kind, session):
        """The name of the session with this id; "" without one."""
        if not re.fullmatch(r"[\w-]{8,64}", str(session)):
            return ""
        if kind == "codex":
            return self.codex_names().get(session, [""])[-1]
        if kind == "claude":
            log = self.claude_log(session, again=5)
            return clean(self.transcript(log)) if log else ""
        if kind == "agy":
            return clean(self.read(self.AGY / "conversation_summaries.db", agy_titles, {}).get(session, ""))
        if kind == "opencode":
            return clean(self.read(opencode_db(), opencode_sessions, {}).get(session, ("",))[0])
        return ""

    def given(self, session):
        """Whether the Claude Code session has a title that you gave it."""
        return bool(self.of_session("claude", session) and self.logs[self.claude_log(session)][2].get("custom-title"))

    def transcript(self, log):
        """The title of a Claude Code transcript: the one given to the session, else the one Claude Code made. Of one
        read before, only what was added since."""
        try:
            stat = log.stat()
            number, end, found = self.logs.get(log, (0, 0, {}))
            if number != stat.st_ino or stat.st_size < end:  # Another file, or cut short.
                end, found = 0, {}
            if stat.st_size > end:
                with log.open("rb") as file:  # From a little before, as the last line may have been half written.
                    found = {**found, **titles_in(file, max(0, end - 4096), stat.st_size)}
                self.logs[log] = stat.st_ino, stat.st_size, found
        except OSError:
            return ""
        return found.get("custom-title") or found.get("ai-title") or ""

    def codex_names(self, folder=None):
        """codex_titles, as they are now, of Codex's folder."""
        folder = folder or codex_home()
        return self.read(folder / "session_index.jsonl", codex_titles, {})

    def codex_metas(self, folder, ids):
        """{session id: codex_meta of its log}, each log read once; of one without a log yet, as before the first prompt,
        only that it is the user's."""
        found = {one: self.metas[one] for one in ids if one in self.metas}
        for one in ids - found.keys():
            log = codex_log(folder, one)
            found[one] = codex_meta(log) if log else {"kind": "user"}
            if log and found[one]["kind"]:  # Which stays as it is.
                self.metas[one] = found[one]
        return found

    def of_codex(self, pid, title, session, folders):
        """(session id, its name, why the id is not certain) of the Codex that is the process pid in the open session, by the id
        in its terminal title, else by the sessions the process has loaded and the name there. folders has the folder of each
        open session.

        The id is that of the loaded session whose name the title has, and "" with a why: "none" is loaded, the title has
        no "title" of a session, one that is loaded is of no "kind" dev knows, or the title is that of one "elsewhere", as
        Codex shows a session that is open in another Codex without loading it, of a "folder", of "two" that are loaded, of
        a "side" chat, or of a "namesake" that another process has loaded, which may be the one shown."""
        home, ours, others = codex_loaded(pid) if pid else (None, set(), set())
        ours = {one: meta for one, meta in self.codex_metas(home, ours).items() if meta["kind"] != "hidden"}
        names = self.codex_names(home)
        if own := codex_shown(title):
            meta, name = self.codex_metas(home or codex_home(), {own})[own], names.get(own, [""])[-1]
            why = "elsewhere" if own in others else "side" if meta["kind"] == "side" else \
                "" if meta["kind"] == "user" and not meta.get("sub") else "kind"
            return "" if why else own, name, why
        shown = codex_on_screen(title or "", {name for given in names.values() for name in given},
                                (Path(folders.get(session, "")).name, session.partition("/")[0]))
        if not ours:
            return "", shown, "none"
        if not shown:
            only = names.get(next(iter(ours)), []) if len(ours) == 1 else []
            return "", only[-1] if only else "", "title"
        if any(not meta["kind"] for meta in ours.values()):
            return "", shown, "kind"
        fits = [one for one in ours if called(names.get(one, [])[-1:], shown)]
        if len(ours) == 1:  # Its title may still have the name before.
            fits = [one for one in ours if called(names.get(one, []), shown)]
        had = sum(called(names.get(one, []), shown) for one in ours)  # The title may still have a name one had.
        if not fits:
            return "", shown, "two" if had > 1 else "elsewhere"
        others = self.codex_metas(home, others)
        beside = {Path(folder).name for name, folder in folders.items() if name != session}
        if called(beside | {Path(str(meta.get("cwd", ""))).name for meta in others.values()} - {""}, shown):
            return "", "", "folder"
        if had > 1:
            return "", shown, "two"
        if ours[fits[0]]["kind"] == "side":
            return "", shown, "side"
        if any(called(names.get(one, []), shown) and meta["kind"] in ("user", "")
               for one, meta in others.items()):
            return "", shown, "namesake"
        return fits[0], names[fits[0]][-1], ""

    def of_process(self, kind, pid, since=0):
        """(session id, its name) of the agent that is the process pid, by what the agent itself records of it; both ""
        when that leaves a doubt which session is on its screen. since is as begun_with has it."""
        if kind == "claude" and (own := self.claude_own(pid, since)):
            if own.get("parkedJobId"):  # Moved to the background, with the left arrow: what is on the screen is another process's.
                return "", next(filter(None, (self.of_session(kind, one) for one in claude_moved(own["parkedJobId"]) if one)), "")
            # One it made itself stays there after /clear, when it is the last session's.
            name = clean(own.get("name") or "") if own.get("nameSource") == "user" else ""
            return own["sessionId"], name or self.of_session(kind, own["sessionId"])
        session = agy_open(pid)[1] if kind == "agy" else ()
        if len(session) == 1:
            return (only := next(iter(session))), self.of_session(kind, only)
        return "", ""


def branch_at(path):
    """The branch checked out in the folder path, "" without one; from git's file, as this is asked again and again."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        git = Path(path) / ".git"
        if git.is_file():
            git = Path(path) / git.read_text().removeprefix("gitdir:").strip()
        kept, _, branch = (git / "HEAD").read_text().strip().partition("refs/heads/")
        return branch if kept == "ref: " else ""
    return ""


def places_of(name, path):
    """The words a title in the session name, whose folder is path, may be made of."""
    return {branch_at(path), Path(path).name, *name.split("/")} - {""}


def program_at(words):
    """Where in a command line, given as its words, the program is: a script follows the runtime that runs it, and the
    runtime's own options."""
    if not words or not re.fullmatch(r"node(js)?|bun|deno|python[\d.]*", Path(words[0]).name.lower()):
        return 0
    at = 1
    while at < len(words) and (words[at].startswith("-") or words[at] == "run"):
        at += 2 if words[at] in ("-r", "--require", "--import", "--loader", "-C", "-W", "-X") else 1  # With its value.
    return at


def kind_in(words):
    """Which agent a command line, given as its words, is of; "" for none."""
    if any("/cursor-agent/" in word for word in words[:3]):
        return "cursor"  # Which its command agent does not tell.
    at = program_at(words)
    if at >= len(words):
        return ""
    if re.search(r"/claude-code/cli\.m?js$|/claude/versions/[^/]+$", words[at]):
        return "claude"
    # codex-<platform> say, or codex.js, and .opencode, which the script of OpenCode's from npm runs up to 1.15.0. cursor itself
    # is the editor, in whose terminal you may be.
    match = re.fullmatch(r"(?:\.(?=opencode$))?" + AGENTS + (r"(\.js|-[^.]*)?" if at else r"(-.*)?"), Path(words[at]).name.lower())
    return match[1] if match and match[0] != "cursor" else ""


def serves(words):
    """Whether a command line, given as its words, is of the background server that several codex or agy share: by its first
    argument that is no option, as its prompt may say anything."""
    kind = kind_in(words)
    return kind in ("codex", "agy") and options_of(kind, words[program_at(words) + 1:])[1] in ("app-server", "server")


def title_slug(title):
    """The first words of a title as a part of a name: small letters and digits of any language, and -."""
    kept = "".join(c if unicodedata.category(c)[0] in "LM" or c.isdecimal() else " " for c in unicodedata.normalize("NFC", title.lower()))
    words = kept.split()[:NAME_WORDS]
    while len(words) > 1 and len("-".join(words)) > NAME_MAX:
        words.pop()
    return "-".join(words)[:NAME_MAX]


def shown_names(agents):
    """{an agent's name in herdr-core: the name it is shown by}, for agents, [(session name, agent, the name until it has
    a title)]: <repo>-<kind>-<title>, with the agent's number where two would be the same."""
    names = {}
    for session, agent, first in agents:
        part = title_slug(agent["title"])
        name = f"{session.partition('/')[0]}-{agent['kind']}-{part}" if part else first
        names[agent["ref"]] = first if re.fullmatch(LASTING, name) else name  # As in a repository named dev.
    # With its number one can still be the same as another, whose title ends in it.
    while len(set(low := [name.casefold() for name in names.values()])) < len(low):
        names = {ref: name if low.count(name.casefold()) == 1 else ref if name.endswith(tail := ref[ref.rfind("-"):])
                 else name + tail for ref, name in names.items()}
    return names


def to_record(agent, last):
    """Whether NAMED is to have the agent anew, whose last entry there is last: with another name, or another title by its
    words, a minute later at the soonest, as a program can put what changes all the time in its title."""
    words = lambda title: re.findall(r"\w+", str(title or "").lower())
    return agent["name"] != last.get("name") or bool(words(agent["title"])) and words(agent["title"]) != words(last.get("title")) \
        and str(last.get("time", "")) < time.strftime(TIME, time.localtime(time.time() - 60))


def short_name(name, kind, session):
    """An agent's name for a view of the session's repository in which a heading says that and a logo the kind: without the
    two. That of an agent of another repository stays whole."""
    rest = name.removeprefix(f"{session.partition('/')[0]}-{kind}-")
    return name if not rest or re.fullmatch(LASTING, name) else rest


@functools.cache
def names_now():
    """{an agent's name in herdr-core: the name it is shown by}, as a dev command needs it once."""
    return {agent["ref"]: agent["name"] for agents in live_agents(Titles()).values() for agent in agents if agent["ref"]}


def cmd_attach(name):
    """dev __attach <name>: this terminal on the running agent of this name, the one shown or the one in herdr-core."""
    refs = {shown: ref for ref, shown in names_now().items()}
    if name not in refs and name not in refs.values():
        raise Fail(f"no running agent has the name {name}; dev agent ls lists them")
    attach(refs.get(name, name))


def what_runs(full, agents, more=lambda agent: ""):
    """A line for each program in the panes of the open session full, None without one, that is none of agents, the
    session's by live_agents, and one for each of those, with more of it: for dev wt ls -l and refusals."""
    return (busy_lines(full, besides=shown_by(agents)) if full else []) + [
        f"{agent['pane'] or 'no pane'}  {agent['name'] or agent['kind']}  {agent['state']}{started_by(agent)}{more(agent)}" for agent in agents]


def started_by(agent):
    """", started by <name>" of an agent, as live_agents has it, that another one started, "" of any other."""
    return f", started by {agent['by'].get('name') or 'an agent'}" if agent["by"] else ""


def shown_by(agents):
    """The processes of panes that show one of agents."""
    return set().union(*(agent["under"] for agent in agents))


def still_running(name, full, more=lambda agent: ""):
    """(the agents of the session name, what_runs in it), without the agent that runs dev in a pane of its own."""
    if not full and keyed(name):  # That of another repository, which gives its sessions the same names.
        return [], []
    agents = [agent for agent in live_agents(Titles()).get(name, []) if agent["ref"] or agent["pid"] not in ancestors()]
    return agents, what_runs(full, agents, more)


def refuse_running(name, wanted, full, message="", more=lambda agent: ""):
    """Fail while something runs in the session name, the open one full or None, that you called wanted; message is for an
    open one."""
    lines = still_running(name, full, more)[1]
    refuse("\n".join(lines), message if full else
           f"{name} has no open session, but these agents run on there; dev __attach <the agent's name> puts this terminal on "
           f"one, and dev wt close -f {wanted} ends them:")


def unseen(name):
    """What to say of the agents that run in the session name with no pane that shows them, "" without one."""
    lost = []
    with contextlib.suppress(Fail):
        lost = [agent["name"] for agent in live_agents(Titles()).get(name, []) if not agent["pane"]]
    return lost and (f"dev: running here without a pane: {', '.join(lost)}; dev __attach {lost[0] if len(lost) == 1 else '<name>'} "
                     "in a shell shows it")


def live_agents(titles, timeout=5, looks=False):
    """{session name: its agents}, those in the panes of the open sessions first, in the order of the panes, then those in
    herdr-core that none shows, whose session may be closed. An agent is one you open to work with: neither what an agent
    itself runs nor a headless run is one.

    Each is {kind, title, state, session, pane, at, name, short, ref, id, first, by, pid, under, folder, worktree, terminal}. title is
    what its session is about, session its id and pane the tmux window.pane, each "" when nothing tells it for certain. at is
    that window and pane by their tmux ids, which stay theirs, and state as state_of has it. name is the one shown, by
    shown_names, short that by short_name, ref the one in herdr-core, id what tells it from any other for good and first its
    name until it has a title; all are "" for an agent outside herdr-core. by is the agent that started it by dev agent start, {id,
    call, name, ref}, {} without one. pid is its process's, under has those of the
    panes that show it, worktree is the session's name, folder where that works, terminal what herdr-core has of the agent,
    {} outside. Names that are new are recorded, unless it only looks."""
    hc = {t["name"]: t for t in hc_agents(timeout)}
    children, commands = {}, {}
    for pid, (parent, words) in processes().items():
        commands[pid] = words
        children.setdefault(parent, []).append(pid)
    folders = {name: path for _, name, path in dev_sessions()}

    def agents_in(pid):
        """[(kind, pid, the child of the process given under which it is, else that process)] of the agents under the
        process pid, kind an hc terminal for one attached there; what an agent itself runs is not looked at."""
        words = commands.get(pid) or [""]
        if len(words) > 2 and Path(words[0]).name == "herdr-core" and words[1] == "attach":
            return [(hc[words[2]], "", pid)] if words[2] in hc else []
        if kind := kind_in(words):
            # A script that runs the program itself, as Codex's from npm does, stands for it.
            inner = [child for child in children.get(pid, []) if program_at(words) and kind_in(commands[child]) == kind]
            if inner:
                return agents_in(inner[0])
            words = commandline(pid)
            return [] if headless(kind, words[program_at(words) + 1:]) else [(kind, pid, pid)]
        return [(kind, own, child) for child in children.get(pid, []) for kind, own, _ in agents_in(child)]

    def add(name, kind, pid, title, pane_at, at, under):
        terminal = kind if isinstance(kind, dict) else {}
        ref, own, first = "", "", ""
        if terminal:
            ref, labels = terminal["name"], terminal["labels"]
            if labels["dev.session"] != name:  # Its own, open or not, wherever it is shown.
                name, pane_at, at, under = labels["dev.session"], "", "", ""
            if shown := next((agent for agent in found.get(name, []) if agent["ref"] == ref), None):
                shown["under"] |= {under} - {""}
                shown["pane"], shown["at"] = shown["pane"] or pane_at, shown["at"] or at
                return
            title, own = terminal.get("title"), labels.get("dev.id", "")
            kind, first = labels.get("dev.kind") or "agent", labels.get("dev.first") or ref
            pid = next((p for k, p, _ in agents_in(str(terminal.get("pid"))) if k == kind), "")
        folder = folders.get(name) or terminal.get("cwd") or ""
        if kind == "codex":
            session, recorded, _ = titles.of_codex(pid, title, name, {**folders, name: folder})
            title = ""
        elif kind == "opencode" and terminal:
            session = opencode_shown(terminal) or ""
            recorded = titles.of_session(kind, session) if session else ""
        else:
            session, recorded = titles.of_process(kind, pid, terminal.get("created_ms", 0)) if pid else ("", "")
        found.setdefault(name, []).append({
            "kind": kind, "title": recorded or task_in(title or "", places_of(name, folder)), "session": session, "pane": pane_at,
            "at": at, "state": state_of(terminal), "name": ref, "short": "", "ref": ref, "id": own,
            "first": first, "by": by_of(terminal), "pid": pid, "under": {under} - {""}, "folder": folder, "worktree": name, "terminal": terminal})

    found, host = {}, socket.gethostname()
    # The title last, as it may hold anything; tmux's own is the host's name.
    panes = tmux("list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{window_index}.#{pane_index}\t"
                 "#{window_id}.#{pane_id}\t#{pane_title}", check=False)
    for line in panes.stdout.splitlines():
        full, pid, pane_at, at, title = [*line.split("\t", 4), "", "", "", ""][:5]
        if is_dev_session(full):
            for kind, agent_pid, under in agents_in(pid):
                add(full[3:], kind, agent_pid, "" if title in (host, host.partition(".")[0]) else title, pane_at, at, under)
    placed = {agent["ref"] for agents in found.values() for agent in agents}
    for ref in [ref for ref in hc if ref not in placed]:  # Those no pane shows.
        add(hc[ref]["labels"]["dev.session"], hc[ref], "", "", "", "", "")
    ours = [agent for agents in found.values() for agent in agents if agent["ref"]]
    names = shown_names([(agent["worktree"], agent, agent["first"]) for agent in ours])
    known = titles.read(NAMED, lambda path: named(), {})
    for agent in ours:
        agent["name"] = names[agent["ref"]]
        agent["short"] = short_name(agent["name"], agent["kind"], agent["worktree"])
    running = {agent["id"]: agent for agent in ours}
    for agent in ours:
        if by := agent["by"]:  # One that has ended goes by its last name.
            by.update({key: (running.get(by["id"]) or known.get(by["id"]) or {}).get(key, "") for key in ("name", "ref")})
    if not looks and (fresh := [{**{key: agent[key] for key in ("id", "name", "ref", "kind", "worktree", "title")},
                  **({"by": {key: agent["by"][key] for key in ("id", "call")}} if agent["by"] else {})}
                 for agent in ours if agent["id"] and to_record(agent, known.get(agent["id"], {}))]):
        record(fresh)
    return found
