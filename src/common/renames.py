"""What dev wt rename notes of a worktree, in git's own folder for it, .git/worktrees/<id>, which keeps its name and goes with the
worktree. JSON, each key only when there is something:

  conversations  the ids of those the worktree had by the time it was renamed. They are its own whatever folder they name, and
                 no other worktree's, also not one that has the old name since.
  folders        those the worktree had.
  names          the branches it was, until dev wt rename gave them another name.
  agents         {the id of an agent dev wt rename ends: its conversation, "" for none yet}, until its pane starts it again.
  panes          {the same id: the process of the dev in its pane, which does that}.
  doing          {from, to: the branch, old, new: the folder, commit: the branch's, "" for none yet} from before the folder
                 moves until all has the new name."""

import contextlib
import json
import os
import shlex
from pathlib import Path

from common.repositories import common_dir, find, repo, worktree_lock, worktrees
from common.runtime import ARCHIVE, Fail, ident, same

FILE = "dev-rename"

# What git has in its folder for a worktree while it is in the middle of something, whose end needs the branch as it was.
UNDER_WAY = {"rebase-merge": "rebase", "rebase-apply": "rebase", "MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick",
             "REVERT_HEAD": "revert", "sequencer": "cherry-pick or revert", "BISECT_LOG": "bisect"}


def notes_of(path):
    """The file for the worktree at path, there or not; None for a main checkout and where there is no worktree."""
    dotgit = Path(path or "/nowhere") / ".git"
    with contextlib.suppress(OSError):
        if dotgit.is_file():
            # Resolved, as git can name it by a path relative to the worktree, which moves.
            return Path(os.path.realpath(dotgit.parent / dotgit.read_text().removeprefix("gitdir:").strip())) / FILE
    return None


def all_notes(main):
    """[(the file for a worktree of the repository, there or not, the folder git has for it)]."""
    found, common = [], common_dir(main)
    for gitdir in sorted(Path(common).glob("worktrees/*/gitdir")) if common else []:
        with contextlib.suppress(OSError):
            found.append((Path(os.path.realpath(gitdir.parent)) / FILE, str((gitdir.parent / gitdir.read_text().strip()).parent)))
    return found


def read_notes(file):
    try:
        return json.loads(file.read_text())
    except (OSError, ValueError):
        return {}


def write_notes(file, notes):
    """Put notes in the file, whole or not at all; what is empty is left out."""
    new = file.with_name(f"{FILE}.new")
    new.write_text(json.dumps({key: value for key, value in notes.items() if value}))
    os.replace(new, file)


def take_agent(file, own):
    """The conversation noted for the agent of the id own, None without one, and no more noted; the lock on the agents is held."""
    notes = read_notes(file)
    session = notes.get("agents", {}).pop(own, None)
    notes.get("panes", {}).pop(own, None)
    if session is not None:
        write_notes(file, notes)
    return session


def take_over(path):
    """Put what the archive that .dev/ of the worktree at path was restored from has of dev wt rename in the worktree's own file."""
    archived = Path(path) / ".dev/sessions" / FILE
    if archived.is_file() and not (Path(path) / ".dev").is_symlink():
        notes, more = read_notes(notes_of(path)), read_notes(archived)
        write_notes(notes_of(path), {**notes, **{key: list(dict.fromkeys([*notes.get(key, []), *more.get(key, [])])) for key in more}})
        archived.unlink()


def since_rename(main, name):
    """The worktree of the repository that dev wt rename gave another branch name than name, None without one."""
    entries = worktrees(main)
    return next((entry for file, folder in reversed(all_notes(main)) if name in read_notes(file).get("names", [])
                 and (entry := find(entries, folder)) and entry.get("branch") != f"refs/heads/{name}"), None)


def unfinished(main):
    """[(the file, its doing)] of each dev wt rename in the repository that was stopped once the folder had the new name. One
    stopped before has changed nothing."""
    return [(file, doing) for file, _ in all_notes(main) if (doing := read_notes(file).get("doing"))
            and same(notes_of(doing["new"]) or "", file)]


def to_finish(doing):
    return f"dev wt rename {shlex.quote(doing['from'])} {shlex.quote(doing['to'])}"


def refuse_unfinished(main, name):
    """Fail while a dev wt rename from or to name, a branch or a worktree's folder, was stopped on the way."""
    for _, doing in unfinished(main):
        if name in (doing["from"], doing["to"]) or ident(name) in (Path(doing["old"]).name, Path(doing["new"]).name):
            raise Fail(f"dev wt rename was stopped on the way; this finishes it:\n\n  {to_finish(doing)}\n")


@contextlib.contextmanager
def settled(main, name):
    """The lock of the worktree called name, a branch or a worktree's folder, held for the with block; Fail while a dev wt rename
    of it was stopped on the way."""
    with worktree_lock(main, ident(name)):
        refuse_unfinished(main, name)
        yield


def conversations(main, path):
    """(the ids noted as those of the worktree at path, the folders it had, the ids that are another worktree's, one that is in
    the archive counted)."""
    own, folders, others = set(), [], set()
    # That of a worktree is in its .dev/ still when dev was stopped as it restored that.
    noted = [(read_notes(one), same(folder, path)) for file, folder in all_notes(main)
             for one in (file, Path(folder) / ".dev/sessions" / FILE)]
    noted += [(read_notes(file), False) for file in (ARCHIVE / repo(main)).glob(f"*/*/sessions/{FILE}")]
    for notes, ours in noted:
        (own if ours else others).update(notes.get("conversations", []))
        folders += notes.get("folders", []) if ours else []
    return own, folders, others - own


def at_work(file, path):
    """Fail while git is in the middle of something in the worktree at path, whose notes are in file."""
    if busy := next((what for name, what in UNDER_WAY.items() if (file.parent / name).exists()), None):
        raise Fail(f"a git {busy} is under way in {path}; finish or abort it first")
