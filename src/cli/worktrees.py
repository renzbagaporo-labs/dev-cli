"""dev wt open <branch>, dev and dev repo name: opening a worktree, picking one, and the repository's name."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from cli.archive import set_up_dev
from cli.branches import add, full as full_ref, known
from cli.restore import asked, brought, elsewhere, opened, told
from common.agents import hc_agents, move_agents
from common.conversations import move
from common import layouts
from common.layouts import forget
from common.names import refuse_running, unseen
from common import renames
from common.renames import all_notes, notes_of, read_notes, settled, since_rename, take_over
from common.repositories import (
    claimed, common_dir, configured_name, dev_worktrees, everywhere, find, foreign, free_name, label, main_checkout, named, names_of, owner,
    reachable, record, repo, repo_lock, require_repo, typed, valid_name, worktrees,
)
from common.runtime import ARCHIVE, HOOKS, LOCK, NAMES, WORKTREES, Fail, commandline, git, held, ident, put, refuse, run, same, sane, say, slug, tmux
from common.sessions import (
    client_session, clients_of, dev_sessions, keyed, kill_session, message, one_name, pick, session,
    session_for,
)
from common.sharing import start_server

def reopened(main, name, path, made=False, first=None):
    """The session name of the checkout at path, one of main's, which is there, made when missing, with what it had open before
    when you want that; made says that dev has made the worktree just now, hook and all, and first is as opened has it."""
    again, said = not made and hook_asked(main, path), asked(name, path)
    with contextlib.nullcontext() if same(main, path) else settled(main, Path(path).name):
        if not os.path.isdir(path):
            raise Fail(f"{name} is there no more: {went(main, path)}")
        if again:
            hook_again(main, path)
        return opened(name, path, said, first)


def went(main, path):
    """What became of the worktree that was at path while dev waited."""
    for file, folder in all_notes(main):
        if any(same(old, path) for old in read_notes(file).get("folders", [])) and (entry := find(worktrees(main), folder)):
            return f"{path} was renamed meanwhile, to {label(entry)}"
    return f"{path} was removed meanwhile"


def enter(full, path, at="", said=None):
    """Switch the clients of the session dev runs in to the session full, or attach from outside tmux;
    start the share server first. From a session no client is on, as an agent's, no one's is moved.

    at is the window and pane to go to, as live_agents has them, and said what to tell there, by default which agents
    run in the session without a pane."""
    start_server()
    said = told.get(full) or ("" if full in brought else unseen(full[3:]) if said is None else said)
    target = f"={full}:{at}" if at and not tmux("display-message", "-p", "-t", f"={full}:{at}", "", check=False).returncode \
        else f"={full}"
    if os.environ.get("TMUX") and os.environ.get("TMUX_PANE"):
        clients = clients_of(client_session() or "")
        for client in clients:
            tmux("switch-client", "-c", client, "-t", target, check=False)
            if said:
                command, *rest = message(said)
                tmux(command, "-c", client, *rest, check=False)
        if clients:
            return
    elif os.environ.get("TMUX"):
        tmux("switch-client", "-t", target, *([";", *message(said)] if said else []))
        return
    elif sys.stdin.isatty() and sys.stdout.isatty():
        os.execvp("tmux", ["tmux", "attach-session", "-t", target, *([";", *message(said)] if said else [])])
    print(f"{path}: tmux attach -t '={full}'" + (f"\n{said}" if said else ""))


def exclude_dev(main):
    """Ignore .dev in every worktree of the repo, whatever the global excludes say."""
    common = git(main, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    exclude = Path(common) / "info/exclude"
    text = exclude.read_text() if exclude.exists() else ""
    if not {".dev", ".dev/"} & {line.strip() for line in text.splitlines()}:
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(text + ("\n" if text and not text.endswith("\n") else "") + ".dev\n")


def hook_of(main):
    """The repository's hook, None without one that can run."""
    hook = HOOKS / repo(main)
    return hook if hook.is_file() and os.access(hook, os.X_OK) else None


def hook_note(path):
    """The file that is there for the worktree at path until its hook has done all: {pid: of the dev that runs or ran it, code: what
    it ended with, null for one that was stopped}."""
    return notes_of(path).with_name("dev-hook")


def run_hook(main, path):
    if hook := hook_of(main):
        print(f"dev: running {hook}", file=sys.stderr)
        note = hook_note(path)
        put(note, {"pid": os.getpid(), "code": None})
        code = subprocess.run([str(hook)], cwd=path, env={**os.environ, "DEV_MAIN": str(main)}).returncode
        if code:
            put(note, {"pid": os.getpid(), "code": code})
            say(f"{hook} exited {code}; carrying on")
        else:
            note.unlink(missing_ok=True)


def hook_left(main, path):
    """What to say of the hook of the worktree at path that did not do all as that was made, "" else."""
    note = read_notes(hook_note(path)) if notes_of(path) else {}
    if not note or not hook_of(main) or note["code"] is None and any(Path(word).name == "dev" for word in commandline(note["pid"])):
        return ""
    ended = f"exited {note['code']}" if note["code"] else "was stopped on the way"
    return f"{hook_of(main)} {ended} as this worktree was made"


def hook_asked(main, path):
    """Whether you want the hook that did not do all to run again in the worktree at path. Without a lock, as you may take your time."""
    if not (left := hook_left(main, path)):
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(f"dev: {left}; dev wt open {typed(find(worktrees(main), path) or {'worktree': path})} in a terminal asks whether to run it again", file=sys.stderr)
        return False
    sane()
    with contextlib.suppress(EOFError):
        if input(f"{left}. Run it again? [y/N] ").strip().lower() in ("y", "yes"):
            return True
        hook_note(path).unlink(missing_ok=True)
        print("dev: not run, and not asked about again")
    return False


def hook_again(main, path):
    """Run the hook once more, unless another dev did meanwhile."""
    if hook_left(main, path):
        run_hook(main, path)


def cmd_open(branch, base):
    if not branch:
        raise Fail("the branch to open has no name; nothing is opened")
    main = main_checkout()
    if not main:
        if base:
            raise Fail("not in a git repository, which --from needs")
        return switch_to(branch)
    path, made = checkout_of(main, branch, base)
    enter(reopened(main, session(main, path), path, made), path)


def checkout_of(main, branch, base):
    """(the checkout of branch, made when there is none, whether it was), for main's repository, base being that of a new branch."""
    exclude_dev(main)
    if base:
        # As git would read it here: HEAD and what is relative to it name this worktree's.
        base = full_ref(Path(run("git", "rev-parse", "--show-toplevel").stdout.strip()), base)
    if not base and worktrees(main)[0].get("branch") == f"refs/heads/{branch}":
        return main, False
    if not base and not named(worktrees(main), branch):
        branch = renamed_since(main, branch)
    entry = named(worktrees(main), branch)
    # One dev of this worktree at a time, picker, fetches and hook included; others go on.
    with settled(main, branch):
        if entry and not find(worktrees(main), entry["worktree"]):
            raise Fail(f"nothing is opened: {went(main, entry['worktree'])}")
        made = not (entry and os.path.isdir(entry["worktree"]))
        return open_worktree(main, branch, base), made


def renamed_since(main, branch):
    """The branch to open for this one, which no worktree has: the one that dev wt rename made of it, when you say so."""
    now = since_rename(main, branch)
    if not now or not git(main, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode:
        return branch
    is_now = f"{branch} is {typed(now)} since a dev wt rename"
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(f"dev: {is_now}, and dev wt open {typed(now)} opens that; this is another one", file=sys.stderr)
        return branch
    sane()
    try:
        return branch if input(f"{is_now}. Open that? [Y/n] ").strip().lower() in ("n", "no") else typed(now)
    except EOFError:
        raise Fail("nothing is opened")


def open_worktree(main, branch, base):
    """The worktree of branch, made, with its .dev/, when there is none; its path."""
    entries = worktrees(main)
    entry, gone = named(entries, branch), None
    if entry and entry.get("locked") == LOCK and not os.path.isdir(entry["worktree"]):
        if "branch" in entry and entry["branch"] != f"refs/heads/{branch}":
            raise Fail(f"{entry['worktree']}, which was deleted, had {typed(entry)} checked out, not {branch}; dev wt open {typed(entry)} makes it "
                       f"again, and dev wt rm {typed(entry)} removes what is left of it")
        reachable(main, entry["worktree"])
        entry, gone = None, entry["worktree"]  # Deleted by hand.
    if entry and base:
        raise Fail(f"{entry['worktree']} is there already, with {label(entry)}; --from makes a new branch, so "
                   f"dev wt open {typed(entry)} opens it, or dev wt rm {typed(entry)} removes it first")
    if entry:
        if entry.get("locked") != LOCK:
            raise Fail(f"{entry['worktree']} is a worktree dev did not make")
        if foreign(main, entry["worktree"]):
            raise Fail(f"{entry['worktree']} belongs to {foreign(main, entry['worktree'])}, of which this is a "
                       "copy; dev opens it there")
        if entry.get("HEAD") == "0" * 40 and "branch" not in entry:
            raise Fail(f"{entry['worktree']} is a broken worktree, which git cannot read; remove it by hand")
        if "branch" in entry and entry["branch"] != f"refs/heads/{branch}":
            if Path(entry["worktree"]).name != branch or known(main, branch):
                raise Fail(f"{entry['worktree']} has {label(entry)} checked out, not {branch}; dev wt open {label(entry)} opens it")
            branch = label(entry)  # You went by what the folder is called.
        path = Path(entry["worktree"])
        take_kept(main, branch, path)  # Should dev have been stopped as it made it.
    else:
        path = WORKTREES / repo(main) / ident(branch)
        # A session left from a worktree of this name that is gone opens its
        # shells elsewhere. An idle one is replaced; while one is busy, nothing
        # is made, rather than switch into it.
        name = session_for(main, None, branch)
        one_name(name, main)
        for file, folder in all_notes(main):
            if str(path) in read_notes(file).get("folders", []) and not same(folder, gone or "") and layouts.left_waiting(folder):
                now = typed(find(entries, folder) or {"worktree": folder})
                raise Fail(f"{path} was renamed to {folder}, and an agent was stopped before it had its conversation there; dev wt open {now} "
                           f"has it go on, and then dev wt open {branch} can make a new worktree here")
        stale = keyed(name)
        refuse_running(name, branch, stale,
                       f"{stale}, whose worktree is gone, is open still, and this runs there, each after its window.pane; finish it "
                       f"first, then dev wt open {branch} replaces the session, or dev wt close -f {branch} ends it:")
        if stale:
            kill_session(stale)
        # What it had open, and is its own by dev wt rename, from when it goes with git's folder for it until the next has it.
        kept, there = kept_for(main, branch), not git(main, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode
        if gone:
            shutil.rmtree(kept, ignore_errors=True)
            file = next((file for file, folder in all_notes(main) if same(folder, gone)), None)
            had = {}
            for one in (layouts.FILE, renames.FILE) if file else ():
                with contextlib.suppress(FileNotFoundError, ValueError):
                    had[one] = json.loads(file.with_name(one).read_text())
            if had:
                kept.mkdir(mode=0o700, exist_ok=True)
                put(kept / "of", {"branch": branch})  # First, so that nothing is ever there without whose it is.
                for one, what in had.items():
                    put(kept / one, what)
            # prune would skip the locked entry, and clear others too.
            git(main, "worktree", "remove", "-f", "-f", gone)
        elif not (kept.exists() and is_its(kept, branch, there)):
            shutil.rmtree(kept, ignore_errors=True)
            forget(name, None)
        add(main, branch, path, base)
        take_kept(main, branch, path)
        run_hook(main, path)
    dev = path / ".dev"
    if os.path.lexists(dev) and not dev.exists():
        # A link, tracked say, to a folder that is not there: left for you to fix, never written over.
        print(f"dev: {dev} is a link to {os.readlink(dev)}, which is not there; dev leaves it", file=sys.stderr)
    elif not dev.exists():
        set_up_dev(main, path, branch)
    take_over(path)
    return path


def kept_for(main, branch):
    """The folder for what a worktree that was deleted by hand had open, until dev has made it again."""
    return Path(common_dir(main)) / f"dev-kept-{ident(branch)}"


def is_its(kept, branch, there=True):
    """Whether what is kept is of this branch, there being whether that was there still, and not of another whose folder has the same
    name, or that was deleted since."""
    return there and read_notes(kept / "of").get("branch") == branch


def take_kept(main, branch, path):
    """Give the worktree at path what is kept for it."""
    if not (kept := kept_for(main, branch)).is_dir():
        return
    for one in (layouts.FILE, renames.FILE) if is_its(kept, branch) else ():
        with contextlib.suppress(FileNotFoundError, ValueError):
            if not (file := notes_of(path).with_name(one)).exists():
                put(file, json.loads((kept / one).read_text()))
    shutil.rmtree(kept)


def switch_to(name):
    """Outside a repository: the open session named name, <repo> or <repo>/<name>, else the worktree of
    a named repository whose session would be so named, opened."""
    for _, session_name, path in dev_sessions():
        if session_name == name:
            return enter(opened(name, path, asked(name, path)), path)
    found = [(main, entry["worktree"]) for main, entry in everywhere()
             if os.path.isdir(entry["worktree"]) and session(main, entry["worktree"]) == name]
    if len(found) > 1:
        raise Fail(f"several worktrees are called {name}, {', '.join(path for _, path in found)}: run dev wt open <branch> in the repository of the one you mean")
    if found:
        [(main, path)] = found
        return enter(reopened(main, name, path), path)
    raise Fail(f"no open session or worktree {name}; dev wt ls -a lists them, and in the repository "
               "dev wt open <branch> makes one")


def cmd_pick():
    main = main_checkout()
    if not main:
        opens, more = [f"{name}\t{path}\t{full}" for full, name, path in dev_sessions()], elsewhere()
        if more and not opens:
            raise Fail(f"no session is open, but {more}")
        choice = pick(opens, "sessions", marked=True, note=more)
        if choice:
            enter(opened(choice[0], choice[1], asked(choice[0], choice[1])), choice[1])
        return
    lines = [f"{session(main, e['worktree'])}\t{label(e)}\t{e['worktree']}"
             for e in dev_worktrees(main) if os.path.isdir(e["worktree"])]
    choice = pick(lines, marked=True, note=elsewhere(main))
    if choice:
        enter(reopened(main, choice[0], choice[2]), choice[2])


def cmd_name(name):
    main = require_repo("dev repo name", repair=name is not None)
    if name is None:
        if not (named := configured_name(main)):
            valid_name(main.name, "the main checkout's folder name is")
            print("dev: not recorded yet; the first worktree opened here records it, and dev repo name <name> another", file=sys.stderr)
        return print(named or free_name(main))
    with repo_lock(main):
        rename(main, name)


def rename(main, name):
    # Not repo(main), which refuses a clashing or invalid name: this is how it is fixed.
    current = configured_name(main)
    if name == current and not [old for old in names_of(main) if old != name]:
        return
    valid_name(name, "the name given is")
    if holder := claimed(main, name, unless_gone=True):
        raise Fail(f"{name} is the name of another checkout, {holder}, or gives its sessions the same names")
    # Not those another repository owns, the original's in a copy of its main checkout.
    made = [e["worktree"] for e in dev_worktrees(main)[1:]] if name != current else []
    refuse("\n".join(made), "this checkout has worktrees dev made, whose folders and sessions carry the "
           "current name; dev wt rm each first:")
    hc_agents()  # Fails before anything is changed when herdr-core, which has the agents' session, gives no answer.
    with contextlib.suppress(Fail):
        valid_name(current, "")  # Else it is no name, as an absolute path is none, and nothing under it is moved.
        holder = owner(current)
        # A copy of a main checkout carries the original's name: the original keeps its archive and hook.
        if holder is None or not os.path.isdir(holder):
            record(main, current)  # It stays recorded until all is moved from it.
    record(main, name)  # First, as nothing would tell that it is missing.
    git(main, "config", "--local", "dev.name", name)
    repo.cache_clear()
    move_names(main, name)


def move_names(main, name):
    """Have all that goes by another name recorded for the checkout main go by name, and forget that one."""
    for old in names_of(main):
        if old == name:
            continue
        if left := move_name(main, old, name):
            raise Fail(f"{main} is now {name}, but not all went with it from {old}: {'; '.join(left)}. "
                       f"dev repo name {name} again moves the rest")
        (NAMES / old).unlink()
    print(f"dev: {main} is now {name}; worktrees go under {WORKTREES / name}, sessions are {slug(name)}/<name>")


def move_name(main, old, name):
    """Move the sessions and agents, the archive and the hook that go by old to name; what could not be, each in words."""
    left, before, after = [], slug(old), slug(name)
    if before != after:
        renamed = lambda own: own == before or own.startswith(f"{before}/")
        other = claimed(main, old)  # Whose sessions have the same names, as those of my.app and my-app.
        ours, stay = [], []
        with held("agents", "another agent to start"):  # Which would start under the old name.
            for full, own, at in dev_sessions():
                if renamed(own) and not foreign(main, at):
                    if other and not same(at, main):  # Its folder is gone, or no longer finds its repository.
                        left.append(f"tmux session {full} may be of {other}, which gives its sessions the same names")
                    elif tmux("rename-session", "-t", f"={full}", f"{full[:3]}{after}{own[len(before):]}", check=False).returncode \
                            and keyed(own, main):
                        left.append(f"tmux session {full} could not be renamed")
                    else:
                        ours.append(own)

            def new_session(terminal):
                own, folder = terminal["labels"]["dev.session"], terminal.get("cwd") or "/"
                if not renamed(own):
                    return None
                if other and own not in ours and not same(folder, main):
                    inside = Path(os.path.realpath(folder)).is_relative_to(os.path.realpath(main))
                    if os.path.isdir(folder) and (not inside or foreign(main, folder)):
                        stay.append(terminal["name"])
                    else:
                        left.append(f"the agent {terminal['name']} may be of {other}, which gives its sessions the same names")
                    return None
                return after + own[len(before):]

            try:
                left += [f"the agent {agent} could not be moved" for agent in move_agents(new_session)]
            except Fail as error:
                left.append(str(error))
            within_it = lambda entry: Path(os.path.realpath(entry.get("folder") or "/")).is_relative_to(os.path.realpath(main))
            move(lambda entry: after + entry["worktree"][len(before):] if renamed(entry.get("worktree", ""))
                 and (not other or within_it(entry)) else None)
        if stay:
            print(f"dev: left with {before}, as {other} gives its sessions the same names: {', '.join(stay)}", file=sys.stderr)
    # The archive, which dev wt open <branch> restores from, and the hook go with the name.
    for had, new in ((ARCHIVE / old, ARCHIVE / name), (HOOKS / old, HOOKS / name)):
        if os.path.lexists(had):
            if os.path.lexists(new):
                print(f"dev: {new} is there already, so {had} stays; move what you need from it by hand", file=sys.stderr)
                continue
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                had.rename(new)
            except OSError as error:
                left.append(f"{had} could not be moved: {error.strerror or error}")
    return left
