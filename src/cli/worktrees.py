"""dev <branch>, dev and dev name: opening a worktree, picking one, and the repository's name."""

import os
import subprocess
import sys
from pathlib import Path

from cli.archive import set_up_dev
from cli.branches import add, full
from common.names import refuse_running, unseen
from common.repositories import (
    claimed, configured_name, dev_worktrees, everywhere, foreign, label, main_checkout, named, owner, record, repo, repo_lock,
    require_repo, valid_name, worktree_lock, worktrees,
)
from common.runtime import ARCHIVE, HOOKS, LOCK, NAMES, WORKTREES, Fail, git, ident, refuse, run, same, slug, tmux
from common.sessions import (
    client_session, clients_of, dev_sessions, keyed, kill_session, made_session, message, one_name, pick, session,
    session_for,
)
from common.sharing import start_server

def go(name, path):
    """Create the session "<key> <name>" when missing, then switch to it, or attach from outside tmux."""
    enter(made_session(name, path), path)


def enter(full, path):
    """Switch the clients of the session dev runs in to the session full, or attach from outside tmux;
    start the share server first. From a session no client is on, as an agent's, no one's is moved."""
    start_server()
    said = unseen(full[3:])
    if os.environ.get("TMUX") and os.environ.get("TMUX_PANE"):
        clients = clients_of(client_session() or "")
        for client in clients:
            tmux("switch-client", "-c", client, "-t", f"={full}", check=False)
            if said:
                command, *rest = message(said)
                tmux(command, "-c", client, *rest, check=False)
        if clients:
            return
    elif os.environ.get("TMUX"):
        tmux("switch-client", "-t", f"={full}", *([";", *message(said)] if said else []))
        return
    elif sys.stdin.isatty() and sys.stdout.isatty():
        os.execvp("tmux", ["tmux", "attach-session", "-t", f"={full}", *([";", *message(said)] if said else [])])
    print(f"{path}: tmux attach -t '={full}'" + (f"\n{said}" if said else ""))


def exclude_dev(main):
    """Ignore .dev in every worktree of the repo, whatever the global excludes say."""
    common = git(main, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    exclude = Path(common) / "info/exclude"
    text = exclude.read_text() if exclude.exists() else ""
    if not {".dev", ".dev/"} & {line.strip() for line in text.splitlines()}:
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(text + ("\n" if text and not text.endswith("\n") else "") + ".dev\n")


def run_hook(main, path):
    hook = HOOKS / repo(main)
    if hook.is_file() and os.access(hook, os.X_OK):
        print(f"dev: running {hook}", file=sys.stderr)
        code = subprocess.run([str(hook)], cwd=path, env={**os.environ, "DEV_MAIN": str(main)}).returncode
        if code:
            print(f"dev: {hook} exited {code}; carrying on", file=sys.stderr)


def cmd_open(branch, base):
    main = main_checkout()
    if not main:
        if base:
            raise Fail("not in a git repository, which --from needs")
        return switch_to(branch)
    exclude_dev(main)
    if base:
        # As git would read it here: HEAD and what is relative to it name this worktree's.
        base = full(Path(run("git", "rev-parse", "--show-toplevel").stdout.strip()), base)
    if not base and worktrees(main)[0].get("branch") == f"refs/heads/{branch}":
        return go(session(main, main), main)
    # One dev of this worktree at a time, picker, fetches and hook included; others go on.
    with worktree_lock(main, ident(branch)):
        path = open_worktree(main, branch, base)
    go(session(main, path), path)


def open_worktree(main, branch, base):
    """The worktree of branch, made, with its .dev/, when there is none; its path."""
    entries = worktrees(main)
    entry = named(entries, branch)
    if entry and entry.get("locked") == LOCK and not os.path.isdir(entry["worktree"]):
        # Deleted by hand. prune would skip the locked entry, and clear others too.
        git(main, "worktree", "remove", "-f", "-f", entry["worktree"])
        entry = None
    if entry and base:
        raise Fail(f"{entry['worktree']} is there already, with {label(entry)}; --from makes a new branch, so "
                   f"dev {branch} opens it, or dev rm it first")
    if entry:
        if entry.get("locked") != LOCK:
            raise Fail(f"{entry['worktree']} is a worktree dev did not make")
        if foreign(main, entry["worktree"]):
            raise Fail(f"{entry['worktree']} belongs to {foreign(main, entry['worktree'])}, of which this is a "
                       "copy; dev opens it there")
        if entry.get("HEAD") == "0" * 40 and "branch" not in entry:
            raise Fail(f"{entry['worktree']} is a broken worktree, which git cannot read; remove it by hand")
        if "branch" in entry and entry["branch"] != f"refs/heads/{branch}":
            raise Fail(f"{entry['worktree']} has {label(entry)} checked out, not {branch}")
        path = Path(entry["worktree"])
    else:
        path = WORKTREES / repo(main) / ident(branch)
        # A session left from a worktree of this name that is gone opens its
        # shells elsewhere. An idle one is replaced; while one is busy, nothing
        # is made, rather than switch into it.
        name = session_for(main, None, branch)
        one_name(name, main)
        stale = keyed(name)
        refuse_running(name, branch, stale,
                       f"tmux session {stale}, whose worktree is gone, is still running, window.pane and command; finish these "
                       f"first, then dev {branch} replaces the session, or dev close -f {branch} ends it:")
        if stale:
            kill_session(stale)
        add(main, branch, path, base)
        run_hook(main, path)
    dev = path / ".dev"
    if os.path.lexists(dev) and not dev.exists():
        # A link, tracked say, to a folder that is not there: left for you to fix, never written over.
        print(f"dev: {dev} is a link to {os.readlink(dev)}, which is not there; dev leaves it", file=sys.stderr)
    elif not dev.exists():
        set_up_dev(main, path)
    return path


def switch_to(name):
    """Outside a repository: the open session named name, <repo> or <repo>/<name>, else the worktree of
    a named repository whose session would be so named, opened."""
    for full, session_name, path in dev_sessions():
        if session_name == name:
            return enter(full, path)
    found = [entry["worktree"] for main, entry in everywhere()
             if os.path.isdir(entry["worktree"]) and session(main, entry["worktree"]) == name]
    if len(found) > 1:
        raise Fail(f"several worktrees are called {name}, {', '.join(found)}: run dev <branch> in the repository of the one you mean")
    if found:
        return go(name, Path(found[0]))
    raise Fail(f"no open session or worktree {name}; dev ls -a lists them, and in the repository "
               "dev <branch> makes one")


def cmd_pick(everything=False):
    main = main_checkout()
    if everything:
        lines, covered = [], set()
        for repo_main, entry in everywhere(main):
            if os.path.isdir(entry["worktree"]):
                name = session(repo_main, entry["worktree"])
                covered.add(name)
                lines.append(f"{name}\t{label(entry)}\t{entry['worktree']}")
        # Open sessions of repositories dev has not named, reachable all the same.
        lines += [f"{name}\tnot registered\t{path}\t{full}" for full, name, path in dev_sessions()
                  if name not in covered]
        choice = pick(lines, marked=True)
        if choice and len(choice) > 3:
            enter(choice[3], choice[2])
        elif choice:
            go(choice[0], Path(choice[2]))
        return
    if not main:
        choice = pick([f"{name}\t{path}\t{full}" for full, name, path in dev_sessions()], "sessions", marked=True)
        if choice:
            enter(choice[2], choice[1])
        return
    lines = [f"{session(main, e['worktree'])}\t{label(e)}\t{e['worktree']}"
             for e in dev_worktrees(main) if os.path.isdir(e["worktree"])]
    choice = pick(lines, marked=True)
    if choice:
        go(choice[0], choice[2])


def cmd_name(name):
    main = require_repo("dev name")
    if name is None:
        return print(configured_name(main) or repo(main))
    with repo_lock(main):
        rename(main, name)


def rename(main, name):
    # Not repo(main), which refuses a clashing or invalid name: this is how it is fixed.
    current = configured_name(main)
    if name == current:
        return
    valid_name(name, "the name given is")
    if holder := claimed(main, name, unless_gone=True):
        raise Fail(f"{name} is the name of another checkout, {holder}, or gives its sessions the same names")
    # Not those another repository owns, the original's in a copy of its main checkout.
    made = [e["worktree"] for e in dev_worktrees(main)[1:]]
    refuse("\n".join(made), "this checkout has worktrees dev made, whose folders and sessions carry the "
           "current name; dev rm each first:")
    git(main, "config", "--local", "dev.name", name)
    record(main, name)
    repo.cache_clear()
    try:
        valid_name(current, "")
    except Fail:
        current = ""  # No name, as an absolute path is none: no file under it is moved or removed.
    holder = owner(current) if current else None
    # A copy of a main checkout carries the original's name: the original keeps its archive and hook.
    ours = current and (holder is None or same(holder, main) or not os.path.isdir(holder))
    if ours:
        if holder is not None:
            (NAMES / current).unlink()
        old_session = keyed(slug(current), main)
        if old_session:
            tmux("rename-session", "-t", f"={old_session}", f"{old_session[:3]}{slug(name)}", check=False)
        # The archive, which dev <branch> restores from, and the hook go with the name.
        for old, new in ((ARCHIVE / current, ARCHIVE / name), (HOOKS / current, HOOKS / name)):
            if os.path.lexists(old):
                if os.path.lexists(new):
                    print(f"dev: {new} is there already, so {old} stays; move what you need from it by hand",
                          file=sys.stderr)
                else:
                    new.parent.mkdir(parents=True, exist_ok=True)
                    old.rename(new)
    print(f"dev: {main} is now {name}; worktrees go under {WORKTREES / name}, sessions are {slug(name)}/<name>")
