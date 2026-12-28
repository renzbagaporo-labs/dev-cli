"""dev rename: a worktree's folder, session and branch by another name, with its .dev/, its archive and its agents."""

import contextlib
import os
import re
import shlex
import sys
import time
from pathlib import Path

from cli.archive import agent_sessions, drop_snapshots
from common.agents import RESUMED, HcDown, again, hc_agents, hc_call, kill_agents, move_agents
from common.caller import caller
from common.names import Titles, clean, live_agents, shown_by, what_runs
from common.renames import all_notes, notes_of, read_notes, refuse_unfinished, to_finish, unfinished, write_notes
from common.repositories import (
    called, common_dir, find, foreign, label, named, repo, repo_lock, require_repo, within, worktree_lock, worktrees,
)
from common.runtime import ARCHIVE, LOCK, Fail, commandline, git, held, ident, processes, refuse, same
from common.sessions import busy_lines, client_session, keyed, rename_session, session

# What git has in its folder for a worktree while it is in the middle of something, whose end needs the branch as it was.
UNDER_WAY = {"rebase-merge": "rebase", "rebase-apply": "rebase", "MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick",
             "REVERT_HEAD": "revert", "sequencer": "cherry-pick or revert", "BISECT_LOG": "bisect"}
ENDS = 20  # Seconds an agent has to end in.


def cmd_rename(names, yes):
    if caller():
        raise Fail("dev rename is for the developer to run in a shell, as it ends the worktree's agents and starts them again")
    main = require_repo("dev rename")
    file, doing = which(main, names[0] if len(names) == 2 else "", names[-1])
    with contextlib.ExitStack() as locks:
        for folder in sorted({Path(doing["old"]).name, Path(doing["new"]).name}):
            locks.enter_context(worktree_lock(main, folder))
        stopped = read_notes(file).get("doing")
        if stopped and stopped != doing:
            raise Fail(f"another dev rename of it was stopped on the way; this finishes it:\n\n  {to_finish(stopped)}\n")
        moved = stopped and same(notes_of(doing["new"]) or "", file)
        if not moved:
            refusals(main, file, doing)
        moves = doing["old"] != doing["new"]
        asked = returning(main, doing) if moves and not moved else []
        if asked and not (yes or agreed(main, doing, asked)):
            raise Fail("nothing is renamed")
        locks.enter_context(repo_lock(main))
        # No agent starts from here on, also none that this ends, whose pane waits for the lock; a dev rename that is killed frees it.
        locks.enter_context(held("agents", "an agent to start"))
        if not moved:
            refusals(main, file, doing)
            if moves:
                ended = end(main, doing, file, asked)
                note(main, doing, file)
            write_notes(file, {**read_notes(file), "doing": doing})
        try:
            finish(main, doing, file)
        except (Fail, OSError) as error:
            if not moved and moves and same(notes_of(doing["old"]) or "", file):
                write_notes(file, {**read_notes(file), "doing": None})
                raise Fail(f"nothing is renamed: {error}")
            raise Fail(f"not all is renamed: {error}\nWhen that is put right, this does the rest:\n\n  {to_finish(doing)}\n")
    print(f"dev: {session(main, doing['old'])} is now {session(main, doing['new'])}, in {doing['new']}, on branch {doing['to']}"
          if moves else f"dev: the branch of {doing['new']} is now {doing['to']}")
    if asked:
        print(f"dev: {', '.join(agent['name'] for agent, _, _ in asked if agent['id'] in ended)} start again in their panes")
    if moves:
        advise(main, doing, file)
    remote(main, doing)


def which(main, old, new):
    """(the file for its notes, what is to be done) for the worktree called old, by default that of the session dev runs in:
    that of a dev rename to new that was stopped on the way, else a new one."""
    entries = worktrees(main)
    here = (client_session() or "")[3:]
    for file, doing in unfinished(main):
        if doing["to"] == new and (old in (doing["from"], doing["to"]) if old else
                                   here in (session(main, doing["old"]), session(main, doing["new"]))):
            return file, doing
    if old:
        refuse_unfinished(main, old)
    refuse_unfinished(main, new)
    if entries[0].get("branch") == f"refs/heads/{old}" if old else here == session(main, main):
        raise Fail(f"{main} is the main checkout, which dev rename leaves alone; git branch -m renames its branch")
    entry = called(main, entries, old, "rename", f" {new}") if old else next(
        (entry for entry in entries[1:] if here == session(main, entry["worktree"])), None)
    if not entry:
        raise Fail(f"no worktree for {old}" if old else "not in the session of a worktree; dev rename <old> <new> says which one")
    path = Path(entry["worktree"])
    if entry.get("locked") != LOCK:
        raise Fail(f"{path} is a worktree dev did not make; dev rename leaves it alone")
    if other := foreign(main, path):
        raise Fail(f"{path} belongs to {other}, of which this is a copy; dev rename it there")
    if not (file := notes_of(path)):
        raise Fail(f"{path} is gone or no worktree any more; dev rm {label(entry)} removes what is left of it")
    busy = next((what for name, what in UNDER_WAY.items() if (file.parent / name).exists()), None)
    if busy:
        raise Fail(f"a git {busy} is under way in {path}; finish or abort it first")
    if "branch" not in entry:
        raise Fail(f"{path} has no branch checked out; git switch -c <name> there makes one")
    doing = {"from": label(entry), "to": new, "old": str(path), "new": str(path.with_name(ident(new)))}
    if doing["from"] == new and doing["old"] == doing["new"]:
        raise Fail(f"{path} has that name already, and the branch {new}")
    return file, doing


def refusals(main, file, doing):
    """Refuse to rename while something is in the way of the new name, or would not outlive the move."""
    old, new, entries = Path(doing["old"]), Path(doing["new"]), worktrees(main)
    entry = find(entries, old)
    if not entry or entry.get("branch") != f"refs/heads/{doing['from']}":
        raise Fail(f"{old} was renamed, removed or switched to another branch meanwhile")
    if git(main, "check-ref-format", "--branch", doing["to"], check=False).stdout.strip() != doing["to"]:
        raise Fail(f"{doing['to']} is no name git takes for a branch")
    one_case = (Path(common_dir(main)) / "head").exists()  # HEAD, by a file system that does not tell case apart.
    fold = str.casefold if one_case else str
    to = fold(doing["to"])
    for branch in git(main, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/").stdout.split():
        if fold(branch) == to and doing["to"] != doing["from"]:
            raise Fail(f"there is a branch {branch} already" + (
                "" if branch == doing["to"] else f", which the file system here does not tell from {doing['to']}"))
        if branch != doing["from"] and (fold(branch).startswith(f"{to}/") or to.startswith(f"{fold(branch)}/")):
            raise Fail(f"git cannot have the branch {doing['to']} beside {branch}")
    if old == new:
        return
    name = session(main, new)
    if os.path.lexists(new):
        raise Fail(f"{new} is there already")
    if taken := named([entry, *(other for other in entries[1:] if other is not entry)], doing["to"]):
        raise Fail(f"git has a worktree of that name already, {taken['worktree']}")
    if full := keyed(name):
        raise Fail(f"there is a tmux session {full} already; dev close {doing['to']} ends it")
    if agents := live_agents(Titles()).get(name):
        raise Fail(f"these agents run on in {name}; dev close -f {doing['to']} ends them:\n" + "\n".join(what_runs(None, agents)))
    refuse("\n".join(within(old)), f"these worktrees are inside {old}, and git would lose them; git worktree remove or move "
                                   "each first:")
    links = [line.partition("\t")[2] for line in git(old, "ls-files", "--stage", "-z").stdout.split("\0") if line.startswith("160000 ")]
    if (file.parent / "modules").is_dir() or any((old / link / ".git").exists() for link in links):
        raise Fail(f"git cannot move a worktree with submodules fetched. Once what is in them is pushed, in {old}:\n\n"
                   f"  git submodule deinit --all && rm -r {shlex.quote(str(file.parent / 'modules'))}\n")


def returning(main, doing, waiting=()):
    """[(agent, its session, "" for none yet, the words it is started again with)] of the agents of the worktree; Fail with all
    that runs there and cannot be ended and started again, but for the processes waiting."""
    name, found, stay = session(main, doing["old"]), [], []
    agents, running, full = live_agents(Titles()).get(name, []), processes(), keyed(name, main)
    refuse("\n".join(busy_lines(full, {*shown_by(agents), *waiting}) if full else []),
           f"tmux session {full} is still running, window.pane and command; finish or quit these first:")
    for agent in agents:
        try:
            found.append((agent, *comes_back(agent, running, doing)))
        except Fail as error:
            stay.append(f"{agent['name'] or agent['kind']}, {agent['pane'] or 'no pane'}: {error}")
    refuse("\n".join(stay), "nothing is renamed, as these agents cannot be ended and started again; quit them, or see to what is said:")
    return found


def comes_back(agent, running, doing):
    """(the session of the agent, the words it is started again with); Fail with why it cannot be, and how to go on."""
    kind, own = agent["kind"], agent["session"]
    if kind not in RESUMED:
        raise Fail("dev rename starts only Claude Code and Codex again")
    how = f"; after dev rename, {shlex.join([kind, *RESUMED[kind](own, doing['new'])])} goes on with its conversation" if own else ""
    if agent["state"] != "idle":
        raise Fail(f"it is {agent['state']}, not idle{how}")
    if not own:
        raise Fail("nothing tells for certain which conversation it has; when it is quit it says how to resume it"
                   + (f", to which -C {shlex.quote(doing['new'])} is to be added after dev rename" if kind == "codex" else ""))
    pid = agent["terminal"].get("labels", {}).get("dev.again", "")
    words = running.get(pid, ("", []))[1]
    if "__agent" not in words or not any(parent == pid and words[1:] == ["attach", agent["ref"]] for parent, words in running.values()):
        raise Fail(f"the dev that started it is not in a pane any more, or of before dev rename{how}")
    if kind == "claude" and not Titles().claude_log(own):
        own = ""  # Nothing was said in it yet.
    args = commandline(pid)
    args = args[args.index("__agent") + 2:]
    try:
        given, folder = again(kind, args, own, "")
    except Fail as error:
        raise Fail(f"{error}{how}")
    if any(re.search(re.escape(doing["old"]) + r"(?![\w.-])", word) for word in [*given, folder]):
        raise Fail(f"it was started with an option that names {doing['old']}{how}")
    return own, [kind, *again(kind, args, own, in_new(agent["terminal"].get("cwd") or doing["old"], doing))[0]]


def in_new(folder, doing):
    """The folder as it will be called."""
    return doing["new"] + folder[len(doing["old"]):] if f"{folder}/".startswith(f"{doing['old']}/") else folder


def agreed(main, doing, agents):
    """Whether you have the agents end, after what is said of each."""
    if not sys.stdin.isatty():
        raise Fail(f"{', '.join(agent['name'] for agent, _, _ in agents)} would end and start again, which dev asks about on a "
                   "terminal; --yes has it done without")
    print("These agents end, and start again in their panes with their conversations:")
    for agent, own, words in agents:
        print(f"\n  {agent['name']}{'' if own else ', which has no conversation yet'}\n    {shlex.join(words)}")
        text = ""
        with contextlib.suppress(Fail, HcDown):  # It ended meanwhile.
            text = hc_call("terminal.read", terminal=agent["ref"]).get("text") or ""
        for line in [clean(line) for line in text.splitlines() if re.search(r"\w", line)][-5:]:
            print(f"    | {line}")
    print("\nWhat is typed there and not sent is lost, and so are commands they run in the background. Claude Code also loses what "
          "arrow up offers, and /rewind for the edits up to now.")
    with contextlib.suppress(EOFError):
        return input(f"Rename {session(main, doing['old'])} to {session(main, doing['new'])}? [y/N] ").strip().lower() in ("y", "yes")
    return False


def end(main, doing, file, asked):
    """End the agents of asked, each noted first, which is what has the dev in its pane start it again; the ids of those that
    had not ended by themselves. Fail when it is no longer as it was when you were asked, before each and after the last."""
    ended, waiting, left = [], set(), asked
    known = {agent["id"]: own for agent, own, _ in asked}
    while True:
        now = {agent["id"]: own for agent, own, _ in returning(main, doing, waiting)}
        if any(known.get(one) != own for one, own in now.items()):
            raise Fail("nothing is renamed, as an agent was started or went to another conversation meanwhile")
        left = [one for one in left if one[0]["id"] in now]
        if not left:
            return ended
        (agent, own, _), *left = left
        noted = read_notes(file)
        write_notes(file, {**noted, "agents": {**noted.get("agents", {}), agent["id"]: own}})
        try:
            kill_agents([agent])
            wait_for_end(agent)
        except Fail:
            write_notes(file, noted)
            raise
        ended.append(agent["id"])
        waiting.add(agent["terminal"]["labels"]["dev.again"])


def wait_for_end(agent):
    deadline = time.monotonic() + ENDS
    while time.monotonic() < deadline:
        try:
            os.kill(int(agent["pid"]), 0)
        except ProcessLookupError:
            if not any(one["name"] == agent["ref"] for one in hc_agents()):
                return
        time.sleep(0.05)
    raise Fail(f"nothing is renamed, as {agent['name']} does not end")


def note(main, doing, file):
    """Note the conversations the worktree has as its own."""
    try:
        found = {one["id"] for one in agent_sessions(main, doing["old"])}
    finally:
        drop_snapshots()
    noted = read_notes(file)
    write_notes(file, {**noted, "conversations": sorted(found.union(noted.get("conversations", []))),
                       "folders": list(dict.fromkeys([*noted.get("folders", []), doing["old"], os.path.realpath(doing["old"])]))})


def finish(main, doing, file):
    """Rename what still has the old name, each step only when it is not done, and note that all is."""
    old, new = doing["old"], doing["new"]
    before, after = session(main, old), session(main, new)
    if old != new:
        if not same(notes_of(new) or "", file):
            git(main, "worktree", "move", "-f", "-f", old, new)
        elif not any(same(at, new) for one, at in all_notes(main) if one == file):
            git(main, "worktree", "repair", new)  # The folder moved, and git was stopped before it noted that.
    rename_branch(main, doing)
    if old != new:
        if full := keyed(before, main) or keyed(after, main):
            rename_session(full, after, new)
        # Those that started in the new folder after a dev rename that was stopped.
        if left := move_agents(lambda terminal: after if terminal["labels"]["dev.session"] == before else None):
            raise Fail(f"{', '.join(left)} could not be given the new name")
        move_archive(ARCHIVE / repo(main) / Path(old).name, ARCHIVE / repo(main) / Path(new).name)
    write_notes(file, {**read_notes(file), "doing": None})


def rename_branch(main, doing):
    """Rename the branch, with its settings, and have what names it as a base name the new one."""
    old, new, where = doing["from"], doing["to"], doing["new"]
    is_there = lambda name: not git(main, "show-ref", "--verify", "--quiet", f"refs/heads/{name}", check=False).returncode
    if old == new:
        return
    if git(where, "symbolic-ref", "--quiet", "HEAD").stdout.strip() == f"refs/heads/{old}":
        if is_there(new):  # git was stopped after the first of the three things it does.
            git(where, "symbolic-ref", "HEAD", f"refs/heads/{new}")
        else:
            git(where, "branch", "-m", old, new)
    settings = git(main, "config", "--local", "--null", "--list").stdout.split("\0")
    if any(line.startswith(f"branch.{old}.") for line in settings) and not is_there(old):
        git(main, "config", "--local", "--rename-section", f"branch.{old}", f"branch.{new}")
        settings = git(main, "config", "--local", "--null", "--list").stdout.split("\0")
    for key, _, value in (line.partition("\n") for line in settings):
        if value == f"refs/heads/{old}" and (key == "dev.base" or re.fullmatch(r"branch\..*\.devbase", key, re.DOTALL)):
            git(main, "config", "--local", key, f"refs/heads/{new}")


def move_archive(old, new):
    """Have the archives in the folder old in the folder new; one of a name that is there already stays, and is said."""
    if not old.is_dir():
        return
    new.mkdir(parents=True, exist_ok=True)
    for one in sorted(old.iterdir()):
        if os.path.lexists(new / one.name):
            print(f"dev: {new / one.name} is there already, so {one} stays; move what you need from it by hand", file=sys.stderr)
        else:
            one.rename(new / one.name)
    with contextlib.suppress(OSError):
        old.rmdir()


def advise(main, doing, file):
    """Say what goes by the old folder still."""
    titles = Titles()
    logs = [log for own in read_notes(file).get("conversations", []) if (log := titles.claude_log(own))]
    if logs:
        latest = max(logs, key=lambda log: log.stat().st_mtime)
        print("dev: claude --continue and the list of claude --resume leave out the conversations of before. By id they go on, "
              f"as the latest does with:\n\n  claude --resume {latest.stem}\n")
    print("dev: what has the old folder's full path in it, as a virtualenv does, has to be made again")


def remote(main, doing):
    """Say how to rename the branch git push sends this one to, where there is one of the old name."""
    old, new = doing["from"], doing["to"]
    said = git(main, "for-each-ref", "--format=%(push:remotename)\t%(upstream:remotename)\t%(upstream:remoteref)", f"refs/heads/{new}")
    push, upstream, tracked = (said.stdout.rstrip("\n").split("\t") + ["", ""])[:3]
    push = push or "origin"
    if old == new or git(main, "show-ref", "--verify", "--quiet", f"refs/remotes/{push}/{old}", check=False).returncode:
        return
    up = "-u " if (upstream, tracked) == (push, f"refs/heads/{old}") else ""
    print(f"dev: the branch {old} on {push} stays. To rename it too, which closes a pull request from it:\n\n"
          f"  git push {up}{shlex.quote(push)} {shlex.quote(new)}\n  git push {shlex.quote(push)} --delete {shlex.quote(old)}\n")
