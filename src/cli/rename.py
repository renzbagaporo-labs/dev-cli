"""dev rename: a worktree's folder, session and branch by another name, with its .dev/, its archive and its agents."""

import contextlib
import os
import re
import shlex
import sys
import time
from pathlib import Path

from cli.archive import agent_sessions, branch_of, drop_snapshots, note_branch
from common.agents import RESUMED, HcDown, HcRefused, again, hc_agents, hc_call, move_agents, returns
from common.caller import caller
from common.conversations import move, now_in, open_in, refuse_jobs
from common.names import Titles, clean, live_agents, shown_by, what_runs
from common.renames import all_notes, notes_of, read_notes, refuse_unfinished, take_agent, to_finish, unfinished, write_notes
from common.repositories import (
    called, common_dir, find, foreign, label, named, repo, repo_lock, require_repo, within, worktree_locks, worktrees,
)
from common.runtime import ARCHIVE, LOCK, Fail, git, held, ident, processes, refuse, same, sane
from common.sessions import busy_lines, client_session, is_dev_session, keyed, rename_session, session

# What git has in its folder for a worktree while it is in the middle of something, whose end needs the branch as it was.
UNDER_WAY = {"rebase-merge": "rebase", "rebase-apply": "rebase", "MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick",
             "REVERT_HEAD": "revert", "sequencer": "cherry-pick or revert", "BISECT_LOG": "bisect"}
ENDS = 20  # Seconds an agent has to end in.


def cmd_rename(names, yes):
    if caller():
        raise Fail("dev rename is for the developer to run in a shell, as it ends the worktree's agents and starts them again")
    if not all(names):
        raise Fail("a name for dev rename is empty")
    main = require_repo("dev rename")
    file, doing = which(main, names[0] if len(names) == 2 else "", names[-1])
    stopped, moves, asked, ended = "commit" in doing, doing["old"] != doing["new"], [], []
    if moves and not stopped:
        try:
            refusals(main, file, doing)
            asked = returning(main, doing)
            if asked and not (yes or agreed(main, doing, asked)):  # Without a lock, as you may take your time.
                raise Fail("nothing is renamed")
        except KeyboardInterrupt:
            raise Fail("nothing is renamed: you stopped it")
    with contextlib.ExitStack() as locks:
        for lock in worktree_locks(main, {Path(doing["old"]).name, Path(doing["new"]).name}):
            locks.enter_context(lock)
        if dict(unfinished(main)).get(file) != (doing if stopped else None):
            raise Fail("another dev rename of it ran meanwhile; try again")
        locks.enter_context(repo_lock(main))
        # No agent starts from here on, also none that this ends, whose pane waits for the lock; a dev rename that is killed frees it.
        locks.enter_context(held("agents", "an agent to start"))
        at_work(file, doing["new"] if stopped else doing["old"])
        if not stopped:
            try:
                refusals(main, file, doing)
            except KeyboardInterrupt:
                raise Fail("nothing is renamed: you stopped it")
            if moves:
                ended = end(main, doing, file, asked)
        try:
            if not stopped:
                if moves:
                    note(main, doing, file)
                write_notes(file, {**read_notes(file), "doing": {**doing, "commit": commit_of(main, doing["from"])}})
            finish(main, read_notes(file)["doing"], file)
        except (Fail, OSError, KeyboardInterrupt) as error:
            error = "you stopped it" if isinstance(error, KeyboardInterrupt) else error
            if not dict(unfinished(main)).get(file):
                raise Fail(f"nothing is renamed: {error}{start_again(ended)}")
            raise Fail(f"not all is renamed: {error}\nWhen that is put right, this does the rest:\n\n  {to_finish(doing)}\n")
    print(f"dev: {session(main, doing['old'])} is now {session(main, doing['new'])}, in {doing['new']}, on branch {doing['to']}"
          if moves else f"dev: the branch of {doing['new']} is now {doing['to']}")
    if ended:
        late = any(words[0] == "opencode" and own for _, own, words in asked)
        print(f"dev: {', '.join(ended)} start again in their panes now, with their conversations" + (
            "; OpenCode takes its session along first, which can take half a minute, and its pane says how far it is" if late else ""))
    if moves:
        advise(main, doing, file)
    remote(main, doing)


def which(main, old, new):
    """(the file for its notes, what is to be done) for the worktree called old, by default that of the session dev runs in:
    that of a dev rename to new that was stopped on the way, else a new one."""
    entries = worktrees(main)
    here = full[3:] if is_dev_session(full := client_session() or "") else ""
    for file, doing in unfinished(main):
        if doing["to"] == new and (old in (doing["from"], doing["to"]) if old else
                                   here in (session(main, doing["old"]), session(main, doing["new"]))):
            return file, doing
    if old:
        refuse_unfinished(main, old)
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
    at_work(file, path)
    if "branch" not in entry:
        raise Fail(f"{path} has no branch checked out; git switch -c <name> there makes one")
    doing = {"from": label(entry), "to": new, "old": str(path), "new": str(path.with_name(ident(new)))}
    if doing["from"] == new and doing["old"] == doing["new"]:
        raise Fail(f"{path} has that name already, and the branch {new}")
    return file, doing


def at_work(file, path):
    """Fail while git is in the middle of something in the worktree at path, whose notes are in file."""
    if busy := next((what for name, what in UNDER_WAY.items() if (file.parent / name).exists()), None):
        raise Fail(f"a git {busy} is under way in {path}; finish or abort it first")


def refusals(main, file, doing):
    """Refuse to rename while something is in the way of the new name, or would not outlive the move."""
    for name in (doing["from"], doing["to"]):
        refuse_unfinished(main, name)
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
    refuse_jobs(old)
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
           f"these programs run still in {full}, each after its window.pane; finish or quit them first:")
    for agent in agents:
        try:
            found.append((agent, *comes_back(agent, running, doing)))
        except Fail as error:
            stay.append(f"{agent['name'] or agent['kind']}, {agent['pane'] or 'no pane'}: {error}")
    refuse("\n".join(stay), "dev rename cannot end these agents and start them again. Do what is said of each, or quit it, and then rename:")
    return found


def comes_back(agent, running, doing):
    """(the session of the agent, the words it is started again with); Fail with why it cannot be, and how to go on."""
    kind = agent["kind"]
    if kind == "agy":
        own = now_in(agent)[0]
        raise Fail("Antigravity would go on with its conversation in the new folder, but have its commands run in the old one. Quit it, "
                   "and start agy anew there after dev rename" + (
                       f"; agy --conversation {own} shows this conversation still, to read" if own else ""))
    if kind not in RESUMED:
        raise Fail("dev rename starts only Claude Code, Codex and OpenCode again")
    own, why, likely = now_in(agent)
    how = f"; after dev rename, {shlex.join([kind, *RESUMED[kind](own, doing['new'])])} goes on with its conversation" \
        if own and kind != "opencode" else ""
    if agent["state"] != "idle":
        why = {"working": "it is at work; wait until it has finished, or quit it", "blocked": "it waits for your answer"}
        raise Fail(why.get(agent["state"], "nothing tells whether it is idle; quit it") + how)
    if why == "background":
        raise Fail("it was moved to the background with the left arrow, and nothing tells which conversation it shows since. Quit "
                   "it, and after dev rename pick the conversation in the list of claude --resume" + (
                       f"; the one that was moved goes on with claude --resume {likely}" if likely else ""))
    if why == "fork":
        raise Fail("it is a copy of another conversation in which nothing was said yet, and which would be lost; say something in "
                   "it, or quit it")
    if own is None:
        raise Fail("nothing tells for certain which conversation it has; when it is quit it says how to resume it"
                   + (f", to which -C {shlex.quote(doing['new'])} is to be added after dev rename" if kind == "codex" else ""))
    if kind == "opencode" and own and (where := open_in(kind, own, agent["id"])):  # The others know that by what they show.
        raise Fail(f"its conversation is open in {where} too")
    back = returns(agent["terminal"])
    if not back:
        raise Fail(f"the dev that started it could not tell its worktree, or was of before dev rename{how}")
    if not same(back["notes"], notes_of(doing["old"]) or ""):  # Where it would look in vain once it is ended.
        raise Fail(f"the dev that started it looks for its notes elsewhere, as when the main checkout has moved since{how}")
    if not any(parent == str(back["pid"]) and words[1:] == ["attach", agent["ref"]] for parent, words in running.values()):
        raise Fail(f"the dev that started it is not in a pane any more{how}")
    try:
        given, folder = again(kind, back["args"], own, "")
    except Fail as error:
        raise Fail(f"{error}{how}")
    here = agent["terminal"].get("cwd") or doing["old"]
    for word in [*given, folder]:
        for path in (word, word.partition("=")[2]):  # In the new folder ../old is what it was no more.
            at = lambda base: os.path.normpath(os.path.join(base, path))
            if in_new(at(here), doing) != at(in_new(here, doing)) or re.search(re.escape(doing["old"]) + r"(?![\w.-])", path):
                raise Fail(f"it was started with an option that names {doing['old']}{how}")
    return own, [kind, *again(kind, back["args"], own, in_new(here, doing))[0]]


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
          "arrow up offers, and /rewind for the edits up to now. A model or mode chosen in an agent goes back to what it was "
          "started with." + virtualenv(doing["old"]))
    sane()
    with contextlib.suppress(EOFError):
        return input(f"Rename {session(main, doing['old'])} to {session(main, doing['new'])}? [y/N] ").strip().lower() in ("y", "yes")
    return False


def virtualenv(folder):
    """What to say of a virtualenv when the worktree at folder has one, "" else."""
    return (" What was started with a virtualenv of the worktree active, an agent or a shell, keeps the old folder in PATH and "
            "VIRTUAL_ENV.") if any(Path(folder).glob("*/pyvenv.cfg")) else ""


def end(main, doing, file, asked):
    """End the agents of asked, each noted first, which is what has the dev in its pane start it again; the names of those that
    had not ended by themselves. Fail when it is no longer as it was when you were asked, before each and after the last."""
    ended, waiting = [], set()
    known = {agent["id"]: own for agent, own, _ in asked}
    try:
        while True:
            now = returning(main, doing, waiting)
            if any(known.get(agent["id"]) != own for agent, own, _ in now):
                raise Fail("an agent was started or went to another conversation meanwhile")
            if not now:
                return ended
            agent, own, _ = now[0]
            # What is in its pane stays there, the dev that starts it again, also as the pane's own process, and a shell that ran it.
            waiting |= agent["under"] | {str(returns(agent["terminal"])["pid"])}
            noted = read_notes(file)
            write_notes(file, {**noted, "agents": {**noted.get("agents", {}), agent["id"]: own},
                               "panes": {**noted.get("panes", {}), agent["id"]: returns(agent["terminal"])["pid"]}})
            ended.append(agent["name"])
            try:
                hc_call("terminal.kill", terminal=agent["ref"])
            except HcRefused as error:
                if error.kind != "not_found":  # Else it ended meanwhile.
                    take_agent(file, agent["id"])
                    ended.pop()
                    raise
            wait_for_end(agent)
    except (Fail, HcDown, KeyboardInterrupt) as error:
        raise Fail(f"nothing is renamed: {'you stopped it' if isinstance(error, KeyboardInterrupt) else error}{start_again(ended)}")


def start_again(ended):
    """What is said of the agents that were told to end, by their names, "" without any."""
    return (f"\n\nOnce they have ended, these start again in their panes, with their conversations: {', '.join(ended)}. "
            "One that does not has the command for it in its pane.") if ended else ""


def wait_for_end(agent):
    """Fail when the agent, which was told to end, does not soon. Its note stays, as it may end later."""
    deadline = time.monotonic() + ENDS
    while time.monotonic() < deadline:
        try:
            os.kill(int(agent["pid"]), 0)
        except ProcessLookupError:
            if not any(one["name"] == agent["ref"] for one in hc_agents()):
                return
        time.sleep(0.05)
    raise Fail(f"{agent['name']} has not ended in {ENDS} s")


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
        move(lambda entry: after if entry.get("worktree") == before else None, str(old), str(new))
    move_archive(ARCHIVE / repo(main) / Path(old).name, ARCHIVE / repo(main) / Path(new).name, doing)
    notes = read_notes(file)
    write_notes(file, {**notes, "names": list(dict.fromkeys([*notes.get("names", []), doing["from"]])), "doing": None})


def commit_of(main, branch):
    """The commit of the branch, "" for none, also of one without a commit yet."""
    return git(main, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).stdout.strip()


def rename_branch(main, doing):
    """Rename the branch, with its settings, and have what names it as a base name the new one."""
    old, new, where = doing["from"], doing["to"], doing["new"]
    if old == new:
        return
    had, has, head = commit_of(main, old), commit_of(main, new), git(where, "symbolic-ref", "--quiet", "HEAD", check=False).stdout.strip()
    # git removes the one, makes the other and then changes HEAD and the settings, and may have been stopped between any two.
    on = head.removeprefix("refs/heads/")
    if on not in (old, new):
        raise Fail(f"{where} has {on or 'no branch'} checked out; this gets it back:\n\n  "
                   f"git -C {shlex.quote(where)} switch {shlex.quote(new) if has else shlex.quote(old) if had else f'-c {shlex.quote(new)}'}\n")
    if has and (had or on == old and has != doing["commit"]):
        raise Fail(f"a branch {old if on == new else new} was made meanwhile; rename or delete that one")
    if on == old:
        if had or not doing["commit"]:
            git(where, "branch", "-m", old, new)
        else:
            git(where, "update-ref", f"refs/heads/{new}", doing["commit"])
            git(where, "symbolic-ref", "HEAD", f"refs/heads/{new}")
    settings = git(main, "config", "--local", "--null", "--list").stdout.split("\0")
    if any(line.partition("\n")[0].rpartition(".")[0] == f"branch.{old}" for line in settings) and not commit_of(main, old):
        git(main, "config", "--local", "--rename-section", f"branch.{old}", f"branch.{new}")
        settings = git(main, "config", "--local", "--null", "--list").stdout.split("\0")
    for key, _, value in (line.partition("\n") for line in settings):
        if value == f"refs/heads/{old}" and (key == "dev.base" or re.fullmatch(r"branch\..*\.devbase", key, re.DOTALL)):
            git(main, "config", "--local", key, f"refs/heads/{new}")


def move_archive(old, new, doing):
    """Have the archives in the folder old, but for those of another branch, in the folder new, as those of the branch by its new
    name, also where both have the same folder; one of a name that is there already stays, and is said."""
    if not old.is_dir():
        return
    for one in sorted(old.iterdir()):
        if (of := branch_of(one)) not in (doing["from"], doing["to"], "", None):
            continue
        if old != new and os.path.lexists(new / one.name):
            print(f"dev: {new / one.name} is there already, so {one} stays; move what you need from it by hand", file=sys.stderr)
        else:
            if of:
                note_branch(one, doing["to"])
            new.mkdir(parents=True, exist_ok=True)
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
    print("dev: what has the old folder's full path in it, as a virtualenv does, has to be made again."
          + virtualenv(doing["new"]))


def remote(main, doing):
    """Say how to rename the branch git push sends this one to, where there is one of the name before, or of one it had once and
    tracks still."""
    old, new = doing["from"], doing["to"]
    if old == new:
        return
    said = git(main, "for-each-ref", "--format=%(push:remotename)\t%(upstream:remotename)\t%(upstream:remoteref)", f"refs/heads/{new}")
    push, upstream, tracked = (said.stdout.rstrip("\n").split("\t") + ["", ""])[:3]
    push, tracked = push or "origin", tracked.removeprefix("refs/heads/")
    tracks = tracked if upstream == push else ""
    # Any other it tracks, such as the one it was begun from, is not its own.
    had = {ident(old), *(Path(folder).name for folder in (doing["new"], *read_notes(notes_of(doing["new"])).get("folders", [])))}
    names = [name for name in dict.fromkeys([tracks if ident(tracks) in had else "", old]) if name and name != new
             and not git(main, "show-ref", "--verify", "--quiet", f"refs/remotes/{push}/{name}", check=False).returncode]
    if not names:
        return
    several, up = len(names) > 1, "-u " if tracks in names else ""
    print(f"dev: {'the branches' if several else 'the branch'} {' and '.join(names)} on {push} {'stay' if several else 'stays'}. To "
          f"have {new} there instead, which closes a pull request from {'them' if several else 'it'}:\n\n"
          f"  git push {up}{shlex.quote(push)} {shlex.quote(new)}\n" + "".join(f"  git push {shlex.quote(push)} --delete {shlex.quote(name)}\n" for name in names))
