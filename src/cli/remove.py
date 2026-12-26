"""dev rm and dev close: removing a worktree once its .dev/ is archived, and ending a session."""

import os
import shutil
import sys
from pathlib import Path

from cli.archive import archive_sessions, latest_archive, new_archive
from cli.branches import born, remove_branch
from common.agents import kill_agents
from common.names import refuse_running, still_running
from common.repositories import find, foreign, label, main_checkout, named, repo, repo_lock, worktree_lock, worktrees
from common.runtime import ARCHIVE, LOCK, Fail, git, ident, refuse, slug, tmux
from common.sessions import (
    client_session, clients_of, dev_sessions, is_dev_session, keyed, kill_session, made_session,
    managed_sessions, pick, plain, session, session_for,
)

def rm_outside(name):
    """The (main, entry) of the worktree behind the open session name, or picked; (None, None) when none picked."""
    candidates = managed_sessions()
    if name is None:
        choice = pick([f"{n}\t{p}\t{f}" for f, n, p in candidates])
        if not choice:
            return None, None
        path = choice[1]
    else:
        path = next((p for _, n, p in candidates if n == name), None)
        if not path:
            raise Fail(f"no open session {name} of a worktree dev made; dev ls lists the open ones, "
                       "and in the repository dev rm <branch> removes a closed one")
    main = Path(worktrees(path)[0]["worktree"])
    entry = find(worktrees(main), path)
    if not entry or entry.get("locked") != LOCK:
        raise Fail(f"{path} is a worktree dev did not make; dev rm leaves it alone")
    return main, entry


def cmd_rm(name, delete_branch, keep_tmp):
    main = main_checkout()
    if not main:
        main, entry = rm_outside(name)
        if entry:
            remove(main, entry, delete_branch, keep_tmp)
        return
    entries = worktrees(main)
    if name is None:
        choice = pick([f"{session(main, e['worktree'])}\t{label(e)}\t{e['worktree']}"
                       for e in entries[1:] if e.get("locked") == LOCK])
        if not choice:
            return
        entry = find(entries, choice[2])
    else:
        entry = named(entries, name)
        if not entry:
            gone = session_for(main, None, name)
            stale = keyed(gone)
            refuse_running(gone, name, stale, f"tmux session {stale} is still running, window.pane and command; dev close -f "
                                              f"{name} ends it anyway:")
            if not stale:
                raise Fail(f"no worktree for {name}")
            return end_session([], stale, main, f"ended session {stale}, whose worktree is gone")
        # Several names share one C identifier; as for dev <branch>, the worktree
        # found by folder must have this branch checked out, unless the name is
        # the folder itself and no branch of its own, which is how a worktree
        # with another branch checked out since is addressed.
        folder = Path(entry["worktree"]).name
        by_folder = name == folder and not git(main, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}",
                                               check=False).stdout.strip()
        if "branch" in entry and entry["branch"] != f"refs/heads/{name}" and not by_folder:
            other = label(entry) if ident(label(entry)) == folder else folder
            # The folder's own name, a branch still, is what was typed: switching back is the way.
            hint = f"git -C {entry['worktree']} switch {name} first" if other == name else f"dev rm {other}"
            raise Fail(f"{entry['worktree']} has {label(entry)} checked out, not {name}; {hint}")
    if entry.get("locked") != LOCK:
        raise Fail(f"{entry['worktree']} is a worktree dev did not make; dev rm leaves it alone")
    if foreign(main, entry["worktree"]):
        raise Fail(f"{entry['worktree']} belongs to {foreign(main, entry['worktree'])}, of which this is a copy; "
                   "dev rm it there")
    remove(main, entry, delete_branch, keep_tmp)


def refusals(path, present, name, full):
    """Refuse to remove the worktree at path while it holds work that would be lost, or something runs in its session
    name, the open one full or None."""
    if present:
        refuse(git(path, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none").stdout,
               f"{path} has uncommitted changes:")
        # A worktree inside it, as an agent makes one under .dev/tmp/<task>/, goes with it, work and all;
        # by path component, never the worktree itself, and only one whose folder is there.
        here = Path(os.path.realpath(path))
        refuse("\n".join(e["worktree"] for e in worktrees(path) if os.path.isdir(e["worktree"])
                         and Path(os.path.realpath(e["worktree"])) != here
                         and Path(os.path.realpath(e["worktree"])).is_relative_to(here)),
               f"these worktrees are inside {path} and would be deleted with it; git worktree remove each first:")
        # Each worktree has its own submodule clones, deleted with it.
        refuse(git(path, "submodule", "--quiet", "foreach", "--recursive",
                   'git rev-list --all --not --remotes --tags | sed "s|^|$displaypath |"').stdout,
               "these submodule commits are on no remote branch and no tag, and would be lost:")
        # -f -f deletes the worktree's reflog, the last thing that reaches them. A branch
        # with no commits yet has none.
        lost = git(path, "rev-list", "HEAD", "--not", "--branches", "--remotes", "--tags").stdout \
            if born(path, "HEAD") else ""
        refuse(lost,
               "these commits are on no branch and no tag, and would be lost; "
               "git checkout -b <name> in the worktree keeps them:")
    refuse_running(name, name.partition("/")[2], full, f"tmux session {full} is still running, window.pane and command:")


def remove(main, entry, delete_branch, keep_tmp):
    """Archive .dev/, remove the worktree entry of main, its session and, when merged, its branch."""
    path = Path(entry["worktree"])
    with worktree_lock(main, path.name):
        current = find(worktrees(main), path)
        if not current:
            raise Fail(f"{path} was removed meanwhile, by another dev rm")
        locked_remove(main, current, delete_branch, keep_tmp)


def locked_remove(main, entry, delete_branch, keep_tmp):
    path = Path(entry["worktree"])
    name = session(main, path)

    # Every refusal first; nothing has changed yet when one fires.
    present = path.is_dir()
    full = keyed(name)
    refusals(path, present, name, full)

    target = new_archive(ARCHIVE / repo(main) / path.name)
    dev = path / ".dev"
    has_dev = present and os.path.lexists(dev)
    # A .dev that is a link is archived as what its folder holds, which may be shared with other
    # checkouts or lie in the worktree, gone with it: the sessions go straight into the archive.
    linked = has_dev and dev.is_symlink()
    real_dev = has_dev and dev.is_dir() and not linked
    # The sessions go into .dev/ before anything else changes, in the pane dev rm runs in, so
    # stopping dev rm here leaves the worktree, its session and the tmux client as they were, but
    # for a sessions/ the next dev rm completes. Without a .dev/ folder, as a dev rm stopped right
    # after the move leaves a worktree, they join the latest archive of the name, which dev <branch>
    # restores, not a newer one hiding it; with no archive, one of their own beside where a .dev/
    # that is a file goes, which dev <branch> leaves alone.
    into = dev if real_dev else target if linked else target.with_name(f"{target.name}-sessions")
    if linked and (dev / "sessions").is_dir():
        # Their only copy may be in the worktree, gone with it: copied whole, or dev rm stops here.
        try:
            shutil.copytree(dev / "sessions", target / "sessions", symlinks=True, dirs_exist_ok=True)
        except (OSError, shutil.Error) as error:
            raise Fail(f"could not copy {dev / 'sessions'} into {target}, so nothing is removed: "
                       f"{str(error)[:300]}")
    try:
        if not real_dev and not linked:
            into = latest_archive(target.parent) or into
        resumes, top = archive_sessions(path, into)
    except Exception as error:
        print(f"dev: warning: could not archive the agent sessions: {str(error) or type(error).__name__}",
              file=sys.stderr)
        resumes, top = [], 0
    # Exports can take minutes, so every refusal is checked again, on the worktree and session as
    # they are now: an agent in the session may have started something meanwhile.
    finish_remove(main, entry, path, name, dev, target, into, real_dev, resumes, top, delete_branch, keep_tmp)


def finish_remove(main, entry, path, name, dev, target, into, real_dev, resumes, top, delete_branch, keep_tmp):
    present = path.is_dir()
    full = keyed(name)
    has_dev = present and os.path.lexists(dev)
    if real_dev and not (has_dev and dev.is_dir() and not dev.is_symlink()):
        real_dev = False
    linked = has_dev and dev.is_symlink()
    refusals(path, present, name, full)

    # Killing the session a client is on would end the client: every client on it goes to the main
    # checkout's session first.
    switched = clients_of(full) if full else []
    if switched:
        home = made_session(session(main, main), main)
        for client in switched:
            tmux("switch-client", "-c", client, "-t", f"={home}", check=False)
    messages = []
    if linked:
        target.parent.mkdir(parents=True, exist_ok=True)
        if dev.is_dir():
            # sessions/ is in the archive already, merged with what this dev rm archived.
            root = {"sessions"} | (set() if keep_tmp else {"tmp"})
            skip = lambda folder, names: [n for n in names if n in root] if folder == str(dev) else []
            shutil.copytree(dev, target, symlinks=True, ignore=skip, dirs_exist_ok=True)
        else:
            shutil.copy2(dev, target, follow_symlinks=False)
        where = os.readlink(dev)
        dev.unlink()
        messages.append(f"archived .dev/, a link to {where}, which is left as it is, to {target}")
    elif has_dev:
        if not keep_tmp:
            shutil.rmtree(dev / "tmp", ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dev), target)
        if real_dev:
            into = target
        messages.append(f"archived .dev/ to {target}")
    if top:
        messages.append(f"archived {top} agent session(s), with their subagents', to {into / 'sessions'}; "
                        f"in {path} again, resume one with what index.txt there lists:\n"
                        + "\n".join(f"  {line}" for line in resumes))
    with repo_lock(main):
        git(main, "worktree", "remove", "-f", "-f", str(path))
    messages.append(f"removed {path}")
    if "branch" in entry:
        messages.append(remove_branch(main, label(entry), delete_branch))
    for message in messages:
        print(f"dev: {message}")
    for client in switched:
        tmux("display-message", "-c", client, plain(f"dev: {messages[-1]}"), check=False)
    # Last: dev rm may be running in this very session.
    if full:
        kill_session(full)


def end_session(agents, full, main, message):
    """End agents, then the session full, first moving a client that is in it to the main
    checkout's session, or to its last session outside a repository."""
    kill_agents(agents)
    # Every client on it, not only one dev runs in: killing a session ends the clients on it.
    clients = clients_of(full)
    if clients:
        other = made_session(session(main, main), main) if main else \
            next((f for f, _, _ in dev_sessions() if f != full), None)
        for client in clients if other else []:
            tmux("switch-client", "-c", client, "-t", f"={other}", check=False)
    print(f"dev: {message}")
    kill_session(full)


def cmd_close(name, force):
    main = main_checkout()
    if name is None:
        full = client_session()
        if not full or not is_dev_session(full):
            # Not in one: pick among the open ones, this repository's in a repository.
            if not sys.stdin.isatty():
                raise Fail("not in a session dev made; name " + ("the branch" if main else "it"))
            mine = slug(repo(main)) if main else None
            opens = [(f, n, p) for f, n, p in dev_sessions()
                     if not main or n == mine or n.startswith(f"{mine}/")]
            choice = pick([f"{n}\t{p}\t{f}" for f, n, p in opens], "open sessions")
            if not choice:
                return
            full = choice[2]
    elif main:
        entries = worktrees(main)
        if entries[0].get("branch") == f"refs/heads/{name}":
            open_name = session(main, main)
        else:
            entry = named(entries, name)
            if entry and "branch" in entry and entry["branch"] != f"refs/heads/{name}":
                raise Fail(f"{entry['worktree']} has {label(entry)} checked out, not {name}")
            open_name = session_for(main, entry, name)
        full = keyed(open_name)
    else:
        open_name, full = name, keyed(name)
    if name is None:
        name = open_name = full[3:]
    if not force:
        refuse_running(open_name, name, full, f"tmux session {full} is still running, window.pane and command; dev close -f "
                                              "ends it anyway:")
    # An agent outlives its pane in hc: ended with the session, not left running in the background.
    agents = still_running(open_name, full)[0] if force else []
    if full:
        return end_session(agents, full, main, f"closed session {full}; the worktree stays, dev opens it again")
    if not agents:
        raise Fail(f"no open session for {name}; dev ls lists the open ones")
    kill_agents(agents)
    print(f"dev: ended {', '.join(agent['name'] for agent in agents)}, which ran on without a session")
