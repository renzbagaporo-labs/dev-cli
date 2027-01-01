"""dev's tmux sessions: finding, making and ending them, what runs in them, and picking one with fzf."""

import contextlib
import functools
import os
import re
import string
import subprocess
import sys
from pathlib import Path

from common.repositories import foreign, repo
from common.runtime import BROWSER, SHELLS, WORKTREES, Fail, commandline, held, ident, parents, run, same, slug, tmux, unmarked

def session(main, path):
    """<repo> for the main checkout, whose branch changes; <repo>/<name> otherwise."""
    return slug(repo(main)) if same(path, main) else f"{slug(repo(main))}/{slug(Path(path).name)}"


def sessions():
    out = tmux("list-sessions", "-F", "#{session_name}", check=False).stdout
    return out.splitlines()


def is_dev_session(full):
    """Whether full is a session name as dev makes it, "<key> <name>", the key as free_key gives it."""
    return full[:1] == "d" and full[1:2].isalnum() and full[2:3] == " "


looked = []  # Whether this dev has looked for dev __keep.


def dev_sessions():
    """[(full, name, path)] for the open sessions dev made, "<key> <name>", with the folder each started in."""
    out = tmux("list-sessions", "-F", "#{session_name}\t#{session_path}", check=False).stdout
    found = []
    for line in out.splitlines():
        full, _, path = line.partition("\t")
        if is_dev_session(full):
            found.append((full, full[3:], path))
    if found and not looked:  # Should the one that saves what they have open have been killed.
        from common.layouts import start_keeping  # Which imports this.
        looked.append(True)
        start_keeping()
    return found


def client_session():
    """The session dev runs in, or None outside tmux: its pane's, as TMUX_PANE names it, since a session
    no client is on, an agent's say, would have tmux answer with another client's."""
    if not os.environ.get("TMUX"):
        return None
    if os.environ.get("TMUX_PANE"):
        return pane_session(os.environ["TMUX_PANE"])
    return tmux("display-message", "-p", "#{client_session}", check=False).stdout.strip() or None


def pane_session(pane):
    """The session the pane is in, or None. A browser's terminal is a session of its own on the same windows, which
    tmux may name instead: then the one dev made among those that share them."""
    out = tmux("display-message", "-p", "-t", pane, "#{session_name}\t#{session_group_list}", check=False).stdout
    name, _, group = out.rstrip("\n").partition("\t")
    return next((s for s in [name, *group.split(",")] if is_dev_session(s)), name) or None


def end_browsers(full):
    """End the browsers' terminals on the session full."""
    out = tmux("list-sessions", "-F", f"#{{{BROWSER}}}\t#{{session_name}}\t#{{session_group_list}}", check=False).stdout
    for browser, name, group in (line.split("\t", 2) for line in out.splitlines()):
        if browser and full in group.split(","):
            tmux("kill-session", "-t", f"={name}", check=False)


def kill_session(full):
    """End the session full. Browsers' terminals on it, which would keep its windows running, first."""
    end_browsers(full)
    tmux("kill-session", "-t", f"={full}", check=False)


def rename_session(full, name, path):
    """Have the session full be called name, with its key and clients, and path its folder, in which its new windows start.
    Browsers' terminals end, as their page is that of the old name."""
    end_browsers(full)
    if full[3:] != name:
        tmux("rename-session", "-t", f"={full}", f"{full[:3]}{name}")
    # Only attaching can set the folder: a client without a screen does, and goes as there is nothing for it to read.
    server = ["-S", os.environ["TMUX"].rsplit(",", 2)[0]] if os.environ.get("TMUX") else []
    for _ in range(5):  # Now and then, on a busy machine, one is gone before tmux did what it asked for.
        with contextlib.suppress(subprocess.TimeoutExpired):
            subprocess.run(["tmux", *server, "-C", "attach-session", "-E", "-r", "-t", f"={full[:3]}{name}", "-c", str(path)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
                           env={key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE")})
        # Before 3.2 tmux does not tell which folder it has.
        if any(own == name and (not at or same(at, path)) for _, own, at in dev_sessions()):
            break
    else:
        raise Fail(f"tmux did not take {path} as the folder of its session {name}")


def clients_of(full):
    """The tmux clients attached to the session full."""
    return tmux("list-clients", "-t", f"={full}", "-F", "#{client_name}", check=False).stdout.split()


def message(text):
    """The tmux command that shows a client text, for ten seconds where tmux can set that."""
    lasts = not tmux("display-message", "-d", "1", "-p", "", check=False).returncode
    return "display-message", *(("-d", "10000") if lasts else ()), plain(text)


def plain(text):
    """text for a tmux message, where # starts a format and #(...) runs a command: a branch may have one."""
    return text.replace("#", "##")


def keyed(name, main=None, opened=None):
    """The session named "<key> <name>", as dev makes it, or None: of opened, by default dev_sessions(). With main, a
    checkout, none of another repository: my.app and my-app give theirs one name."""
    return next((full for full, own, at in (dev_sessions() if opened is None else opened)
                 if own == name and not (main and at and foreign(main, at))), None)


def session_for(main, entry, name):
    """What the session of the worktree entry is called; without one, of what a worktree for name that is gone left."""
    return session(main, entry["worktree"] if entry else ident(name))


def one_name(name, main):
    """Fail when a session of another repository than that of main, a checkout, has the name."""
    if (full := keyed(name)) and not keyed(name, main):
        other = next(at for one, _, at in dev_sessions() if one == full)
        raise Fail(f"tmux session {full} is that of {other}, whose repository gives its sessions the same names; close it first, "
                   "or run dev repo name <name> in one of the two")


def free_key():
    """The first d<char> no session's name starts with, so tmux -t <key> finds only the one given it.

    The d keeps clear of the digits tmux names an unnamed session with, which
    tmux -t would match exactly, before any prefix.
    """
    taken = {s[:2] for s in sessions()}
    key = next((f"d{c}" for c in string.digits + string.ascii_lowercase + string.ascii_uppercase
                if f"d{c}" not in taken), None)
    if not key:
        raise Fail("every session key, d0-d9, da-dz and dA-dZ, is taken; kill a tmux session first")
    return key


def made_session(name, path, begins=lambda waits: ()):
    """The session "<key> <name>", made at path when missing; what one before had open then waits to be brought back, as
    common/layouts.py has it. begins gives, for that or None, what tmux is to have of the first window."""
    from common.layouts import start_keeping, take  # Which imports this.
    one_name(name, path)
    full = keyed(name)
    if not full:
        # The key and the session together, so two dev at once cannot take the same key.
        with held("sessions"):
            full = keyed(name)  # A second dev may have made it meanwhile.
            if not full:
                full = f"{free_key()} {name}"
                more = begins(take(path))
                made = tmux("new-session", "-d", "-s", full, *(() if "-c" in more else ("-c", str(path))), *more, check=False,
                            env=unmarked())
                if not keyed(name):
                    # Say so, rather than print how to attach to a session that is not there.
                    raise Fail(f"tmux could not make the session {full}: {made.stderr.strip() or made.returncode}")
                full = keyed(name)
    start_keeping()
    return full


def pick(lines, what="worktrees", marked=False, note=""):
    """The fields of the line picked, each line a session name, then its fields, tab-separated.

    marked puts ● before the session dev runs in, named in a header too, and ○
    before the other open ones. note is said above the list.
    """
    if not lines:
        raise Fail(f"no {what} to pick from")
    # Without one, fzf waits on the controlling terminal, where nobody sees it.
    if not sys.stdin.isatty():
        raise Fail("the picker needs a terminal; name the branch instead")
    options, head = [], []
    if marked:
        opened = dev_sessions()
        here = client_session()
        current = next((name for full, name, _ in opened if full == here), None)
        others = {name for _, name, _ in opened} - {current}
        lines = [f"{'●' if name == current else '○' if name in others else ' '} {line}"
                 for line, name in ((line, line.partition("\t")[0]) for line in lines)]
        if current:
            head = [f"● current: {current}   ○ open"]
    if head := [*head, *filter(None, [note])]:
        options = ["--header", "\n".join(head)]
    try:
        result = subprocess.run(["fzf", "--delimiter", "\t", "--with-nth", "1,2", *options],
                                input="\n".join(lines) + "\n", stdout=subprocess.PIPE, encoding="utf-8")
    except FileNotFoundError:
        raise Fail("fzf is not installed")
    if result.returncode in (1, 130):  # no match, or cancelled
        return None
    if result.returncode:
        raise Fail(f"fzf exited {result.returncode}")
    choice = result.stdout.strip("\n")
    if marked:
        choice = choice[2:]
    return choice.split("\t") if choice else None


def busy_panes(full, commands=False, besides=()):
    """[(window.pane, what runs there)] for the panes of session full that run more
    than a shell at its prompt, but what runs dev; process names, or with
    commands their full command lines. Not those of besides, pids."""
    out = tmux("list-panes", "-s", "-t", f"={full}", "-F",
               "#{pane_id} #{pane_pid} #{window_index}.#{pane_index} #{pane_current_command}", check=False).stdout
    own = os.environ.get("TMUX_PANE")
    panes = [(where, running(pid, command, commands, {*besides}, ancestors() if pane == own else set()))
             for pane, pid, where, command in (line.split(" ", 3) for line in out.splitlines())]
    return [(where, what) for where, what in panes if what]


@functools.cache
def ancestors():
    """The pids of dev's process and those it runs under: in its own pane, what else runs
    there, a job in the background say, is what counts."""
    return {str(os.getpid()), *(pid for pid, _ in parents())}


def busy(full, besides=()):
    """The process names busy_panes finds, pane by pane."""
    return [name for _, names in busy_panes(full, besides=besides) for name in names]


def busy_lines(full, besides=()):
    """One "window.pane  command line" per process."""
    return [f"{where}  {line}" for where, lines in busy_panes(full, True, besides) for line in lines]


def running(pid, command, commands, besides, own):
    """What a pane whose process is pid runs, when more than a shell at its prompt:
    process names, or with commands their full command lines.

    Any child of that process counts: tmux names only the foreground command,
    which is the shell again for a script (./build.sh, bash build.sh). Without
    one, the foreground command does when it is no shell, as for a pane started
    with a command its shell replaced itself with. Neither besides nor own, what
    runs dev where this is its pane, counts.
    """
    all_ = [line for line in run("pgrep", "-lP", pid, check=False).stdout.splitlines() if not is_devs(line.partition(" ")[0], "__quit")]
    children = [line for line in all_ if line.partition(" ")[0] not in besides | own]
    if not children and (all_ or own) or pid in besides:
        return []
    if not children and command.lstrip("-") in SHELLS or is_devs(pid, "__told"):
        return []
    if not children and ("ython" in command or command == "dev") and Path(
            run("ps", "-o", "comm=", "-p", pid, check=False).stdout.strip()).name.lstrip("-") in SHELLS:
        return []  # A dev in a new pane has become its shell since tmux said what runs there.
    if not commands:
        if not children and "ython" in command and of_dev(args := run("ps", "-o", "args=", "-p", pid, check=False).stdout.strip()) != args:
            command = run("ps", "-o", "comm=", "-p", pid, check=False).stdout.strip()  # What it calls itself, where the system lets it.
            command = "dev" if "ython" in command else command
        return [line.partition(" ")[2] for line in children] or [command]
    pids = ",".join(line.partition(" ")[0] for line in children) or pid
    return [of_dev(line) for line in run("ps", "-o", "args=", "-p", pids, check=False).stdout.strip().splitlines()] or [command]


def is_devs(pid, does):
    """Whether the process is a dev that does what holds up nobody: __quit, which waits to forget an agent you quit, or __told,
    which says in a new pane what dev did and then is its shell."""
    words = commandline(pid)
    return does in words[:4] and any(Path(word).name == "dev" for word in words[:3])


def of_dev(line):
    """A command line as it is to be shown: in words for a dev that starts an agent, as it does while no agent runs there yet."""
    starts = re.match(r"\S*[Pp]ython\S* \S*/dev __(?:agent (\w+)|back )", line)
    return line if not starts else f"dev, which starts {starts[1]}" if starts[1] else "dev, which brings back what was here, or asks you about it"


def managed_sessions():
    """Outside a repository: [(full, name, path)] for the open sessions whose folder is a worktree dev made."""
    root = WORKTREES.resolve()
    return [(full, name, path) for full, name, path in dev_sessions()
            if os.path.isdir(path) and root in Path(path).resolve().parents]
