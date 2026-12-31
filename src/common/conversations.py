"""Which conversation each agent dev started is in, on disk by the time the machine goes down: DATA/conversations/<the agent's
id>.json, written by the dev that has a pane on the agent, each time it changes. JSON:

  time      when it was written
  id, ref, kind, worktree, folder    the agent's, as the labels of its terminal have them; folder is where it was started
  args      the options it was started with, without the prompt; null when they are not known
  session   the id of its conversation; "" while nothing was said in it, and there is nothing to resume; null when nothing tells
            for certain which it is
  why       for null, the reason:
              starting    the agent has not said yet
              background  Claude Code moved it to a process of its own in the background, and may show any of those
              list        it was started with its list of conversations, and may show that still
              fork        it is a copy of another conversation, in which nothing was said yet, and which is not on disk
              title       Codex's terminal title does not have the id
              kind        Codex has it for something dev does not know
              elsewhere   Antigravity shows one that another Antigravity has open
              server      Antigravity runs on a server that several share
              plugin      OpenCode runs without dev's plugin, which would say it
              unknown     dev cannot tell for this kind of agent
  last      for null, {session, time} of the one to offer, if any, not to take for the one it is in: the last that was certain,
            or for "background" the one Claude Code's records have as shown
  ended     null, or {time, reason, exit_code, signal} as herdr-core has them, once it was ended: by dev close, a signal, the
            machine going down. One that you quit has no file any more.

A file without ended is of an agent that runs, or did when all went down; herdr-core tells which, by the id."""

import contextlib
import fcntl
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from common.agents import TIME, HcDown, hc_agents, hc_events, options_of, parts_of, returns
from common.names import (
    Titles, agy_folders, agy_open, claude_home, claude_session, codex_home, codex_log, codex_meta, codex_shown, kind_in, opencode_db,
    opencode_sessions, opencode_shown,
)
from common.renames import notes_of, read_notes
from common.runtime import DATA, Fail, commandline, processes, put, same

OPEN = DATA / "conversations"
EVERY = 1  # Seconds between two looks at what no event of herdr-core tells.
# Both agents take away what tells their conversation as they end, also when the machine goes down, and end some seconds later
# at most, or after hooks of yours. So long what was known holds.
ENDING = 15
# What Codex's terminal title has unless you set it, by its names for them.
TITLE = ["activity", "thread-name", "project-name"]


def title_with_id(args):
    """What codex is to be started with besides args for its terminal title to end in the id of the conversation on its screen;
    nothing where you turned the title off, or where dev cannot tell what you set."""
    if any("terminal_title" in word for word in args):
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


class Claude:
    """Reads Claude Code's own record of its process, sessions/<pid>.json."""

    def __init__(self, _=None):
        self.pid, self.spoken = None, set()

    def record(self, terminal):
        """The record of the agent in the terminal, {} without one."""
        read = lambda pid: claude_session(pid, terminal["created_ms"])
        if own := read(self.pid or terminal["pid"]):
            return own
        if not claude_home().joinpath("sessions").is_dir():
            return {}
        self.pid = next(filter(read, under(terminal, "claude")), None)
        return read(self.pid) if self.pid else {}

    def __call__(self, terminal, args):
        """(session, why, the one to offer when the session is not certain) of the agent in the terminal, as the file has them."""
        own = self.record(terminal)
        if not own:
            return None, "starting", ""
        if own.get("parkedJobId"):
            return None, "background", self.shown()
        session = own["sessionId"]
        said = session in self.spoken or [said_in(log) for log in claude_home().glob(f"projects/*/{session}.jsonl")]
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

    @staticmethod
    def shown():
        """The conversation in the background that some terminal shows, "" for none and for several. Whether it is this one's
        nothing says."""
        found = []
        for file in claude_home().glob("sessions/*.json"):
            with contextlib.suppress(OSError, ValueError, AttributeError, KeyError):
                own = json.loads(file.read_text())
                if own.get("kind") == "bg" and not own.get("unwatched") and not own.get("spare"):
                    os.kill(own["pid"], 0)
                    found.append(own["sessionId"])
        return found[0] if len(found) == 1 else ""


def codex(terminal, args):
    """As Claude has it, of the Codex in the terminal, by the id in its title and its files."""
    if not (session := codex_shown(terminal.get("title"))):
        return None, "title" if terminal.get("title") else "starting", ""
    home, seen = codex_home(), set()
    if not codex_log(home, session):
        return "", "", ""
    while log := codex_log(home, session):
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
        self.pid, self.seen = None, bool(before)

    def __call__(self, terminal, args):
        self.pid = self.pid or next(iter(under(terminal, "agy")), None)
        shown, loaded = agy_open(self.pid) if self.pid else (set(), set())
        if len(shown) == 1:
            self.seen = True
            return next(iter(shown)), "", ""
        options, command = options_of("agy", args or [])
        if options & {"--server", "--remote-agent"}:
            return None, "server", ""
        if loaded:
            return None, "elsewhere", next(iter(loaded)) if len(loaded) == 1 else ""
        # It shows one from the first prompt on, so without one it ends, or has not opened the one it was to go on with.
        if not self.pid or self.seen or options & {"-c", "--continue", "--conversation", "-r", "--resume"}:
            return None, "starting", ""
        return (None, "list", "") if command == "agentview" else ("", "", "")


class OpenCode:
    """Reads what dev's plugin in OpenCode reports. before is as Agy has it."""

    def __init__(self, before=None):
        self.seen, self.since = before is not None, time.monotonic()

    def __call__(self, terminal, args):
        shown = opencode_shown(terminal)
        if shown is None:
            silent = terminal.get("status") is None and time.monotonic() - self.since > ENDING
            return None, "plugin" if silent and not self.seen else "starting", ""
        if not shown and not self.seen and options_of("opencode", args or [])[0] & {"-c", "--continue", "-s", "--session"}:
            return None, "starting", ""  # It has not opened the one it was to go on with.
        self.seen = self.seen or bool(shown)
        return shown, "", ""


def looks(kind, before=None):
    """What tells the conversation of an agent of this kind, called with its terminal and options."""
    return {"claude": Claude, "codex": lambda _: codex, "agy": Agy, "opencode": OpenCode}.get(
        kind, lambda _: lambda *_: (None, "unknown", ""))(before)


def now_in(agent):
    """(session, why, the one to offer) as the file has them, of the running agent, as live_agents has it."""
    look = looks(agent["kind"], read(agent["id"]).get("session"))
    found = look(agent["terminal"], returns(agent["terminal"]).get("args"))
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
    """(the folder in which the agent would go on with the session, where the worktree at path was before a dev rename; the one
    that is now), None when it goes on where it is started, as most do."""
    if kind == "opencode":
        at = [opencode_folder(session)]
    elif kind == "agy":
        at = Titles().read(Titles.AGY / "conversation_summaries.db", agy_folders, {}).get(session, [])
    else:
        return None
    was = read_notes(notes_of(path)).get("folders", []) if notes_of(path) else []
    return next(((folder, str(path) + folder[len(old):]) for old in was for folder in at
                 if not same(old, path) and f"{folder}/".startswith(f"{old}/")), None)


def take_along(kind, session, path):
    """Have OpenCode go on with the session in the worktree at path also after a dev rename. Fail when it would not."""
    if kind != "opencode" or not (behind := left_behind(kind, session, path)):
        return
    was, folder = behind
    print(f"dev: OpenCode takes its session along to {folder}, which can take some seconds", flush=True)
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired), \
            tempfile.TemporaryDirectory(dir=DATA) as kept:  # With its own commands, as the database is its own.
        file = Path(kept) / f"{session}.json"
        with file.open("w") as out:
            subprocess.run(["opencode", "export", "--pure", session], stdout=out, stderr=subprocess.DEVNULL, cwd=path, timeout=120)
        said = json.loads(file.read_text())
        said["info"]["directory"] = folder
        file.write_text(json.dumps(said))
        subprocess.run(["opencode", "import", "--pure", str(file)], capture_output=True, cwd=path, timeout=120)
    if left_behind(kind, session, path):
        raise Fail(f"OpenCode has its session in {was} still, where the worktree was, and did not take it over to {folder}")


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
                    return "a Claude Code in the background" if with_it.get("kind") == "bg" else f"another Claude Code, process {file.stem}"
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
        for pid, (_, words) in processes().items():
            if session in words and kind_in(words) == "opencode" and pid not in {str(t["pid"]) for t in hc_agents()}:
                return f"another OpenCode, process {pid}"
    return ""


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
    """Keep the file of the agent that runs as name in herdr-core until it ends or stopped, an event, is set."""
    terminal, look, entry, known = {}, None, {}, time.monotonic()
    for event in hc_events(name, EVERY):
        if stopped.is_set():
            return
        kind, data = event.get("type"), event.get("data") or {}
        if kind == "snapshot":
            terminal = data
            labels = terminal.get("labels") or {}
            if not (own := labels.get("dev.id")):
                return
            before = read(own)
            entry = {"id": own, "ref": name, "kind": labels.get("dev.kind", ""), "worktree": labels.get("dev.session", ""),
                     "folder": terminal.get("cwd", ""), "args": args if args is not None else before.get("args")}
            kept = {key: before.get(key) for key in ("session", "why", "last", "ended")}
            if not before or before.get("ended"):  # Started just now, or again, by dev rename.
                kept = {"session": None, "why": "starting", "last": last_of(before), "ended": None}
            look = looks(entry["kind"], kept["session"])
        elif kind == "finished":
            quit_ = data.get("reason") == "exited" and (data.get("exit_code") in (0, 130) or data.get("signal") == 2)
            if quit_:
                with contextlib.suppress(OSError):
                    (OPEN / f"{entry['id']}.json").unlink()
            else:
                write({**entry, **kept, "ended": {"time": time.strftime(TIME), **{
                    key: data.get(key) for key in ("reason", "exit_code", "signal")}}})
            return
        elif kind == "title":
            terminal["title"] = data.get("title")
        elif kind == "status":
            terminal["status"] = data.get("status")
        elif kind == "labels" and "dev.session" in (data.get("labels") or {}):
            entry["worktree"] = data["labels"]["dev.session"]
        session, why, offer = look(terminal, entry["args"])
        if why != "starting":
            known = time.monotonic()
        elif kept["why"] != "starting" and time.monotonic() - known < ENDING:
            continue
        if session is None and kind not in (None, "snapshot"):
            continue  # As for a moment while Codex goes from one to another; it is said if it is still so in a second.
        last = last_of(read(entry["id"])) if session is None else None
        if offer and offer != (last or {}).get("session"):
            last = {"session": offer, "time": time.strftime(TIME)}
        now = {"session": session, "why": why, "last": last, "ended": None}
        if {**entry, **now} != {key: value for key, value in read(entry["id"]).items() if key != "time"}:
            write({**entry, **now})
        kept = now


def last_of(entry):
    """{session, time} of the last conversation that was certain by what a file had, None without one."""
    return {"session": entry["session"], "time": entry.get("time")} if entry.get("session") else entry.get("last")


@contextlib.contextmanager
def followed(name, args=None):
    """Keep the file of the agent that runs as name in herdr-core during the with block, and until it is written that the agent
    ended, if it did. args are the options it was started with, where they are known."""
    def run():
        with contextlib.suppress(Fail, HcDown, OSError, ValueError, KeyError, TypeError):
            follow(name, args, stopped)

    stopped = threading.Event()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield lambda: thread.join(2)
    finally:
        stopped.set()
