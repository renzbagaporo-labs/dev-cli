"""Which conversation each agent dev started is in, on disk by the time the machine goes down: DATA/conversations/<the agent's
id>.json, written by the dev that has a pane on the agent, each time it changes. JSON:

  time      when it was written
  id, ref, kind, worktree, folder    the agent's, as the labels of its terminal have them; folder is where it was started
  args      the options it was started with, without the prompt; null when they are not known
  session   the id of its conversation; "" while nothing was said in it, and there is nothing to resume; null when nothing tells
            for certain which it is
  why       for null, the reason:
              starting    the agent has not said yet
              background  Claude Code moved it to a process of its own in the background, and may show any of those, or dev has
                          it show one
              list        it was started with its list of conversations, and may show that still
              fork        it is a copy of another conversation, in which nothing was said yet, and which is not on disk
              title       Codex's terminal title does not have the id
              kind        Codex has it for something dev does not know
              elsewhere   Codex or Antigravity shows one that another process of its kind has open
              unseen      it worked, and dev saw no conversation of it
              lost        the dev that had a pane on it could not follow it
              server      Antigravity runs on a server that several share
              plugin      OpenCode runs without dev's plugin, which would say it
              unknown     dev cannot tell for this kind of agent
  last      for null, {session, time} of the one to offer, if any, not to take for the one it is in: the last that was certain,
            or for "background" the one that goes on there
  state     idle, working or blocked, as dev has an agent's, and as it was when it ended; unknown while nothing tells
  ended     null, or {time, reason, exit_code, signal} as herdr-core has them, once it was ended: by dev wt close, a signal, the
            machine going down. One that you quit has no file any more, a few seconds later: Antigravity and OpenCode end in
            the same way when they get a signal, as when the machine goes down, and then herdr-core goes too.

A file without ended is of an agent that runs, or did when all went down; herdr-core tells which, by the id.

"" is only said where something shows that there is no conversation, null where nothing shows one."""

import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from common.agents import RESUMED, TIME, HcDown, agent_word, hc_agents, hc_binary, hc_call, hc_events, options_of, parts_of, returns
from common.names import (
    Titles, live_agents, agy_folders, agy_open, claude_home, claude_jobs, claude_moved, claude_session, codex_home, codex_log, codex_meta, codex_others, codex_shown, clean, kind_in,
    opencode_db, opencode_sessions, opencode_shown, program_at,
)
from common.renames import notes_of, read_notes
from common.runtime import DATA, ENTRY, Fail, commandline, held, processes, put, refuse, same

OPEN = DATA / "conversations"
EVERY = 1  # Seconds between two looks at what no event of herdr-core tells.
# Both agents take away what tells their conversation as they end, also when the machine goes down, and end some seconds later
# at most, or after hooks of yours. So long what was known holds.
ENDING = 15
TRANSFER = 10  # So long dev waits for an opencode export or import of before.
STOPPING = 2  # So long before it ends an agent that is told to can say that it is idle.
QUIT = 5  # Seconds that herdr-core is to go on for, for an agent that ended by itself to have been quit by you.
SELDOM = 10  # Seconds between two looks at what costs more, unless the agent did something.
# What Codex's terminal title has unless you set it, by its names for them.
TITLE = ["activity", "thread-name", "project-name"]


def title_with_id(args):
    """What codex is to be started with besides args for its terminal title to end in the id of the conversation on its screen;
    nothing where you turned the title off, or where dev cannot tell what you set."""
    if any("terminal_title" in word for _, words in parts_of("codex", args) for word in words):
        return []
    items = TITLE
    profiles = [words[-1].rpartition("=")[2] for names, words in parts_of("codex", args) if names & {"-p", "--profile"}]
    for name in [*(f"{profile}.config.toml" for profile in profiles), "config.toml"]:
        with contextlib.suppress(OSError):
            text = re.sub(r"(?m)^\s*#.*", "", (codex_home() / name).read_text(errors="replace"))
            if "terminal_title" in text:
                given = re.search(r"(?m)^\s*(?:tui\s*\.\s*)?terminal_title\s*=\s*\[([^\]]*)\]", text)
                items = re.findall(r"""["']([\w-]+)["']""", given[1]) if given else []
                break
    if not items:
        return []
    return ["-c", f"tui.terminal_title={json.dumps([*(item for item in items if item != 'thread-id'), 'thread-id'])}"]


def said_in(log):
    """Whether something was said in the conversation of Claude Code's transcript log, which can be there before; None when it
    does not have a command of yours either, such as the /clear that began it."""
    found = None
    with contextlib.suppress(OSError), log.open(errors="replace") as file:
        for line in file:
            if '"user"' in line or '"assistant"' in line:
                with contextlib.suppress(ValueError, AttributeError, RecursionError):
                    entry = json.loads(line)
                    said = (entry.get("message") or {}).get("content")
                    if entry.get("type") == "assistant" or entry.get("type") == "user" and not entry.get("isMeta") and not (
                            isinstance(said, str) and said.startswith(("<command-name>", "<local-command-"))):
                        return True
                    found = False
    return found


def under(terminal, kind):
    """The processes of this kind of agent in the terminal, the one it was started as first: a script of yours can run it."""
    children = {}
    for pid, (parent, words) in processes().items():
        children.setdefault(parent, []).append((pid, words))
    found = [(str(terminal["pid"]), commandline(terminal["pid"]))]
    for parent, _ in found:
        found += children.get(parent, [])
    return [pid for pid, words in found if kind_in(words) == kind]


class Looks:
    """Whether to look again at what costs more than a file, as all files of a folder or all processes do: as the agent does
    something, soon after, and seldom else."""

    def __init__(self):
        self.did, self.since, self.at = None, 0, 0

    def due(self, terminal):
        did, now = [terminal.get(key) for key in ("title", "status", "turn")], time.monotonic()
        if did != self.did:
            self.did, self.since, self.at = did, now, 0
        if now - self.at < (0 if now - self.since < 3 else SELDOM):
            return False
        self.at = now
        return True


class Claude:
    """Reads Claude Code's own record of its process, sessions/<pid>.json."""

    def __init__(self, _=None):
        self.pid, self.spoken, self.looks, self.said = None, set(), Looks(), {}

    def record(self, terminal, due):
        """The record of the agent in the terminal, {} without one."""
        read = lambda pid: claude_session(pid, terminal["created_ms"])
        if own := read(self.pid or terminal["pid"]):
            return own
        if not due or not claude_home().joinpath("sessions").is_dir():
            return {}
        self.pid = next(filter(read, under(terminal, "claude")), None)
        return read(self.pid) if self.pid else {}

    def __call__(self, terminal, args):
        """(session, why, the one to offer when the session is not certain) of the agent in the terminal, as the file has them."""
        due = self.looks.due(terminal)
        own = self.record(terminal, due)
        job = own.get("parkedJobId") or attached_to(args)
        if job:  # Until something is said there it is not on disk, and the one before is all there is.
            return None, "background", next((one for one in claude_moved(job) if one and on_disk("claude", one)), "")
        if not own:
            return None, "starting", ""
        session = own["sessionId"]
        if session not in self.spoken and (due or session not in self.said):
            self.said = {session: [said_in(log) for log in claude_home().glob(f"projects/*/{session}.jsonl")]}
        said = session in self.spoken or self.said[session]
        if said is True or True in said:
            self.spoken.add(session)
            return session, "", ""
        # What the copy is of, or was to be picked, is not to be lost, unless it is a later conversation that /clear began.
        if False not in said:
            if "--fork-session" in options_of("claude", args or [])[0]:
                return None, "fork", ""
            if any(names & {"-r", "--resume"} and words in (["-r"], ["--resume"]) for names, words in parts_of("claude", args or [])):
                return None, "list", ""
        return "", "", ""


def attached_to(args):
    """The job in the background that a Claude Code started with args shows, "" for one that has a session of its own."""
    given = [words[0] for names, words in parts_of("claude", args or []) if not names]
    return given[1] if given[:1] == ["attach"] and len(given) > 1 else ""


def in_background(session, offered=False):
    """The job in which the session runs in Claude Code's background, "" for none; offered is that it is only the likely one, and
    also counts as the one that was moved there."""
    return next((job for job, own in claude_jobs().items() if session and (
        own["sessionId"] == session or offered and claude_moved(job)[1] == session)), "")


def jobs_in(path):
    """[(job, name)] of the sessions Claude Code runs in its background in the worktree at path."""
    return [(job, clean(own.get("name") or "no name")) for job, own in claude_jobs().items()
            if f"{own.get('cwd')}/".startswith(f"{os.path.realpath(path)}/")]


def refuse_jobs(path):
    """Fail while Claude Code runs sessions in its background in the worktree at path, which is to go from there."""
    refuse("\n".join(f"claude attach {job}   # {name}: this shows it\nclaude stop {job}     # and this ends it; its conversation stays" for job, name in jobs_in(path)),
           f"Claude Code runs on in the background in {path}, and would go on in a folder that is not there; end it first:")


def left_running(path):
    """What is said of the sessions Claude Code runs in its background in the worktree at path, which dev does not end, "" without."""
    lines = [f"  claude attach {job}   # {name}" for job, name in jobs_in(path)]
    return ("Claude Code runs on in the background, as it does until you end it there. This shows it again, and claude stop <the same "
            "id> ends it:\n\n" + "\n".join(lines) + "\n") if lines else ""


class Codex:
    """Reads the id in Codex's title, and its files."""

    def __init__(self, _=None):
        self.looks, self.found, self.logs, self.pids = Looks(), None, {}, []

    def __call__(self, terminal, args):
        if self.looks.due(terminal):
            self.found = self.of(codex_shown(terminal.get("title")), terminal)
        return self.found

    def log(self, session):
        """Its log, which stays where it is; looking for it takes a look at every day's folder."""
        if not (known := self.logs.get(session)) or not known.exists():
            self.logs[session] = codex_log(codex_home(), session)
        return self.logs[session]

    def own(self, terminal):
        self.pids = self.pids or under(terminal, "codex")
        return self.pids

    def of(self, session, terminal):
        if not session:
            return None, "title" if terminal.get("title") else "starting", ""
        seen = set()
        if codex_others(session, lambda: self.own(terminal)):
            return None, "elsewhere", session
        if not self.log(session):
            return "", "", ""
        while log := self.log(session):
            meta = codex_meta(log)
            if meta["kind"] == "user" and not meta["sub"]:
                return session, "", ""
            # A side chat, or an agent of the conversation's: that is what goes on.
            seen.add(session)
            session = meta.get("parent_thread_id") or meta.get("forked_from_id")
            if not isinstance(session, str) or session in seen or not (meta["kind"] or meta["sub"]):
                break
        return None, "kind", ""


class Agy:
    """Reads which conversation Antigravity holds its lock on. before is the one that was certain when a dev looked last."""

    def __init__(self, before=None):
        self.pid, self.seen, self.looks, self.open = None, bool(before), Looks(), (False, set(), set())

    def look(self, terminal):
        """What agy_open says of Antigravity's own process: what runs it, such as a script of yours, can be of its name too."""
        if self.pid and os.path.isdir("/proc/self/fd"):
            self.open = agy_open(self.pid)
        elif self.looks.due(terminal):
            for pid in [self.pid] if self.pid else under(terminal, "agy"):
                self.open = agy_open(pid)
                if self.open[0]:
                    self.pid = pid
                    break
        return self.open

    def __call__(self, terminal, args):
        there, shown, loaded = self.look(terminal)
        if len(shown) == 1:
            self.seen = True
            return next(iter(shown)), "", ""
        options, command = options_of("agy", args or [])
        if options & {"--server", "--remote-agent"}:
            return None, "server", ""
        if loaded:
            return None, "elsewhere", next(iter(loaded)) if len(loaded) == 1 else ""
        # It shows one from the first prompt on, so without one it ends, or has not opened the one it was to go on with.
        if not there or self.seen or options & {"-c", "--continue", "--conversation", "-r", "--resume"}:
            return None, "starting", ""
        return (None, "list", "") if command == "agentview" else ("", "", "")


class OpenCode:
    """Reads what dev's plugin in OpenCode reports. before is as Agy has it."""

    def __init__(self, before=None):
        self.seen, self.heard, self.since = before is not None, bool(before), time.monotonic()

    def __call__(self, terminal, args):
        shown = opencode_shown(terminal)
        if shown is None:
            silent = terminal.get("status") is None and time.monotonic() - self.since > ENDING
            return None, "plugin" if silent and not self.heard else "starting", ""
        if not shown and not self.seen and options_of("opencode", args or [])[0] & {"-c", "--continue", "-s", "--session"}:
            return None, "starting", ""  # It has not opened the one it was to go on with.
        self.seen, self.heard = self.seen or bool(shown), True
        return shown, "", ""


def looks(kind, before=None):
    """What tells the conversation of an agent of this kind, called with its terminal and options."""
    return {"claude": Claude, "codex": Codex, "agy": Agy, "opencode": OpenCode}.get(
        kind, lambda _: lambda *_: (None, "unknown", ""))(before)


class Judge:
    """What a look at an agent is worth: that nothing was said is not to be taken from a conversation that dev only does not see.
    before is what the file had of the agent."""

    def __init__(self, before):
        self.listed, self.seen = before.get("why") == "list" and not before.get("session"), bool(before.get("session"))
        self.turn = before.get("turn") if before.get("session") == "" else None  # The last by which nothing was said for certain.

    def __call__(self, terminal, found):
        if found[0]:
            self.listed, self.seen = False, True
        state = (terminal.get("status") or {}).get("state")
        if found[0] == "" and self.listed:  # You have picked none yet.
            return None, "list", ""
        if found[0] == "" and not self.seen and (state == "working" or (terminal.get("turn") or 0) != (self.turn or 0)
                                                 or self.turn is None and state in ("done", "error")):
            return None, "unseen", ""
        return found


def now_in(agent):
    """(session, why, the one to offer) as the file has them, of the running agent, as live_agents has it."""
    before = read(agent["id"])
    look, judge = looks(agent["kind"], before.get("session")), Judge(before)
    found = judge(agent["terminal"], look(agent["terminal"], returns(agent["terminal"]).get("args")))
    if agent["kind"] == "codex" and found[1] in ("title", "starting") and agent["session"]:
        return agent["session"], "", ""  # Told by its name, as where you set what the title has.
    return found


def on_disk(kind, session):
    """Whether the agent has the conversation, for its --resume or resume to find."""
    if kind == "agy":
        return (Titles.AGY / f"conversations/{session}.db").exists()
    if kind == "opencode":
        return bool(opencode_folder(session))
    return bool(Titles().claude_log(session) if kind == "claude" else codex_log(codex_home(), session))


def opencode_folder(session):
    """The folder OpenCode works in when it goes on with the session, whatever the one it is started in; "" without one."""
    return Titles().read(opencode_db(), opencode_sessions, {}).get(session, ("", ""))[1]


def left_behind(kind, session, path):
    """(the folder in which the agent would go on with the session, where the worktree at path was before a dev wt rename; the one
    that is now), None when it goes on where it is started, as most do. Fail when that cannot be told."""
    was = read_notes(notes_of(path)).get("folders", []) if kind in ("agy", "opencode") and notes_of(path) else []
    if not [old for old in was if not same(old, path)]:
        return None
    if kind == "opencode":
        at = [folder for folder in [opencode_folder(session)] if folder]
    else:
        at = Titles().read(Titles.AGY / "conversation_summaries.db", agy_folders, {}).get(session, [])
    if not at:
        raise Fail("nothing tells the folder it would work in, and the worktree was renamed")
    return next(((folder, new) for folder in at if (new := since(folder, was, path)) != folder), None)


def since(folder, was, path):
    """The folder, or where it is now when it was in the worktree, which is at path and was at each of was."""
    return next((str(path) + folder[len(old):] for old in was if not same(old, path) and f"{folder}/".startswith(f"{old}/")), folder)


def take_along(kind, session, path):
    """Have OpenCode go on with the session, and its agents with theirs, in the worktree at path also after a dev wt rename. Fail,
    with what is left to do, when it would not. By OpenCode's own export and import, as the database is its own: that of a session
    it has gives it the folder it is run in, and leaves all else."""
    if kind != "opencode" or not (behind := left_behind(kind, session, path)):
        return
    was, worktrees = behind[0], read_notes(notes_of(path)).get("folders", [])
    try:
        before = opencode_state(session)
    except sqlite3.Error as error:
        raise Fail(f"OpenCode has its session in {was} still, where the worktree was, and dev cannot read its database: {error}")
    kept = Path(tempfile.mkdtemp(prefix="opencode-", dir=DATA))
    say = lambda own, at: f"cd {shlex.quote(at)} && opencode import {shlex.quote(str(kept / f'{own}.json'))}"
    # Those of its agents first, so that one stopped on the way is still seen not to be done.
    to = {own: there(new, path) for own, one in reversed(list(before.items())) if (new := since(one["folder"], worktrees, path)) != one["folder"]}
    print(f"dev: OpenCode takes its session along to {to[session]}, which can take some seconds", flush=True)
    done, count = [], f"{len(to)} session{'s, with those of its agents' * (len(to) > 1)}"
    # On one line, as there can be many; and it stands until OpenCode draws its screen, which takes some seconds more.
    now = lambda what: print(f"\r\033[K  {what}", end="", flush=True) if sys.stdout.isatty() else None
    try:
        for at, own in enumerate(to, 1):  # All of them, before anything changes.
            now(f"reading {at} of {count}")
            with (kept / f"{own}.json").open("w") as out:
                said = subprocess.run(["opencode", "export", "--pure", own], stdout=out, stderr=subprocess.PIPE, cwd=path, timeout=120,
                                      text=True, errors="replace")
            if said.returncode or len(json.loads((kept / f"{own}.json").read_text())["messages"]) != before[own]["messages"]:
                raise Fail(f"opencode export did not give all of {own}: {said.stderr.strip()[-300:]}")
            done.append(own)
        for number, (own, at) in enumerate(to.items(), 1):
            now(f"writing {number} of {count}")
            said = subprocess.run(["opencode", "import", "--pure", str(kept / f"{own}.json")], capture_output=True, cwd=at, timeout=120,
                                  text=True, errors="replace")
            if said.returncode:
                raise Fail(f"opencode import: {(said.stderr or said.stdout).strip()[-300:]}")
        after = opencode_state(session)
        if after != {own: {**one, "folder": to.get(own, one["folder"])} for own, one in before.items()}:
            raise Fail("the session is not as it was")
        now("OpenCode starts\n")
    except (Fail, OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        now("")
        if len(done) < len(to):
            shutil.rmtree(kept, ignore_errors=True)
            raise Fail(f"OpenCode has its session in {was} still, where the worktree was: {error}")
        raise Fail(f"OpenCode did not take its session over from {was}, where the worktree was: {error}. Its export is in {kept}; by "
                   "hand:\n\n" + "\n".join(f"  {say(own, at)}" for own, at in to.items()))
    except KeyboardInterrupt:
        now("")
        if len(done) < len(to):
            shutil.rmtree(kept, ignore_errors=True)
        else:
            print(f"dev: the export of OpenCode's session stays in {kept}")
        raise
    shutil.rmtree(kept, ignore_errors=True)


def there(folder, path):
    """The folder in the worktree at path, or that of the worktree where it is gone."""
    return folder if os.path.isdir(folder) else str(path)


def opencode_state(session):
    """{id: what is to stay when it moves, and its folder} of a session of OpenCode's and of all its agents had."""
    with contextlib.closing(sqlite3.connect(f"{opencode_db().as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
        rows = {row[0]: row[1:] for row in conn.execute("SELECT id, parent_id, title, time_created, directory FROM session")}
        found = [session]
        for own in found:
            found += [other for other, row in rows.items() if row[0] == own and other not in found]
        count = lambda table, own: conn.execute(f"SELECT count(*) FROM {table} WHERE session_id = ?", (own,)).fetchone()[0]
        return {own: {"of": rows[own][:3], "messages": count("message", own), "parts": count("part", own), "folder": rows[own][3]}
                for own in found if own in rows}


def open_in(kind, session, own):
    """Where the conversation session is open in another agent than the one with the id own, in words; "" where in none dev can
    tell. Two that go on with one conversation write over each other."""
    for terminal in hc_agents():
        other = terminal["labels"].get("dev.id", "")
        if other != own and (entry := read(other)).get("session") == session and not entry.get("ended"):
            return f"{terminal['name']}, in {terminal['labels']['dev.session']}"
    if kind == "claude":
        for file in claude_home().glob("sessions/*.json"):
            with contextlib.suppress(OSError, ValueError):
                with_it = claude_session(file.stem)
                if with_it.get("sessionId") == session and not with_it.get("parkedJobId") and kind_in(commandline(file.stem)) == "claude":
                    os.kill(int(file.stem), 0)
                    return "Claude Code's background" if with_it.get("kind") == "bg" else f"another Claude Code, process {file.stem}"
    if kind == "codex":
        with contextlib.suppress(OSError), open(codex_home() / f"thread-writer-locks/{session}.lock") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return "another Codex"
    if kind == "agy":
        with contextlib.suppress(OSError), open(Titles.AGY / f"presence/{session}.lock") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return "another Antigravity"
    if kind == "opencode":  # Which keeps no lock: one you started with the session's id is all that tells.
        ours = {str(t["pid"]) for t in hc_agents() if t["labels"].get("dev.kind") == kind}
        for pid, (parent, words) in processes().items():  # A script of npm's runs OpenCode itself.
            if session in words and kind_in(words) == "opencode" and not transfer(words) and not {pid, parent} & ours:
                return f"another OpenCode, process {pid}"
    return ""


def transfer(words):
    """Which of the two commands of OpenCode's that take a session along these words are, "" for neither."""
    return next((word for word in words[program_at(words) + 1:][:1] if word in ("export", "import")), "") if kind_in(words) == "opencode" else ""


def transferred(session):
    """Wait until no opencode export or import of the session or of its agents' runs that a dev that was killed left at work; Fail
    when one does not end."""
    try:
        which = {session, *opencode_state(session)}
    except sqlite3.Error:
        which = {session}
    since, said = time.monotonic(), ""
    while found := next(((pid, doing) for pid, (_, words) in processes().items() if (doing := transfer(words)) and Path(words[-1]).stem in which), None):
        left = f"an opencode {found[1]} that a stopped dev left"
        if time.monotonic() - since > TRANSFER:
            raise Fail(f"{left} runs on, process {found[0]}")
        if time.monotonic() - since > 1 and said != left:
            print(f"dev: waiting for {left}, process {found[0]}", flush=True)
            said = left
        time.sleep(0.2)


def read(own):
    """What the file of the agent with this id has, {} without one."""
    with contextlib.suppress(OSError, ValueError):
        entry = json.loads((OPEN / f"{own}.json").read_text())
        return entry if isinstance(entry, dict) else {}
    return {}


def move(new_session, old="", new=""):
    """Have each entry be of the session new_session(entry) names, where it names one, whose folder was at old and is at new."""
    for file in OPEN.glob("*.json"):
        if (entry := read(file.stem)).get("id") and (name := new_session(entry)):
            folder = entry.get("folder") or ""
            if old and f"{folder}/".startswith(f"{old}/"):
                entry = {**entry, "folder": new + folder[len(old):]}
            write({**entry, "worktree": name})


def write(entry):
    """Put entry in its agent's file, whole or not at all, and on the disk itself before this returns. Not being able to is no
    reason for an agent not to run."""
    with contextlib.suppress(OSError):
        OPEN.mkdir(mode=0o700, parents=True, exist_ok=True)
        file = OPEN / f"{entry['id']}.json"
        put(file, {"time": time.strftime(TIME), **entry}, file.with_name(f"{file.name}.{os.getpid()}-{threading.get_ident()}"))


def follow(name, args, stopped):
    """Keep the file of the agent that runs as name in herdr-core until it ends, stopped, an event, is set, or herdr-core says
    nothing more: False then, None when it never said how the agent is, else True."""
    look, left = None, ("", 0)
    for event in hc_events(name, EVERY):
        if stopped.is_set():
            return True
        kind, data = event.get("type"), event.get("data") or {}
        if kind == "snapshot":
            terminal, known = data, time.monotonic()
            labels = terminal.get("labels") or {}
            if not (own := labels.get("dev.id")):
                return True
            before = read(own)
            entry = {"id": own, "ref": name, "kind": labels.get("dev.kind", ""), "worktree": labels.get("dev.session", ""),
                     "folder": terminal.get("cwd", ""), "args": args if args is not None else before.get("args")}
            kept = {key: before.get(key) for key in ("session", "why", "last", "ended", "turn", "state")}
            if not before or before.get("ended"):  # Started just now, or again, by dev wt rename.
                kept = {"session": None, "why": "starting", "last": last_of(before), "ended": None, "turn": None, "state": agent_word(terminal)}
            look, judge = looks(entry["kind"], kept["session"]), Judge(kept)
        elif look is None:
            continue  # herdr-core has not said how it is yet.
        elif kind == "finished":
            ended = {"time": time.strftime(TIME), **{key: data.get(key) for key in ("reason", "exit_code", "signal")}}
            write({**entry, **kept, "ended": ended, **(
                {"state": left[0]} if kept["state"] not in ("working", "blocked") and time.monotonic() - left[1] < STOPPING else {})})
            if data.get("reason") == "exited" and (data.get("exit_code") in (0, 130) or data.get("signal") == 2):
                start_forgetting(entry["id"])
            return True
        elif kind == "title":
            terminal["title"] = data.get("title")
        elif kind == "status":
            if (doing := agent_word(terminal)) in ("working", "blocked"):
                left = doing, time.monotonic()
            if data.get("status"):  # Claude Code and Codex take it back as they end.
                terminal["status"] = data["status"]
        elif kind == "turn":
            terminal["turn"] = data.get("turn")
        elif kind == "labels" and "dev.session" in (data.get("labels") or {}):
            entry["worktree"] = data["labels"]["dev.session"]
        session, why, offer = judge(terminal, look(terminal, entry["args"]))
        if why != "starting":
            known = time.monotonic()
        elif kept["why"] != "starting" and time.monotonic() - known < ENDING:
            continue
        if session is None and kind not in (None, "snapshot"):
            continue  # As for a moment while Codex goes from one to another; it is said if it is still so in a second.
        last = last_of(read(entry["id"])) if session is None else None
        if offer and offer != (last or {}).get("session"):
            last = {"session": offer, "time": time.strftime(TIME)}
        now = {"session": session, "why": why, "last": last, "ended": None, "turn": terminal.get("turn") or 0 if session == "" else None,
               "state": agent_word(terminal)}
        if {**entry, **now} != {key: value for key, value in read(entry["id"]).items() if key != "time"}:
            write({**entry, **now})
        kept = now
    return False if look else None


def lost(name):
    """Have the file of the agent name say that nothing is certain any more, as nobody follows it."""
    for file in OPEN.glob("*.json"):
        if (entry := read(file.stem)).get("ref") == name and entry.get("session") is not None and not entry.get("ended"):
            write({**entry, "session": None, "why": "lost", "last": last_of(entry)})


def start_forgetting(own):
    """Have the file of the agent with this id go, detached, should it turn out that you quit it."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.Popen([sys.executable, str(ENTRY), "__quit", own], cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def options_file(folder):
    """The file with the options of the agents that ended in the worktree the folder is in, {a conversation: those}, in git's own
    folder for it, with which it goes; None outside one that dev made."""
    at = next((notes for one in (Path(folder), *Path(folder).parents) if (notes := notes_of(one))), None)
    return at and at.with_name("dev-options")


def drop(own):
    """Remove the file of the agent with this id, once the worktree has the options it was started with, for the archive."""
    entry = read(own)
    if entry.get("session") and entry.get("args") and (file := options_file(entry.get("folder") or "/")):
        with contextlib.suppress(OSError, Fail), held("options"):
            put(file, {**read_notes(file), entry["session"]: entry["args"]})
    for file in OPEN.glob(f"{own}.json*"):
        with contextlib.suppress(OSError):
            file.unlink()


def options_known(path):
    """{a conversation: the options its agent was started with} of the worktree at path, as far as anything has them."""
    file = notes_of(path)
    known = read_notes(file.with_name("dev-options")) if file else {}
    for entry in map(read, (file.stem for file in OPEN.glob("*.json"))):
        if entry.get("session") and entry.get("args") and f"{entry.get('folder')}/".startswith(f"{path}/"):
            known[entry["session"]] = entry["args"]
    return known


def settle(name):
    """Do at once what each dev __quit of an agent of the session name still waits to do, as you are there to say that it ends."""
    for _, words in processes().values():
        if words[-2:-1] == ["__quit"] and (entry := read(words[-1])).get("worktree") == name and entry.get("ended"):
            with contextlib.suppress(Fail, HcDown):  # Else all may have ended with herdr-core, and is to come back.
                hc_call("server.status")
                drop(words[-1])


def cmd_quit(own):
    """dev __quit <id>: remove the file of the agent with this id, which ended by itself, unless herdr-core has ended with it or
    soon after, as when the machine goes down, or the agent was started again meanwhile."""
    ended = read(own).get("ended")
    with contextlib.suppress(Fail, HcDown, OSError):
        core = hc_call("server.status")["pid"]
        time.sleep(QUIT)
        if ended and hc_call("server.status")["pid"] == core and read(own).get("ended") == ended:
            drop(own)


def uncovered(agent):
    """What to say of an agent, as live_agents has it, whose conversation nothing keeps, "" of any other: one that a release of
    dev started that kept none, or that runs outside herdr-core, as in a shell whose dev-shell.bash is of before dev had its kind."""
    if agent["ref"]:
        return "" if agent["id"] and read(agent["id"]) else (
            ", has run since before dev kept conversations, so does not come back after a restart until you quit it and start it again")
    return ", runs outside herdr-core, so does not come back after a restart" + (
        " until you quit it and start it in a new window" if agent["kind"] in RESUMED and hc_binary() else "")


def cmd_uncovered():
    """dev __uncovered: once a release is installed, say which agents that run it does not bring back."""
    with contextlib.suppress(Fail, HcDown):
        which = [agent for agents in live_agents(Titles()).values() for agent in agents if uncovered(agent)]
        before = sum(bool(agent["ref"]) for agent in which)
        why = [*([f"{before} that ran already before dev kept conversations"] if before else []),
               *([f"{len(which) - before} that dev did not start in herdr-core"] if len(which) > before else [])]
        if which:
            print(f"dev: agents that cannot come back after a restart: {' and '.join(why)}. "
                  "Quit each and start it again in a new window, and it can; dev wt ls -a -l shows which")


def last_of(entry):
    """{session, time} of the last conversation that was certain by what a file had, None without one."""
    return {"session": entry["session"], "time": entry.get("time")} if entry.get("session") else entry.get("last")


@contextlib.contextmanager
def followed(name, args=None):
    """Keep the file of the agent that runs as name in herdr-core during the with block, and until it is written that the agent
    ended, if it did. args are the options it was started with, where they are known."""
    def run():
        since = time.monotonic()
        while not stopped.is_set():
            with contextlib.suppress(Exception):  # Whatever it is, the next look may do; and the agent runs on.
                if said := follow(name, args, stopped):
                    return
                since = since if said is None else time.monotonic()
            if time.monotonic() - since > ENDING:
                lost(name)
            stopped.wait(1)

    stopped = threading.Event()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield lambda: thread.join(2)
    finally:
        stopped.set()
