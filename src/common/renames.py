"""What dev rename notes of a worktree, in git's own folder for it, .git/worktrees/<id>, which keeps its name and goes with the
worktree. JSON, each key only when there is something:

  conversations  the ids of those the worktree had by the time it was renamed. They are its own whatever folder they name, and
                 no other worktree's, also not one that has the old name since.
  folders        those the worktree had.
  agents         {the id of an agent dev rename ended: its conversation, "" for none yet}, until its pane has started it again.
  doing          {from, to: the branch, old, new: the folder} from before the folder moves until all has the new name."""

import contextlib
import json
import os
import shlex
from pathlib import Path

from common.repositories import common_dir, repo
from common.runtime import ARCHIVE, Fail, ident, same

FILE = "dev-rename"


def notes_of(path):
    """The file for the worktree at path, there or not; None for a main checkout and where there is no worktree."""
    dotgit = Path(path or "/nowhere") / ".git"
    with contextlib.suppress(OSError):
        if dotgit.is_file():
            return dotgit.parent / dotgit.read_text().removeprefix("gitdir:").strip() / FILE
    return None


def all_notes(main):
    """[(the file for a worktree of the repository, there or not, the folder git has for it)]."""
    found = []
    for gitdir in sorted(Path(common_dir(main)).glob("worktrees/*/gitdir")):
        with contextlib.suppress(OSError):
            found.append((gitdir.with_name(FILE), str((gitdir.parent / gitdir.read_text().strip()).parent)))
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


def unfinished(main):
    """[(the file, its doing)] of each dev rename in the repository that was stopped on the way."""
    return [(file, doing) for file, _ in all_notes(main) if (doing := read_notes(file).get("doing"))]


def to_finish(doing):
    return f"dev rename {shlex.quote(doing['from'])} {shlex.quote(doing['to'])}"


def refuse_unfinished(main, name):
    """Fail while a dev rename from or to name, a branch or a worktree's folder, was stopped on the way."""
    for _, doing in unfinished(main):
        if name in (doing["from"], doing["to"]) or ident(name) in (Path(doing["old"]).name, Path(doing["new"]).name):
            raise Fail(f"dev rename was stopped on the way; this finishes it:\n\n  {to_finish(doing)}\n")


def conversations(main, path):
    """(the ids noted as those of the worktree at path, the folders it had, the ids that are another worktree's, one that is in
    the archive counted)."""
    own, folders, others = set(), [], set()
    noted = [(read_notes(file), same(folder, path)) for file, folder in all_notes(main)]
    noted += [(read_notes(file), False) for file in (ARCHIVE / repo(main)).glob(f"*/*/sessions/{FILE}")]
    for notes, ours in noted:
        (own if ours else others).update(notes.get("conversations", []))
        folders += notes.get("folders", []) if ours else []
    return own, folders, others - own
