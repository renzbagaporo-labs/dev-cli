"""dev wt rm and dev wt close: removing a worktree once its .dev/ is archived, and ending a session."""

import contextlib
import os
import shutil
import sys
from pathlib import Path

from cli.archive import archive_sessions, latest_archive, new_archive, note_branch
from cli.branches import born, remove_branch
from cli.restore import opened
from common.agents import kill_agents
from common.caller import caller
from common.conversations import left_running, refuse_jobs, settle, uncovered
from common.layouts import forget, refuse_others, save
from common.names import refuse_running, still_running
from common.renames import at_work, notes_of, settled, since_rename
from common.repositories import (
    called, common_dir, dev_worktrees, find, foreign, label, main_checkout, named, owner, reachable, repo, repo_lock, typed, within, worktrees,
)
from common.runtime import ARCHIVE, LOCK, NAMES, Fail, git, ident, patience, refuse, slug, tmux
from common.sessions import (
    client_session, clients_of, dev_sessions, is_dev_session, keyed, kill_session,
    managed_sessions, message, pick, session, session_for,
)
from common.trust import moved as trust_moved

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
            raise Fail(f"no open session {name} of a worktree dev made; dev wt ls lists the open ones, "
                       "and in the repository dev wt rm <branch> removes a closed one")
    main = Path(worktrees(path)[0]["worktree"])
    entry = find(dev_worktrees(main)[1:], path)
    if not entry:
        raise Fail(f"{path} is a worktree dev did not make; dev wt rm leaves it alone")
    return main, entry


def not_for_agents(command):
    if caller():
        raise Fail(f"{command} is for the developer to run in a shell, not for an agent; nothing is done")


def cmd_rm(name, delete_branch, keep_tmp):
    not_for_agents("dev wt rm")
    main = main_checkout()
    if not main:
        main, entry = rm_outside(name)
        if entry:
            remove(main, entry, delete_branch, keep_tmp)
        return
    entries = worktrees(main)
    if name is None:
        choice = pick([f"{session(main, e['worktree'])}\t{label(e)}\t{e['worktree']}"
                       for e in dev_worktrees(main)[1:]])
        if not choice:
            return
        entry = find(entries, choice[2])
    else:
        with settled(main, name):
            entry = called(main, worktrees(main), name, "rm")
            if not entry:
                if had := named(entries, name):
                    raise Fail(f"{had['worktree']} was removed meanwhile, by another dev")
                gone = session_for(main, None, name)
                stale = keyed(gone, main)
                refuse_running(gone, name, stale, f"{gone} is open still, and this runs there, each after its window.pane. "
                                                  f"Quit it first, or dev wt close -f {name} ends it all:")
                if not stale:
                    now = since_rename(main, name)
                    raise Fail(f"no worktree for {name}" + (f", which is {typed(now)} since a dev wt rename; dev wt rm {typed(now)} removes that" if now else ""))
                return end_session([], stale, main, f"ended session {stale}, whose worktree is gone")
    if entry.get("locked") != LOCK:
        raise Fail(f"{entry['worktree']} is a worktree dev did not make; dev wt rm leaves it alone")
    if foreign(main, entry["worktree"]):
        raise Fail(f"{entry['worktree']} belongs to {foreign(main, entry['worktree'])}, of which this is a copy; "
                   "dev wt rm it there")
    remove(main, entry, delete_branch, keep_tmp)


def refusals(path, present, name, full, wanted):
    """Refuse to remove the worktree at path, which a command calls wanted, while it holds work that would be lost, or something
    runs in its session name, the open one full or None."""
    if present:
        if file := notes_of(path):
            at_work(file, path)
        refuse_others(path, name)
        refuse_jobs(path)
        refuse(git(path, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none").stdout,
               f"{path} has uncommitted changes:")
        # A worktree inside it, as an agent makes one under .dev/tmp/<task>/, goes with it, work and all.
        refuse("\n".join(within(path)), f"these worktrees are inside {path} and would be deleted with it; git worktree remove each first:")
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
    refuse_running(name, wanted, full, f"{name} is open still, and this runs there, each after its window.pane; finish or quit it first:")


def remove(main, entry, delete_branch, keep_tmp):
    """Archive .dev/, remove the worktree entry of main, its session and, when merged, its branch."""
    path = Path(entry["worktree"])
    with settled(main, path.name):
        current = find(worktrees(main), path)
        if not current or label(current) != label(entry):
            raise Fail(f"{path} was removed meanwhile, or has another branch now")
        with patience(f"archiving what {path.name} has, and removing it"):
            locked_remove(main, current, delete_branch, keep_tmp)


def locked_remove(main, entry, delete_branch, keep_tmp):
    path = Path(entry["worktree"])
    name = session(main, path)

    # Every refusal first; nothing has changed yet when one fires.
    present = path.is_dir()
    if not present:
        reachable(main, path)
    settle(name)
    full = keyed(name, main)
    refusals(path, present, name, full, typed(entry))

    # Of the branch, but where another is checked out than its folder is called by.
    of = label(entry) if ident(label(entry)) == path.name else ""
    target = new_archive(ARCHIVE / repo(main) / path.name)
    dev = path / ".dev"
    has_dev = present and os.path.lexists(dev)
    # A .dev that is a link is archived as what its folder holds, which may be shared with other
    # checkouts or lie in the worktree, gone with it: the sessions go straight into the archive.
    linked = has_dev and dev.is_symlink()
    real_dev = has_dev and dev.is_dir() and not linked
    # The sessions go into .dev/ before anything else changes, in the pane dev wt rm runs in, so
    # stopping dev wt rm here leaves the worktree, its session and the tmux client as they were, but
    # for a sessions/ the next dev wt rm completes. Without a .dev/ folder, as a dev wt rm stopped right
    # after the move leaves a worktree, they join the latest archive of the name, which dev wt open <branch>
    # restores, not a newer one hiding it; with no archive, one of their own beside where a .dev/
    # that is a file goes, which dev wt open <branch> leaves alone.
    into = dev if real_dev else target if linked else target.with_name(f"{target.name}-sessions")
    if linked and (dev / "sessions").is_dir():
        # Their only copy may be in the worktree, gone with it: copied whole, or dev wt rm stops here.
        try:
            shutil.copytree(dev / "sessions", target / "sessions", symlinks=True, dirs_exist_ok=True)
        except (OSError, shutil.Error) as error:
            raise Fail(f"could not copy {dev / 'sessions'} into {target}, so nothing is removed: "
                       f"{str(error)[:300]}")
    try:
        if not real_dev and not linked:
            into = latest_archive(target.parent, of) or into
        resumes, top = archive_sessions(main, path, into)
    except Exception as error:
        print(f"dev: warning: could not archive the agent sessions: {str(error) or type(error).__name__}",
              file=sys.stderr)
        resumes, top = [], 0
    if top and not real_dev and not linked:
        note_branch(into, of)
    # Exports can take minutes, so every refusal is checked again, on the worktree and session as
    # they are now: an agent in the session may have started something meanwhile.
    finish_remove(main, entry, path, name, dev, target, into, of, real_dev, resumes, top, delete_branch, keep_tmp)


def finish_remove(main, entry, path, name, dev, target, into, of, real_dev, resumes, top, delete_branch, keep_tmp):
    present = path.is_dir()
    full = keyed(name, main)
    has_dev = present and os.path.lexists(dev)
    if real_dev and not (has_dev and dev.is_dir() and not dev.is_symlink()):
        real_dev = False
    linked = has_dev and dev.is_symlink()
    refusals(path, present, name, full, typed(entry))

    tell = move_clients(full, main) if full else lambda what: None
    messages, kept = [], []  # kept: what the archive has, which is said last, with where it is.
    if linked:
        target.parent.mkdir(parents=True, exist_ok=True)
        if dev.is_dir():
            # sessions/ is in the archive already, merged with what this dev wt rm archived.
            root = {"sessions"} | (set() if keep_tmp else {"tmp"})
            skip = lambda folder, names: [n for n in names if n in root] if folder == str(dev) else []
            shutil.copytree(dev, target, symlinks=True, ignore=skip, dirs_exist_ok=True)
        else:
            shutil.copy2(dev, target, follow_symlinks=False)
        note_branch(target, of, moved=True)
        where = os.readlink(dev)
        dev.unlink()
        kept.append(f"archived .dev/, a link to {where}, which is left as it is, to {target}")
    elif has_dev:
        if not keep_tmp:
            shutil.rmtree(dev / "tmp", ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dev), target)
        note_branch(target, of, moved=True)
        if real_dev:
            into = target
        kept.append(f"archived .dev/ to {target}")
    if top:
        index = into / "sessions/index.txt"
        lines = [f"  {line}" for line in resumes[-5:]] + [f"  and {len(resumes) - 5} more: {index}"] * (len(resumes) > 5)
        kept.insert(0, f"archived {top} agent session(s), with their subagents', to {into / 'sessions'}; "
                       f"in {path} again, resume one with what index.txt there lists:\n" + "\n".join(lines))
        if len(kept) == 1:
            kept.append(f"the archive is {into}")
    try:
        with repo_lock(main):
            git(main, "worktree", "remove", "-f", "-f", str(path))
        messages.append(f"removed {path}")
        failed = None
    except (Fail, OSError) as error:
        if os.path.lexists(path):
            for message in messages + kept:  # Where .dev/ went, all the same.
                print(f"dev: {message}")
            raise
        failed = f"{path} is gone, but git failed on the way, so what else it has of the worktree, and its branch, may be left: {error}"
        messages.append(failed)
    with contextlib.suppress(Fail):
        forget(name, None)
    trust_moved(path)
    if "branch" in entry and not failed:
        try:
            messages.append(remove_branch(main, label(entry), delete_branch))
        except (Fail, OSError) as error:  # The worktree is gone, so the rest is done.
            failed = f"the branch {label(entry)} is left, as git failed: {error}"
            messages.append(failed)
    for message in messages + kept:
        print(f"dev: {message}", file=sys.stderr if message is failed else sys.stdout, flush=True)
    tell(failed or f"removed {name}")
    # Last: dev wt rm may be running in this very session.
    if full:
        kill_session(full)
    if failed:
        sys.exit(1)


def move_clients(full, main):
    """Move every client on the session full, as killing it would end them, to the main checkout's session, or outside a
    repository to another open one. A function that tells each of them what became of full, and where it is now."""
    clients = clients_of(full)
    other = clients and (opened(session(main, main), main) if main else
                         next((f for f, _, _ in dev_sessions() if f != full), None))
    for client in clients if other else []:
        tmux("switch-client", "-c", client, "-t", f"={other}", check=False)

    def tell(what):
        command, *rest = message(f"dev: {what}; this terminal is on {other} now") if clients and other else [""]
        for client in clients if command else []:
            tmux(command, "-c", client, *rest, check=False)
    return tell


def end_session(agents, full, main, said):
    """End agents, then the session full, whose clients are moved first, and say so, them only the part before a ;."""
    kill_agents(agents)
    move_clients(full, main)(said.partition(";")[0])
    print(f"dev: {said}")
    kill_session(full)


def cmd_close(name, force):
    not_for_agents("dev wt close")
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
        with settled(main, name):
            entries = worktrees(main)
            if entries[0].get("branch") == f"refs/heads/{name}":
                open_name = session(main, main)
            else:
                open_name = session_for(main, called(main, entries, name, "close"), name)
    else:
        open_name = name
    ours = main if name else None
    if name is None:
        name = open_name = full[3:]
        path = next((path for one, _, path in dev_sessions() if one == full), "")
        if main and (entry := find(worktrees(main), path)):
            name = typed(entry)
    repo_name, _, folder = open_name.partition("/")
    holders = {common_dir(holder): Path(holder) for file in (NAMES.iterdir() if folder and NAMES.is_dir() else ())
               if slug(file.name) == repo_name and (holder := owner(file.name))}
    with contextlib.ExitStack() as locks:
        for _, holder in sorted(one for one in holders.items() if one[0]):
            locks.enter_context(settled(holder, folder))
        close(main, name, open_name, keyed(open_name, ours), force)


def close(main, name, open_name, full, force):
    """End the session open_name, that is full or None, which you called name, with force also what runs in it."""
    settle(open_name)
    if not force:
        refuse_running(open_name, name, full, f"{open_name} stays open, as this runs there, each after its window.pane. Quit it first, or "
                                              f"dev wt close -f {name} ends it all, after which dev wt open {name} offers to bring it back:", uncovered)
    # An agent outlives its pane in hc: ended with the session, not left running in the background.
    agents = still_running(open_name, full)[0] if force else []
    if full:
        with contextlib.suppress(OSError, Fail):  # It ends all the same.
            save(full, closed=True)
        path = next((path for one, _, path in dev_sessions() if one == full), "")
        gone = [f"{agent['name'] or agent['kind']}" for agent in agents if uncovered(agent)]
        kill_agents(agents)  # First, as Claude Code says only then what it leaves.
        on = left_running(path) if path else ""
        return end_session([], full, main, f"closed session {full}; the worktree stays, dev wt open opens it again" + (f"\ndev: {on}" if on else "") + (
            f"\ndev: {len(gone)} of its agents dev cannot bring back, but its kind's own list has the conversation: {', '.join(gone)}" if gone else ""))
    if not agents:
        raise Fail(f"no open session for {name}; dev wt ls lists the open ones")
    kill_agents(agents)
    print(f"dev: ended {', '.join(agent['name'] for agent in agents)}, which ran on without a session")
