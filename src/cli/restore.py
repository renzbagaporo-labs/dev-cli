"""Bringing back what a session had open when it ended, once you say so as you open it again."""

import contextlib
import json
import os
import re
import secrets
import select
import shlex
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

from cli.tell import KINDS
from common.agents import RESUMED, HcDown, again, cmd_agent, hc_agents, hc_start, name_process, named, parts_of, window_named
from common.conversations import in_background, last_of, left_behind, on_disk, open_in, read as conversation
from common.layouts import MARK, agent_on, agents_in, changed, forget, left_waiting, lost_in, note_pane, pending, read, save, take, within
from common.names import Titles, branch_at, clean, title_slug
from common.renames import notes_of, take_agent
from common.runtime import DATA, ENTRY, SAID, SHELLS, NAMES, WORKTREES, Fail, held, same, sane, signals_as_found, tmux
from common.repositories import common_dir, foreign, owner
from common.sessions import dev_sessions, keyed, made_session

TITLES = Titles()
brought = set()  # The sessions this dev brought something back in, whose agents may not be in their panes yet.
told = {}  # {a session this dev opened: what is to be said on its screen, which hides what was said before}
# What opens an agent's own list of its conversations, with the options it was started with; OpenCode has it only inside.
PICKS = {"claude": lambda given: ["--resume", *given], "codex": lambda given: ["resume", *given],
         "agy": lambda given: [*given, "agentview"], "opencode": lambda given: given}


def left_at(own, does):
    """What the agent did last, to be said after what is done for it, does, as how has that; "" where nothing tells."""
    ended = {"working": "was at work when it ended", "blocked": "was waiting for your answer when it ended"}
    more = ended.get(state_at_end(own)) if does != "shown" else ""
    return f"; {more}" if more else ""


def state_at_end(own):
    """What the agent did last, None for one in which nothing was said, which did nothing."""
    entry = conversation(own)
    return entry.get("state") if entry.get("session") != "" else None


def how(own, path, taken=()):
    """(what is done for the agent with this id: "shown", "resumed", "new", "list" or, where it is not started, "shell"; what is
    said of it; the words that start it, or that you can type; its folder; the conversation to offer) in the checkout at path.
    taken are the conversations that others get."""
    entry = conversation(own)
    kind, session, args = entry.get("kind", ""), entry.get("session"), entry.get("args")
    folder = next((folder for folder in (entry.get("folder"),) if folder and os.path.isdir(folder)), str(path))
    try:
        if any(terminal["labels"].get("dev.id") == own for terminal in hc_agents()):
            return "shown", "runs still", [], folder, ""
    except Fail as error:
        return "shell", str(error), [], folder, ""
    if kind not in RESUMED:
        return "shell", f"dev cannot tell which conversation {KINDS.get(kind, kind)} was in", [kind], folder, ""
    offer = (entry.get("last") or {}).get("session") or ""
    why = "not certain which conversation it was in"
    if session and not on_disk(kind, session):
        session, why = None, "its conversation is not on disk any more"
    if offer and not on_disk(kind, offer):
        offer = ""
    if kind == "claude" and (job := in_background(session or offer, not session)):
        return "shell", f"runs on in Claude Code's background, where claude attach {job} shows it", [kind, "attach", job], folder, ""
    words = [kind, *(RESUMED[kind](session, folder) if session else PICKS[kind]([]) if session is None else [])]
    if args is None:
        return "shell", "dev does not know the options it was started with", words, folder, offer
    try:
        given, folder = again(kind, args, session or "", folder)
    except Fail as error:
        return "shell", str(error), words, folder, offer
    if not os.path.isdir(folder):  # Codex's own, by its -C.
        folder = str(path)
        given = again(kind, args, session or "", folder)[0] if session else given
    if session and (behind := of_before(kind, session, path)):
        return "shell", behind, [kind, *given], folder, ""
    if session:
        where = "another one of these" if session in taken else open_in(kind, session, own)
        if where:
            return "shell", f"its conversation is open in {where}", [kind, *given], folder, ""
        return "resumed", "goes on with its conversation", given, folder, ""
    if session is None:
        return "list", why, PICKS[kind](given), folder, offer
    return "new", "nothing was said in it yet: starts anew", given, folder, ""


def lost(pane, kind):
    """What is said of the agent of this kind that was in the pane, as lost_in has it, and the command for its own list."""
    why = "it had run since before dev kept conversations" if pane.get("lost") else "it ran outside herdr-core"
    return f"{KINDS.get(kind, kind)} was here, which dev cannot bring back, as {why}", shlex.join([kind, *PICKS.get(kind, lambda given: given)([])])


def of_before(kind, session, path):
    """Why an agent is not to go on with the session in the worktree at path, as it was before a dev wt rename; "" when it can."""
    try:
        behind = kind == "agy" and left_behind(kind, session, path)
    except Fail as error:
        return str(error)
    return f"Antigravity would have its commands run in {behind[0]}, where the worktree was" if behind else ""


def title_of(kind, session):
    """What a conversation is called for you, with its id."""
    title = TITLES.of_session(kind, session)
    return f'"{title}", {session}' if title else session


def called(own):
    """The name of an agent, as shown_names has it: by the title of the conversation it was in, else the last it was shown by."""
    entry = conversation(own)
    name, kind = named().get(own, {}).get("name") or entry.get("ref", "an agent"), entry.get("kind", "")
    title = TITLES.of_session(kind, entry.get("session") or "")
    if kind == "claude" and not TITLES.given(entry.get("session") or ""):  # That you gave it goes before the one it made.
        title = next((words[-1].partition("=")[2] if words[-1].startswith("--name=") else words[-1] for names, words in parts_of(
            kind, entry.get("args") or []) if names & {"-n", "--name"}), title)
    by_it = f"{str(entry.get('worktree', '')).partition('/')[0]}-{kind}-{title_slug(title)}" if title_slug(title) else name
    return name if name.startswith(by_it) else by_it  # With its number, where two are called the same.


def described(waits, path, by_hand=False):
    """The lines that say what would be brought back; by_hand has the commands that go on with the agents, and those of the
    programs whole."""
    lines, taken, columns = [], set(), 80
    with contextlib.suppress(OSError):
        columns = os.get_terminal_size().columns
    wrapped = lambda text, first, indent=" " * 7: lines.extend(textwrap.wrap(
        text, max(columns - 1, 40), initial_indent=first, subsequent_indent=indent, break_long_words=False, break_on_hyphens=False))
    for number, window in enumerate(waits["windows"], 1):
        name, several = clean(window["name"]), len(window["panes"]) > 1
        first = f"{window.get('index', '-' if any('index' in one for one in waits['windows']) else number):>3}  "
        if several:
            wrapped(f"{name + ': ' if name else ''}{len(window['panes'])} panes:", first)
        for at, pane in enumerate(window["panes"], 1):
            head = f"{name}: " if name and not several else ""
            first, indent = (f"     {at}  ", " " * 10) if several else (first, " " * 7)
            where = os.path.relpath(pane["folder"], path) if pane["folder"] else "."
            where = "" if where == "." else f" in {pane['folder'] if where.startswith('..') else where}"
            if pane["folder"] and not os.path.isdir(pane["folder"]):
                where += ", which is gone: in the worktree's folder"
            if own := pane.get("agent"):
                does, said, words, folder, offer = how(own, path, taken)
                if does == "resumed":
                    taken.add(conversation(own)["session"])
                more = {"list": ", so its own list opens", "shell": ", so it is not started"}.get(does, "") if not by_hand else ""
                kind = conversation(own).get("kind", "")
                likely = f"; likely {title_of(kind, offer)}" if offer else ""
                wrapped(f"{head}{called(own)}{where}: {said}{more}{left_at(own, does)}{likely}", first, indent)
                if by_hand and does == "shown":
                    lines.append(f"{indent}dev __attach {conversation(own)['ref']}")
                elif by_hand and words:
                    lines.append(f"{indent}cd {shlex.quote(folder)} && {shlex.join(words if words[0] == kind else [kind, *words])}")
            elif kind := lost_in(pane):
                said, command = lost(pane, kind)
                wrapped(f"{head}a shell{where}: {said}; its own list has the conversation", first, indent)
                if by_hand:
                    lines.append(f"{indent}cd {shlex.quote(folder_of(pane, path))} && {command}")
                lines += [f"{indent}{shown(line)}" for line in pane.get("ran", ()) if not (by_hand and agent_on(line))]
            elif pane.get("ran"):
                wrapped(f"{head}a shell{where}, with what ran there{'' if by_hand else ', which is not started'}:", first, indent)
                lines += [f"{indent}{line if by_hand or len(line) < columns - 11 else line[:columns - 14] + '...'}" for line in map(shown, pane["ran"])]
            else:
                wrapped(f"{head}a shell{where}", first, indent)
    return lines


def when(waits):
    """How what waits came to its end: "cut off", or "closed by you" and when."""
    return f"closed by you {minute(waits['closed'])}" if waits.get("closed") else "cut off"


def minute(time_):
    return str(time_)[:16].replace("T", " ")


def did(windows):
    """Which of the agents in windows had not finished, where that is known: 1 was at work, 2 waited for your answer."""
    found = [state_at_end(own) for own in agents_in(windows)]
    return ", ".join(f"{found.count(state)} {words}" for state, words in (
        ("working", "was at work"), ("blocked", "waited for your answer")) if state in found)


def folder_of(pane, path):
    """The pane's folder, or the worktree's where that is gone."""
    return pane["folder"] if os.path.isdir(pane["folder"]) else str(path)


def size(windows):
    """What windows are in short: 3 windows, 2 agents."""
    counts = (len(windows), "window"), (len(agents_in(windows)) + sum(bool(lost_in(pane)) for one in windows for pane in one["panes"]), "agent")
    return ", ".join(f"{count} {what}{'s' * (count != 1)}" for count, what in counts if count)


def asked(name, path):
    """Whether you want what is to be brought back in the session name, for the checkout at path: "yes", "no", or "" when there
    is nothing or no terminal to ask on. Without a lock, as you may take your time."""
    waits = pending(path, bool(keyed(name)))
    if not waits or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return ""
    sane()
    if waits.get("closed"):
        print(f"{name} was {when(waits)}, with this open:\n")
    else:
        print(f"{name} was cut off, with this open by its last change of {minute(waits.get('time'))}:\n")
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


def opened(name, path, said="", first=None):
    """The session name for the checkout at path, made when missing, with what is to be brought back in it when said, asked's
    answer, is "yes", and that let go when it is "no", with how to go on by hand said here and in the first pane. Else it waits.
    first gives what is to run in the first pane of a session that is made, given [the file with what dev said] or []."""
    news = [*SAID]
    SAID.clear()
    with held("restore", "another dev that brings a session back"):
        if full := keyed(name):
            take(path, True)  # What ended in another tmux server.
            if said == "yes" and not pending(path, True) and not there(full):
                told[full] = f"dev: another dev was told not to bring back what {name} had open, so there is nothing to bring back"
                print(told[full], file=sys.stderr)
                said = ""
        if said == "yes":
            if keyed(name) and not pending(path, True):
                print(f"dev: another dev has brought back what {name} had open meanwhile")
            hc = bool(waits := pending(path, bool(keyed(name)))) and bool(agents_in(waits["windows"]))
            if hc:
                with contextlib.suppress(Fail, OSError):  # Once, not by each pane; which says so when it cannot.
                    hc_start()
            with in_pane("\n".join(news)) as file:
                full = made_session(name, path, lambda waits: window_of(waits, 0, path, first=True, more=file()) if waits else ())
            brought.add(full)
            waited = bring_back(full, path)
            forget(name, path)
            if waited:
                told[full] = f"dev: {' and '.join(waited)} waited for your answer when this ended"
            return full
        lines = by_hand(waits, path) if said == "no" and (waits := pending(path, bool(keyed(name)))) else ""
        if lines:
            print(lines)
        with in_pane("\n".join([*news, *([lines] if lines else [])])) as file:
            full = made_session(name, path, lambda waits: first(file()) if first else
                                ["--", sys.executable, str(ENTRY), "__told", *told_] if (told_ := file()) else ())
        waits = pending(path, True)
        if waits and said == "no":
            with changed(path) as saved:
                saved.pop("restore", None)
            for own in left_waiting(path):
                with held("agents"):
                    take_agent(notes_of(path), own)
            forget(name, path)
        elif waits:
            told[full] = f"dev: {waiting(name, waits, path)}"
            print(told[full], file=sys.stderr)
        return full


@contextlib.contextmanager
def in_pane(text):
    """A function that puts text, unless it is "", in a file for the first pane of a session that is made in the with block, which
    says it and removes that, as tmux takes no long command line; [the file], or []. It goes, too, when that fails."""
    files = []

    def file():
        if text:
            number, name = tempfile.mkstemp(prefix="told-", dir=DATA)
            files.append(name)
            with open(number, "w", encoding="utf-8", errors="surrogateescape") as out:
                out.write(text)
        return files

    try:
        yield file
    except BaseException:
        for name in files:
            Path(name).unlink(missing_ok=True)
        raise


def elsewhere(main=None):
    """What to say of what is to be brought back in the worktrees dev has a record of, but for those of the repository at main;
    "" for nothing."""
    probed, count = {}, 0
    with contextlib.suppress(Fail, OSError):  # Which is no reason not to show the rest.
        common = common_dir(main) if main else ""
        opens = {folder for _, _, folder in dev_sessions()}
        # By their folders, as git would take a while for each repository.
        for path in [*filter(None, map(owner, os.listdir(NAMES) if NAMES.is_dir() else [])), *map(str, sorted(WORKTREES.glob("*/*")))]:
            if os.path.isdir(path) and not (main and (same(path, main) or not foreign(main, path, common))):
                count += bool(pending(path, path in opens, probed))
    where = "in other repositories" if main else "in your repositories"
    return f"{count} session{'s' * (count != 1)} {where} {'have' if count != 1 else 'has'} something to restore; dev -a and dev wt ls -a show which" \
        if count else ""


def waiting(name, waits, path):
    return (f"{name} had {size(waits['windows'])} open before, which wait: dev wt open {branch_at(path) or name.partition('/')[2]} in a "
            "terminal asks whether to bring them back")


def by_hand(waits, path):
    """What says what was open, which is not brought back, and how to go on with it."""
    return "\ndev: not brought back. This is all that is left of what was open, with the commands that go on with it:\n\n" + \
        "\n".join(described(waits, path, by_hand=True)) + "\n"


def cmd_told(file):
    """dev __told <file>: in a session's first pane, what dev said before it opened that, which the file has and which goes with
    this, and then a shell as tmux has it."""
    name_process("dev")
    say_file(file)
    shell()


def say_file(file):
    with contextlib.suppress(OSError):
        said = Path(file).read_text(encoding="utf-8", errors="surrogateescape")
        Path(file).unlink()
        print(said.encode(errors="replace").decode(), flush=True)


def window_of(waits, number, path, at=0, first=False, more=()):
    """What tmux is to have to make the pane at of a window: its folder and what runs in it, and for the first the name. The
    first of the session goes to its folder by itself, as tmux takes that for the session's, which is to be the checkout."""
    window = waits["windows"][number]
    folder = window["panes"][at]["folder"]
    folder = str(path) if first or not os.path.isdir(folder) else folder
    return [*(["-n", window["name"].replace("#", "##")] if window["name"] and not at else []),
            "-c", folder.replace("#", "##"), "--",
            sys.executable, str(ENTRY), "__back", *more, str(path), f"{waits['mark']}.{number}.{at}"]


def there(full):
    """{the mark of each pane dev brought back that is in the session full: (its window, the pane)}"""
    found = {}
    for line in tmux("list-panes", "-s", "-t", f"={full}", "-F", "#{window_id} #{pane_id} #{pane_start_command}").stdout.splitlines():
        if match := re.search(rf"^(\S+) (\S+) .* __back .* ({MARK})\W*$", line):
            found[match[3]] = match[1], match[2]
    return found


def bring_back(full, path):
    """Make what waits for the checkout at path in its session full, but for what is there already, as when a dev that did was
    killed on the way; and then have the file say so. A window has the number it had, where that is free. The agents that waited
    for your answer, each with its window."""
    waits = pending(path, True)
    if not waits:
        return []
    active, waited, blocked = None, [], {own for own in agents_in(waits["windows"]) if state_at_end(own) == "blocked"}
    for number, window in enumerate(waits["windows"]):
        have, marks = there(full), [f"{waits['mark']}.{number}.{at}" for at in range(len(window["panes"]))]
        shown = next((have[mark] for mark in marks if mark in have), None)
        for at, mark in enumerate(marks):
            if mark in have:
                continue
            if not shown:
                make = lambda place, check: tmux("new-window", "-d", "-P", "-F", "#{window_id} #{pane_id}", "-t", f"={full}:{place}",
                                                 *window_of(waits, number, path, at), check=check).stdout.split()
                shown = window.get("index") and make(window["index"], False) or make("", True)
                last = shown[1]
            else:
                last = have.get(f"{waits['mark']}.{number}.{at - 1}", (0, shown[1]))[1]
                more = window_of(waits, number, path, at)
                made = tmux("split-window", "-d", "-P", "-F", "#{pane_id}", "-t", last, *more, check=False)
                if made.returncode:  # No room, however small the others are: in a window of its own then.
                    made = tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", f"={full}:", *more)
                last = made.stdout.strip()
                tmux("select-layout", "-t", shown[0], "tiled", check=False)  # Room for the next.
            have[mark] = shown[0], last
        if number == 0 and window.get("index"):  # tmux gave the session's first the lowest number.
            tmux("move-window", "-d", "-s", shown[0], "-t", f"={full}:{window['index']}", check=False)
        if window["layout"]:
            tmux("select-layout", "-t", shown[0], window["layout"], check=False)
        chosen = next((have[mark][1] for mark, pane in zip(marks, window["panes"]) if pane.get("active")), None)
        if chosen and len(marks) > 1:
            tmux("select-pane", "-t", chosen, check=False)
            if window["zoomed"] and tmux("display-message", "-p", "-t", shown[0], "#{window_zoomed_flag}", check=False).stdout.strip() == "0":
                tmux("resize-pane", "-Z", "-t", chosen, check=False)
        active = shown[0] if window["active"] or not active else active
        for mark, pane in zip(marks, window["panes"]):  # Before the file has it no more, so that no other dev offers it meanwhile.
            if pane.get("agent"):
                note_pane(path, pane["agent"], int(tmux("display-message", "-p", "-t", have[mark][1], "#{pane_pid}", check=False).stdout.strip() or 0))
        waited += [f"{called(pane['agent'])}, in window {tmux('display-message', '-p', '-t', shown[0], '#{window_index}').stdout.strip()},"
                   for pane in window["panes"] if pane.get("agent") in blocked]
    tmux("select-window", "-t", active, check=False)
    save(full, done=True)
    return waited


def shown(line):
    """A command line, whole, with what a terminal would take for more than text spelled out."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in line)


def cmd_back(path, mark, file=None):
    """dev __back [<file>] <checkout> <mark>: in the pane that has this mark, what the file has, as cmd_told says it, what was there
    before, as far as dev starts it, and then a shell as tmux has it."""
    name_process("dev")
    if file:
        say_file(file)
    begun, number, at = mark.split(".")
    pane, root = {}, path
    if (waits := pending(path, True) or {}).get("mark") == begun:
        pane = waits["windows"][int(number)]["panes"][int(at)]
    else:
        pane, root = next(((pane, state["folder"]) for state in read(path).get("open", {}).values() for window in state["windows"]
                           for pane in window["panes"] if pane.get("back") == mark), ({}, path))
    folder = within(pane.get("folder") or path, root, path)
    if os.path.isdir(folder):
        os.chdir(folder)
        os.environ["PWD"] = folder
    else:
        print(f"dev: {clean(folder)}, where this was, is gone; this is the worktree's folder\n")
    if kind := lost_in(pane):
        said, command = lost(pane, kind)
        print(f"dev: {said}. Its own list has the conversation:\n\n  {command}\n")
    if ran := [line for line in pane.get("ran", ()) if not agent_on(line)]:
        print("dev: this ran here, and is not started again:\n\n" + "\n".join(f"  {shown(line)}" for line in ran) + "\n")
    if pane.get("agent"):
        try:
            with window_named(conversation(pane["agent"]).get("kind") or "dev"):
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
    print(f"dev: {name}: {said}{left_at(own, does)}\n")
    typed = f"  cd {shlex.quote(folder)} && {shlex.join(words if words[:1] == [kind] else [kind, *words])}\n"
    if does == "shell":
        if words and kind != "opencode" and (file := notes_of(path)):  # Any other goes on by hand, by what is printed.
            with held("agents"):
                take_agent(file, own)
        return print(typed) if words else None
    if does == "list":
        likely = ""
        if offer and (where := open_in(kind, offer, own)):
            print(f"Likely it was {title_of(kind, offer)}, which is open in {where}.")
        elif offer and (behind := of_before(kind, offer, path)):
            print(f"Likely it was {title_of(kind, offer)}. It is not started, as {behind}:\n\n  cd {shlex.quote(folder)} && "
                  f"{shlex.join([kind, *again(kind, entry['args'], offer, folder)[0]])}\n")
        elif offer:
            print(f"Likely it was {title_of(kind, offer)}.")
            likely = ", y this one"
        name_process(f"{kind} asks")  # As dev wt ls has it.
        try:
            answer = input(f"Enter opens {KINDS[kind]}{', where /sessions has its list' if kind == 'opencode' else chr(39) + 's own list'}"
                           f"{likely}, Ctrl-C a shell: ").strip().lower()
        except EOFError:
            return print("\n" + typed)
        except KeyboardInterrupt:
            print("\n\n" + typed)
            raise
        name_process(kind)
        if likely and answer in ("y", "yes"):
            words, folder = again(kind, entry["args"], offer, entry.get("folder") or str(path))
            entry["session"], entry["why"] = offer, ""
        else:
            entry["session"], entry["last"] = None, last_of(entry)
    if os.path.isdir(folder):
        os.chdir(folder)
    os.environ.update(environment())
    try:
        cmd_agent(kind, words, entry)
    except (Fail, HcDown, OSError) as error:
        raise Fail(f"{kind} was not started: {error}. By hand:\n\n{typed}")
    except KeyboardInterrupt:
        print(f"\ndev: you stopped it; by hand:\n\n{typed}")
        raise


def default(option):
    return tmux("show-options", "-gv", option, check=False).stdout.strip()


def environment():
    """The variables a shell of yours has once it read its files, such as PATH: an agent is started from one, not from tmux."""
    shell_, mark = default("default-shell") or os.environ.get("SHELL") or "/bin/sh", secrets.token_hex(8)
    if Path(shell_).name not in SHELLS:
        return {}
    script = f"import json, os; print({mark!r} + json.dumps(dict(os.environ)) + {mark!r}, flush=True)"
    with contextlib.suppress(OSError, ValueError, IndexError):
        # Without this terminal, which an interactive shell would take for itself.
        asked_ = subprocess.Popen([shell_, "-ic" if Path(shell_).name in ("csh", "tcsh") else "-lic", f"exec {shlex.quote(sys.executable)} -I -c {shlex.quote(script)}"],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        # Up to the second mark and not to the end, which comes only once all that your files left in the background has ended.
        deadline, out = time.monotonic() + 15, b""
        while out.count(mark.encode()) < 2 and select.select([asked_.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
            if not (more := os.read(asked_.stdout.fileno(), 65536)):
                break
            out += more
        if out.count(mark.encode()) < 2:
            asked_.kill()
        asked_.wait()
        said = out.decode(errors="replace")
        ours = {"PWD", "OLDPWD", "SHLVL", "_", "TERM", "TMUX", "TMUX_PANE"}
        return {key: value for key, value in json.loads(said.split(mark)[1]).items() if key not in ours}
    return {}


def shell():
    """Turn this process into the shell tmux gives a new pane."""
    program, command = default("default-shell") or "/bin/sh", default("default-command")
    signals_as_found()
    if command:
        os.execv(program, [program, "-c", command])
    os.execv(program, [f"-{Path(program).name}"])
