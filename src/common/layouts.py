"""What each session dev made has open, on disk by the time it ends, for dev to bring back when it is opened again.

dev __keep saves it, a process of its own that looks at tmux every EVERY seconds while a session of dev's is open there: tmux
tells no program of a cd or of what is started in a pane, and a hook set on a session would take the place of yours. It is in
the file FILE of the folder git has for the worktree, or of the main checkout's .git, which goes where the worktree goes, and
ends with it. JSON:

  time            when it was written
  server, session tmux's and the id of the session there
  folder          the worktree's then; what lies in it is taken to be there still when it has another name since
  windows         [{name, "" while it follows what runs in the window; layout, as tmux has it; active; zoomed; panes}], in order
                  and panes [{pane, its id in tmux; folder; active; and, where there was more than a shell, agent, the id of one,
                  whose conversation common/conversations.py keeps, or ran, the command lines that ran there; back, its mark
                  when dev brought it back}]
  loose           the ids of the agents that ran on without a pane
  restore         what a session before had, not brought back yet nor declined: {mark, time, folder, windows}

What ends as a whole, by tmux kill-session or as the machine goes down, is to be seen in what was there last. So what vanishes
is only taken for closed by you once the rest has been there for SETTLE seconds since."""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import time
from pathlib import Path

from common.agents import HEADLESS, TIME, HcDown, hc_agents, hc_call, parts_of, without_prompts
from common.conversations import OPEN, read as conversation
from common.names import kind_in, program_at
from common.renames import notes_of
from common.runtime import (
    ENTRY, SHELLS, Fail, commandline, held, lock_file, other_release, processes, put, run, same, tmux, unmarked,
)
from common.sessions import is_dev_session
from common.units import in_unit

FILE = "dev-session"
EVERY = 2
SETTLE = 5
SWEEP = 60  # Seconds between two looks for conversations that nothing needs any more.
SCAN = 10  # Seconds between two looks at the processes of panes in which something is written.
MARK = r"[0-9a-f]{8}\.\d+\.\d+"  # Of a pane dev brings back, on its command line: that of the restore, its window, its place.
# What only runs the command it is given.
RUNNERS = {"env", "timeout", "nice", "nohup", "sudo", "time", "stdbuf", "npx", "bunx", "caffeinate", "setsid", "exec"}
FIELDS = ("session_id", "session_name", "window_id", "window_name", "automatic-rename", "window_layout", "window_active",
          "window_zoomed_flag", "pane_id", "pane_pid", "pane_active", "pid", "start_time", "pane_current_command",
          "window_activity", "session_path", "pane_current_path", "pane_start_command")


def file_of(path):
    """The file for the checkout at path; None where git has none."""
    if notes := notes_of(path):
        return notes.with_name(FILE)
    return git / FILE if (git := Path(path) / ".git").is_dir() else None


def read(path):
    """What is saved for the checkout at path, {} without anything."""
    with contextlib.suppress(OSError, ValueError, AttributeError):
        saved = json.loads(file_of(path).read_text())
        return saved if isinstance(saved, dict) else {}
    return {}


@contextlib.contextmanager
def changed(path):
    """What is saved for the checkout at path, to be changed in the with block, after which it is written, if it did."""
    with held("layouts"):
        saved = read(path)
        before = json.dumps(saved)
        yield saved
        if json.dumps(saved) != before and (file := file_of(path)):
            if saved.keys() & {"windows", "restore"}:
                saved["time"] = time.strftime(TIME)
                put(file, saved)
            else:
                with contextlib.suppress(FileNotFoundError):
                    file.unlink()


def without_prompt(words):
    """A command line, given as its words, without what an agent in it is asked, which is nobody else's to read."""
    at = 0
    while at < len(words) and (Path(words[at]).name in RUNNERS or at and re.match(r"-|\w+=|[\d.]+[smhd]?$", words[at])):
        at += 1
    if not (kind := kind_in(words[at:])):
        return words
    parts = parts_of(kind, words[at + program_at(words[at:]) + 1:])
    first = [said[0] for names, said in parts if not names][:1]  # exec, say.
    return [*words[:at], kind, *(first if {*first} & HEADLESS.get(kind, set()) else []), *without_prompts(kind, words[at + program_at(words[at:]) + 1:])]


def is_devs(words):
    """Whether a command line, given as its words, is of dev itself."""
    return any(Path(word).name == "dev" for word in words[program_at(words):][:1])


class Look:
    """The sessions dev made as tmux has them now, sessions, {the id of each: {full, folder, server, windows}}; None without a
    tmux server. raw has all of it but when something was last written in a window, which active has."""

    def __init__(self):
        out = tmux("list-panes", "-a", "-F", "\t".join(f"#{{{field}}}" for field in FIELDS), check=False)
        self.sessions, self.raw, self.active, self.commands = None if out.returncode else {}, [], [], None
        for line in out.stdout.splitlines() if out.returncode == 0 else ():
            row = dict(zip(FIELDS, line.split("\t", len(FIELDS) - 1)))
            if len(row) < len(FIELDS) - 2 or not is_dev_session(row["session_name"]):
                continue  # The latter also that of a browser's terminal, which has the windows of one of dev's.
            self.active.append(row.pop("window_activity"))
            self.raw.append(row)
            one = self.sessions.setdefault(row["session_id"], {
                "full": row["session_name"], "folder": row["session_path"], "server": f"{row['pid']}-{row['start_time']}", "windows": {}})
            one["windows"].setdefault(row["window_id"], []).append(row)

    def scan(self):
        """Look at what runs in the panes."""
        self.commands, self.children = {}, {}
        for pid, (parent, words) in processes().items():
            self.commands[pid] = words
            self.children.setdefault(parent, []).append(pid)

    def shown(self, pid):
        """The name in herdr-core of the agent that a process under pid, or that itself, shows, "" without one."""
        under = [pid]
        for one in under:
            words = self.commands.get(one, [])
            if len(words) > 2 and Path(words[0]).name == "herdr-core" and words[1] == "attach":
                return words[2]
            under += self.children.get(one, [])
        return ""

    def programs(self, pid):
        """The processes that run in the pane, or in the shell there, that is the process pid."""
        words = self.commands.get(pid) or [""]
        shell = Path(words[0]).name.lstrip("-") in SHELLS and not [word for word in words[1:] if not word.startswith("-")]
        if shell:
            return [one for child in self.children.get(pid, []) for one in self.programs(child)]
        return [] if is_devs(words) or Path(words[0]).name.startswith("tmux") else [pid]


class Keeper:
    """Tells what a Look has as it is saved. A program counts once it was there twice, as most that you type end at once."""

    def __init__(self):
        self.seen = set()

    def windows(self, look, one, saved, agents, at_once=False):
        """The windows of one, a session of the look, given what is saved for it and agents, {the name in herdr-core: the id}
        of those whose conversation is kept. At once, what a pane runs counts at first sight."""
        same_one = saved.get("server") == one["server"]
        before = {pane["pane"]: pane for window in saved.get("windows", []) for pane in window["panes"]} if same_one else {}
        marked = {f"{saved['restore']['mark']}.{w}.{p}": pane for w, window in enumerate(saved["restore"]["windows"])
                  for p, pane in enumerate(window["panes"])} if saved.get("restore") else {}
        marked.update({pane["back"]: pane for pane in before.values() if pane.get("back")})
        found = []
        for rows in one["windows"].values():
            order = re.findall(r"\d+x\d+,\d+,\d+,(\d+)", rows[0]["window_layout"])
            place = {f"%{number}": at for at, number in enumerate(order)}
            panes = [self.pane(look, row, before.get(row["pane_id"], {}), marked, agents, at_once)
                     for row in sorted(rows, key=lambda row: place.get(row["pane_id"], 0))]
            found.append({"name": "" if rows[0]["automatic-rename"] == "1" else rows[0]["window_name"], "layout": rows[0]["window_layout"],
                          "active": rows[0]["window_active"] == "1", "zoomed": rows[0]["window_zoomed_flag"] == "1", "panes": panes})
        return found

    def pane(self, look, row, before, marked, agents, at_once):
        pid, mark = row["pane_pid"], re.search(rf" __back .* ({MARK})\W*$", row.get("pane_start_command", ""))
        pane = {"pane": row["pane_id"], "folder": row.get("pane_current_path", ""), "active": row["pane_active"] == "1"}
        if mark:
            pane["back"] = mark[1]
            words = look.commands.get(pid, [])
            if "__back" in words or Path((words or ["tmux"])[0]).name.startswith("tmux"):  # It has not come to its shell yet.
                what = marked.get(mark[1], {})
                return {**pane, **{key: what[key] for key in ("agent", "ran", "folder") if key in what}}
        if own := agents.get(look.shown(pid)):
            return {**pane, "agent": own}
        programs = look.programs(pid)
        ran = [shlex.join(without_prompt(words)) for one in programs if (at_once or one in self.seen)
               and (words := list(filter(None, commandline(one))))]
        self.seen.update(programs)
        if not ran and (own := before.get("agent")) and conversation(own):
            return {**pane, "agent": own}  # It was ended, but not by you, who would have quit it; and you went on with nothing else.
        return {**pane, **({"ran": ran} if ran else {})}

    def saved_as(self, look, one, saved, at_once=False):
        """All that is to be saved for one, as windows has it."""
        kept = conversations_of(one["full"][3:])
        agents = {entry["ref"]: entry["id"] for entry in sorted(kept["all"], key=lambda entry: str(entry.get("time")))}
        windows = self.windows(look, one, saved, agents, at_once)
        shown = {agents.get(look.shown(row["pane_pid"])) for row in look.raw}
        loose = [own for own in kept["running"] if own not in shown | {*agents_in(windows)}]
        if loose:
            live = running()
            loose = [own for own in loose if own in (saved.get("loose", []) if live is None else live)]
        return {"server": one["server"], "folder": one["folder"], "windows": windows, "loose": loose}


def running():
    """The ids of the agents that run; None when herdr-core does not say, as when it is down and they ended with it."""
    try:
        hc_call("server.status", timeout=5)
        return {terminal["labels"].get("dev.id") for terminal in hc_agents()}
    except (Fail, HcDown):
        return None


def conversations_of(name):
    """{all: the entries of common/conversations.py for all agents, running: the ids of those of the session name without an end}"""
    entries = []
    with contextlib.suppress(OSError):
        entries = [entry for file in sorted(OPEN.glob("*.json")) if (entry := conversation(file.stem)).get("ref") and entry.get("id")]
    return {"all": entries, "running": [entry["id"] for entry in entries if entry.get("worktree") == name and not entry.get("ended")]}


def agents_in(windows):
    return [pane["agent"] for window in windows for pane in window["panes"] if pane.get("agent")]


def says(windows, folder):
    """Whether windows are more than shells in the folder, each in a window you gave no name."""
    panes = [pane for window in windows for pane in window["panes"]]
    return any(window.get("name") or len(window["panes"]) > 1 for window in windows) or any(pane.get("agent") or pane.get("ran") or not same(pane["folder"] or folder, folder) for pane in panes)


def within(folder, root, path):
    """The folder, or where it is by now when it was in root, which is at path since."""
    return str(path) + folder[len(root):] if root and f"{folder}/".startswith(f"{root}/") else folder


def pending(path, opened):
    """What there is to bring back in the checkout at path, as restore of the file has it, None for nothing; opened is whether
    its session is open, whose own windows are then none of it. An agent that you quit is a shell, and what lay in the folder the
    worktree had lies in the one it has."""
    saved = read(path)
    left, last = saved.get("restore"), saved if not opened and saved.get("windows") else None
    if last and not last.get("loose") and not says(last["windows"], last.get("folder", "")):
        last = None
    if not (left or last):
        return None
    windows = [*last["windows"], *({"name": "", "layout": "", "active": False, "zoomed": False, "panes": [
        {"folder": conversation(own).get("folder", ""), "active": True, "agent": own}]} for own in last.get("loose", []))] if last else []
    # What was brought back in part, and is in the session that has ended since, is not to come twice.
    for number, window in enumerate(left["windows"] if left else []):
        of_it = lambda pane: pane.get("back", "").startswith(f"{left['mark']}.{number}.")
        if sum(of_it(pane) for one in windows for pane in one["panes"]) != len(window["panes"]):
            windows = [one for one in windows if not any(map(of_it, one["panes"]))] + [window]
        else:  # What comes last, once its panes are there.
            windows = [{**one, **{key: window[key] for key in ("layout", "active", "zoomed")}} if any(map(of_it, one["panes"])) else one
                       for one in windows]
    seen, found = set(), []
    for window in windows:
        root, panes = (left if left and any(window is one for one in left["windows"]) else last).get("folder"), []
        for pane in window["panes"]:
            pane = {key: value for key, value in pane.items() if key in ("folder", "active", "agent", "ran")}
            if (own := pane.get("agent")) and (own in seen or not conversation(own)):
                del pane["agent"]
            seen.add(own)
            panes.append({**pane, "folder": within(pane["folder"], root, path)})
        found.append({**window, "panes": panes})
    if left and not last:  # Its marks hold, by which what is there already is known.
        return {**left, "folder": str(path), "windows": found}
    if not says(found, path):
        return None
    return {"mark": secrets.token_hex(4), "time": saved.get("time"), "folder": str(path), "windows": found}


def take(path):
    """Have what is to be brought back wait in the file, as a session is made for the checkout at path, which gets windows of its
    own; that, None for nothing."""
    with changed(path) as saved:
        waits = pending(path, False)
        saved.clear()
        if waits:
            saved["restore"] = waits
    return waits


def save(full, done=False):
    """Save what the session full has open now, without waiting for what vanished; done lets what waited to be brought back go."""
    look = Look()
    one, own = next(((one, own) for own, one in (look.sessions or {}).items() if one["full"] == full), (None, ""))
    if one:
        look.scan()
        with changed(one["folder"]) as saved:
            now = Keeper().saved_as(look, one, saved, at_once=True)
            saved.update({**now, "session": own})
            if done:
                saved.pop("restore", None)


def forget(name, path):
    """Remove what is kept of the conversations of the session name, once nothing is to be brought back for it, but for those
    of agents that run or are in what is saved for the checkout at path."""
    kept = {terminal["labels"].get("dev.id") for terminal in hc_agents()}
    saved = read(path) if path else {}
    kept |= {*agents_in(saved.get("windows", [])), *saved.get("loose", []), *agents_in((saved.get("restore") or {}).get("windows", []))}
    for entry in conversations_of(name)["all"]:
        if entry.get("worktree") == name and entry["id"] not in kept:
            for file in OPEN.glob(f"{entry['id']}.json*"):
                with contextlib.suppress(OSError):
                    file.unlink()


def rows(windows):
    """What tells whether windows have changed: they themselves but for the checksum of a layout."""
    return json.dumps([{**window, "layout": window["layout"].partition(",")[2]} for window in windows])


def vanished(before, now):
    """Whether a pane, or what ran in it, that was in the windows before is not in those now."""
    there = {pane["pane"]: pane for window in now for pane in window["panes"]}
    return any(pane["pane"] not in there or pane.get("ran") and not (there[pane["pane"]].get("ran") or there[pane["pane"]].get("agent"))
               for window in before for pane in window["panes"])


class Saving:
    """The state of dev __keep between two looks."""

    def __init__(self):
        self.keeper, self.last, self.scanned, self.waiting = Keeper(), (None, None), 0, {}
        self.swept = time.monotonic()
        self.once_more = False  # After a change, for a program to be seen twice.

    def step(self):
        """Look, and save what changed; whether a session of dev's is open."""
        look, now = Look(), time.monotonic()
        if look.sessions is None:  # The server is gone, and all ended with it.
            self.waiting = {}
            return False
        kept = OPEN.stat().st_mtime_ns if OPEN.is_dir() else 0
        said = json.dumps(look.raw), kept
        fresh = said != self.last[0]
        if fresh or self.once_more or look.active != self.last[1] and now - self.scanned >= SCAN or self.waiting:
            look.scan()
            self.scanned, self.last, self.once_more = now, (said, look.active), fresh
            for own, one in look.sessions.items():
                with contextlib.suppress(OSError, Fail, KeyError, TypeError):  # Of the others all the same.
                    self.session(look, own, one, now)
            for own in [own for own in self.waiting if own not in look.sessions]:  # Ended, but not with the server.
                folder, state, since, before = self.waiting[own]
                if now - since >= SETTLE:
                    del self.waiting[own]
                    with contextlib.suppress(OSError), changed(folder) as saved:
                        if saved == before:  # Else dev close has saved it, or it waits to be brought back.
                            saved.update(state)
            self.keeper.seen &= look.commands.keys()
        if now - self.swept >= SWEEP and not self.waiting:
            self.swept = now
            for one in look.sessions.values():  # As of an agent that ended without a pane, or in one where you went on.
                with contextlib.suppress(OSError, Fail):  # When herdr-core does not say which run, the next time.
                    forget(one["full"][3:], one["folder"])
        return bool(look.sessions)

    def session(self, look, own, one, now):
        if not os.path.isdir(one["folder"]):
            return
        saved = read(one["folder"])
        if saved.get("windows") and (saved.get("server"), saved.get("session")) != (one["server"], own):
            take(one["folder"])  # That of a session before, for which nothing took it.
            saved = read(one["folder"])
        state = self.keeper.saved_as(look, one, saved)
        if saved.get("windows") and vanished(saved["windows"], state["windows"]):
            _, waits, since, _ = self.waiting.get(own, (None, None, now, None))
            fewer = waits is None or vanished(waits["windows"], state["windows"])
            self.waiting[own] = one["folder"], {**state, "session": own}, now if fewer else since, saved
            if fewer or now - since < SETTLE:
                return
        self.waiting.pop(own, None)
        if saved.get("windows") and rows(saved["windows"]) == rows(state["windows"]) and saved.get("loose") == state["loose"] \
                and saved.get("folder") == state["folder"]:
            return
        with changed(one["folder"]) as saved:
            saved.update({**state, "session": own})


def lock_for_keeping():
    """The lock that dev __keep holds for the tmux server it looks at; None without one."""
    where = tmux("display-message", "-p", "#{socket_path}", check=False).stdout.strip()
    return lock_file(f"keep-{hashlib.sha256(where.encode()).hexdigest()[:8]}") if where else None


def start_keeping():
    """Start dev __keep unless it runs, detached and in a unit of its own, as start_server does the share server."""
    if not (lock := lock_for_keeping()):
        return
    with open(lock) as file:
        try:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return
    env = {key: value for key, value in unmarked().items() if key != "TMUX_PANE"}
    subprocess.run(in_unit(f"keep-{secrets.token_hex(4)}", [sys.executable, str(ENTRY), "__keep"]), cwd="/", env=env,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def cmd_keep(check=False):
    """dev __keep: save what dev's sessions have open for as long as there is one. check has it only look once, by which the one
    of another release tells whether this one can take over."""
    if check:
        Look().scan()
        return
    version = re.search(r"(\d+)\.(\d+)", run("tmux", "-V", check=False).stdout)  # A build of the next one, tmux next-3.8, has one too.
    if version and tuple(map(int, version.groups())) < (3, 2) or not (lock := lock_for_keeping()) or os.fork():
        return
    with open(lock, "a") as file:
        saving, open_, tried = Saving(), True, None
        while open_:
            deadline = time.monotonic() + 1  # One that looks whether it is held holds it for an instant.
            while True:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        return
                    time.sleep(0.05)
            while True:
                try:
                    if not (saving.step() or saving.waiting):
                        break
                except (OSError, Fail, ValueError, subprocess.SubprocessError):
                    pass  # As with a full disk; the next look may do.
                time.sleep(EVERY)
                if (dev := other_release()) and dev != tried:
                    tried = dev
                    with contextlib.suppress(OSError, subprocess.SubprocessError):  # One that cannot run is not taken.
                        if not subprocess.run([sys.executable, str(dev), "__keep", "--check"], capture_output=True, timeout=30).returncode:
                            os.execv(sys.executable, [sys.executable, str(dev), "__keep"])
            # Free first, then a last look: whoever made a session meanwhile found this one running.
            fcntl.flock(file, fcntl.LOCK_UN)
            open_ = bool(Look().sessions)
