"""Bringing back what a session had open when it ended, once you say so as you open it again."""

import contextlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
from pathlib import Path

from common.agents import RESUMED, HcDown, again, cmd_agent, hc_agents, hc_start, name_process, named
from common.conversations import left_behind, on_disk, open_in, read as conversation, take_along
from common.layouts import MARK, agents_in, changed, forget, pending, read, save
from common.names import Titles, clean
from common.runtime import ENTRY, SHELLS, Fail, held, tmux
from common.sessions import keyed, made_session

NAMES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity", "opencode": "OpenCode"}
brought = set()  # The sessions this dev brought something back in, whose agents may not be in their panes yet.
# What opens an agent's own list of its conversations, with the options it was started with; OpenCode has it only inside.
PICKS = {"claude": lambda given: ["--resume", *given], "codex": lambda given: ["resume", *given],
         "agy": lambda given: [*given, "agentview"], "opencode": lambda given: given}


def how(own, path, taken=()):
    """(what is done for the agent with this id: "shown", "resumed", "new", "list" or, where it is not started, "shell"; what is
    said of it; the words that start it, or that you can type; its folder; the conversation to offer) in the checkout at path.
    taken are the conversations that others get."""
    entry = conversation(own)
    kind, session, args = entry.get("kind", ""), entry.get("session"), entry.get("args")
    folder = entry.get("folder") or str(path)
    try:
        if any(terminal["labels"].get("dev.id") == own for terminal in hc_agents()):
            return "shown", "runs still", [], folder, ""
    except Fail as error:
        return "shell", str(error), [], folder, ""
    if kind not in RESUMED:
        return "shell", f"dev cannot tell which conversation {NAMES.get(kind, kind)} was in", [kind], folder, ""
    offer = (entry.get("last") or {}).get("session") or ""
    why = "not certain which conversation it was in"
    if session and not on_disk(kind, session):
        session, why = None, "its conversation is not on disk any more"
    if offer and not on_disk(kind, offer):
        offer = ""
    words = [kind, *(RESUMED[kind](session, folder) if session else PICKS[kind]([]) if session is None else [])]
    if args is None:
        return "shell", "dev does not know the options it was started with", words, folder, offer
    try:
        given, folder = again(kind, args, session or "", folder)
    except Fail as error:
        return "shell", str(error), words, folder, offer
    if session and kind == "agy" and (behind := left_behind(kind, session, path)):
        return "shell", f"Antigravity would have its commands run in {behind[0]}, where the worktree was", [kind, *given], folder, ""
    if session:
        where = "another one of these" if session in taken else open_in(kind, session, own)
        if where:
            return "shell", f"its conversation is open in {where}", [kind, *given], folder, ""
        return "resumed", "goes on with its conversation", given, folder, ""
    if session is None:
        return "list", why, PICKS[kind](given), folder, offer
    return "new", "nothing was said in it yet: starts anew", given, folder, ""


def title_of(kind, session):
    """What a conversation is called for you, with its id."""
    title = Titles().of_session(kind, session)
    return f'"{title}", {session}' if title else session


def called(own):
    """The name an agent was shown by."""
    return named().get(own, {}).get("name") or conversation(own).get("ref", "an agent")


def described(waits, path):
    """The lines that say what would be brought back."""
    lines, taken, columns = [], set(), 80
    with contextlib.suppress(OSError):
        columns = os.get_terminal_size().columns
    for number, window in enumerate(waits["windows"], 1):
        for at, pane in enumerate(window["panes"]):
            head = f"  {number}  " + (f"{clean(window['name'])}: " if window["name"] else "") if not at else "     "
            where = os.path.relpath(pane["folder"], path) if pane["folder"] else "."
            where = "" if where == "." else f" in {pane['folder'] if where.startswith('..') else where}"
            if pane["folder"] and not os.path.isdir(pane["folder"]):
                where += ", which is gone: in the worktree's folder"
            if own := pane.get("agent"):
                does, said, _, _, offer = how(own, path, taken)
                taken.add(conversation(own).get("session"))
                more = {"list": ", so its own list opens", "shell": ", so it is not started"}.get(does, "")
                likely = f"; likely {title_of(conversation(own)['kind'], offer)}" if offer else ""
                lines.append(f"{head}{called(own)}{where}: {said}{more}{likely}")
            elif pane.get("ran"):
                lines.append(f"{head}a shell{where}, with what ran there, which is not started:")
                lines += [f"       {line if len(line) < columns - 8 else line[:columns - 11] + '...'}" for line in map(clean, pane["ran"])]
            else:
                lines.append(f"{head}a shell{where}")
    return lines


def size(windows):
    """What windows are in short: 3 windows, 2 agents."""
    counts = (len(windows), "window"), (len(agents_in(windows)), "agent")
    return ", ".join(f"{count} {what}{'s' * (count != 1)}" for count, what in counts if count)


def asked(name, path):
    """Whether you want what is to be brought back in the session name, for the checkout at path: "yes", "no", or "" when there
    is nothing or no terminal to ask on. Without a lock, as you may take your time."""
    waits = pending(path, bool(keyed(name)))
    if not waits or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return ""
    since = str(waits.get("time") or "")[:16].replace("T", " ")
    print(f"{name} had this open{since and f', by its last change of {since}'}:\n")
    print("\n".join(described(waits, path)))
    print()
    while True:
        try:
            said = input("Bring it back? [Y/n] ").strip().lower()
        except EOFError:
            raise Fail("nothing is opened")
        if said in ("", "y", "yes"):
            return "yes"
        if said in ("n", "no"):
            return "no"


def opened(name, path, said=""):
    """The session name for the checkout at path, made when missing, with what is to be brought back in it when said, asked's
    answer, is "yes", and that let go when it is "no". Else it waits."""
    with held("restore", "another dev that brings a session back"):
        if said == "yes":
            hc = bool(waits := pending(path, bool(keyed(name)))) and bool(agents_in(waits["windows"]))
            if hc:
                with contextlib.suppress(Fail, OSError):  # Once, not by each pane; which says so when it cannot.
                    hc_start()
            full = made_session(name, path, lambda waits: window_of(waits, 0, path) if waits else ())
            brought.add(full)
            bring_back(full, path)
            forget(name, path)
            return full
        full = made_session(name, path)
        waits = pending(path, True)
        if waits and said == "no":
            by_hand(waits, path)
            with changed(path) as saved:
                saved.pop("restore", None)
            forget(name, path)
        elif waits:
            print(f"dev: {waiting(name, waits)}", file=sys.stderr)
        return full


def waiting(name, waits):
    return (f"{name} had {size(waits['windows'])} open before, which wait: dev {name.partition('/')[2] or '<its branch>'} in a "
            "terminal asks whether to bring them back")


def by_hand(waits, path):
    """Say how to go on with the agents that are not brought back."""
    lines = []
    for own in agents_in(waits["windows"]):
        does, _, words, folder, offer = how(own, path)
        kind = conversation(own).get("kind")
        if does in ("resumed", "list", "shell") and words:
            words = words if words[0] == kind else [kind, *words]
            lines.append(f"  cd {shlex.quote(folder)} && {shlex.join(words)}" + (
                f"   # likely {title_of(kind, offer)}" if offer else ""))
        elif does == "shown":
            lines.append(f"  dev __attach {conversation(own)['ref']}")
    if lines:
        print("\ndev: not brought back. By hand, the agents go on with:\n\n" + "\n".join(lines) + "\n")
        with contextlib.suppress(EOFError):
            input("Enter opens the session. ")


def window_of(waits, number, path, at=0):
    """What tmux is to have to make the pane at of a window: its folder and what runs in it, and for the first the name."""
    window = waits["windows"][number]
    folder = window["panes"][at]["folder"]
    return [*(["-n", window["name"].replace("#", "##")] if window["name"] and not at else []),
            "-c", folder.replace("#", "##") if os.path.isdir(folder) else str(path), "--",
            sys.executable, str(ENTRY), "__back", str(path), f"{waits['mark']}.{number}.{at}"]


def there(full):
    """{the mark of each pane dev brought back that is in the session full: (its window, the pane)}"""
    found = {}
    for line in tmux("list-panes", "-s", "-t", f"={full}", "-F", "#{window_id} #{pane_id} #{pane_start_command}").stdout.splitlines():
        if match := re.search(rf"^(\S+) (\S+) .* __back .* ({MARK})\W*$", line):
            found[match[3]] = match[1], match[2]
    return found


def bring_back(full, path):
    """Make what waits for the checkout at path in its session full, but for what is there already, as when a dev that did was
    killed on the way; and then have the file say so."""
    waits = pending(path, True)
    if not waits:
        return
    active = None
    for number, window in enumerate(waits["windows"]):
        have, marks = there(full), [f"{waits['mark']}.{number}.{at}" for at in range(len(window["panes"]))]
        shown = next((have[mark] for mark in marks if mark in have), None)
        for at, mark in enumerate(marks):
            if mark in have:
                continue
            if not shown:
                shown = tmux("new-window", "-d", "-P", "-F", "#{window_id} #{pane_id}", "-t", f"={full}:",
                             *window_of(waits, number, path, at)).stdout.split()
                last = shown[1]
            else:
                last = have.get(f"{waits['mark']}.{number}.{at - 1}", (0, shown[1]))[1]
                last = tmux("split-window", "-d", "-P", "-F", "#{pane_id}", "-t", last,
                            *window_of(waits, number, path, at)).stdout.strip()
                tmux("select-layout", "-t", shown[0], "tiled", check=False)  # Room for the next.
            have[mark] = shown[0], last
        if window["layout"]:
            tmux("select-layout", "-t", shown[0], window["layout"], check=False)
        chosen = next((have[mark][1] for mark, pane in zip(marks, window["panes"]) if pane.get("active")), None)
        if chosen and len(marks) > 1:
            tmux("select-pane", "-t", chosen, check=False)
            if window["zoomed"] and tmux("display-message", "-p", "-t", shown[0], "#{window_zoomed_flag}", check=False).stdout.strip() == "0":
                tmux("resize-pane", "-Z", "-t", chosen, check=False)
        active = shown[0] if window["active"] or not active else active
    tmux("select-window", "-t", active, check=False)
    save(full, done=True)


def cmd_back(path, mark):
    """dev __back <checkout> <mark>: in the pane that has this mark, what was there before, as far as dev starts it, and then a
    shell as tmux has it."""
    name_process("dev")
    begun, number, at = mark.split(".")
    saved, pane = read(path), {}
    if (waits := pending(path, True) or {}).get("mark") == begun:
        pane = waits["windows"][int(number)]["panes"][int(at)]
    else:
        pane = next((pane for window in saved.get("windows", []) for pane in window["panes"] if pane.get("back") == mark), {})
    if (folder := pane.get("folder")) and not os.path.isdir(folder):
        print(f"dev: {folder}, where this was, is gone; this is the worktree's folder\n")
    if pane.get("ran"):
        print("dev: this ran here, and is not started again:\n\n" + "\n".join(f"  {line}" for line in pane["ran"]) + "\n")
    if pane.get("agent"):
        try:
            agent_back(pane["agent"], path)
        except (Fail, HcDown, OSError) as error:
            print(f"dev: {error}\n")
        except KeyboardInterrupt:
            print()
    sys.stdout.flush()
    shell()


def agent_back(own, path):
    """Have the agent with this id in the pane again, or say how to."""
    does, said, words, folder, offer = how(own, path)
    entry, name = conversation(own), called(own)
    kind = entry.get("kind")
    print(f"dev: {name}: {said}\n")
    typed = f"  cd {shlex.quote(folder)} && {shlex.join(words if words[:1] == [kind] else [kind, *words])}\n"
    if does == "shell":
        return print(typed) if words else None
    if does == "list":
        likely = ""
        if offer and (where := open_in(kind, offer, own)):
            print(f"Likely it was {title_of(kind, offer)}, which is open in {where}.")
        elif offer:
            print(f"Likely it was {title_of(kind, offer)}.")
            likely = ", y this one"
        try:
            answer = input(f"Enter opens {NAMES[kind]}{', where /sessions has its list' if kind == 'opencode' else chr(39) + 's own list'}"
                           f"{likely}, Ctrl-C a shell: ").strip().lower()
        except EOFError:
            return print("\n" + typed)
        except KeyboardInterrupt:
            print("\n\n" + typed)
            raise
        if likely and answer in ("y", "yes"):
            words, folder = again(kind, entry["args"], offer, entry.get("folder") or str(path))
            entry["session"], entry["why"] = offer, ""
    if os.path.isdir(folder):
        os.chdir(folder)
    os.environ.update(environment())
    try:
        if entry["session"]:
            take_along(kind, entry["session"], path)
        cmd_agent(kind, words, {**entry, "session": entry["session"] if does != "list" or entry["session"] else None})
    except (Fail, HcDown, OSError) as error:
        raise Fail(f"{kind} was not started: {error}. By hand:\n\n{typed}")


def default(option):
    return tmux("show-options", "-gv", option, check=False).stdout.strip()


def environment():
    """The variables a shell of yours has once it read its files, such as PATH: an agent is started from one, not from tmux."""
    shell_, mark = default("default-shell") or os.environ.get("SHELL") or "/bin/sh", secrets.token_hex(8)
    if Path(shell_).name not in SHELLS:
        return {}
    script = f"import json, os; print({mark!r} + json.dumps(dict(os.environ)) + {mark!r}, flush=True)"
    with contextlib.suppress(OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        # Without this terminal, which an interactive shell would take for itself.
        said = subprocess.run([shell_, "-ic" if Path(shell_).name in ("csh", "tcsh") else "-lic", f"exec {shlex.quote(sys.executable)} -c {shlex.quote(script)}"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                              text=True, errors="replace", timeout=15).stdout
        ours = {"PWD", "OLDPWD", "SHLVL", "_", "TERM", "TMUX", "TMUX_PANE"}
        return {key: value for key, value in json.loads(said.split(mark)[1]).items() if key not in ours}
    return {}


def shell():
    """Turn this process into the shell tmux gives a new pane."""
    program, command = default("default-shell") or "/bin/sh", default("default-command")
    if command:
        os.execv(program, [program, "-c", command])
    os.execv(program, [f"-{Path(program).name}"])
