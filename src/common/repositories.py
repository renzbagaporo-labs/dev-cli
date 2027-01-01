"""Repositories and their worktrees: which one dev works on, and the names it knows them by."""

import functools
import hashlib
import os
import re
import shlex
import sys
import time
from pathlib import Path

from common.runtime import LOCK, NAMES, Fail, git, held, ident, lock_file, run, same, slug

def worktrees(where, timeout=None):
    """git worktree list --porcelain as dicts, the main checkout first.

    git fails on a worktree another git is just adding, whose files are not all written: then it is asked again, for a
    second at most, as an agent's git waits for no lock of dev's."""
    for left in range(20, -1, -1):
        said = git(where, "worktree", "list", "--porcelain", check=False, timeout=timeout)
        if not (said.returncode and left and re.search(r"worktrees/[^/]+/(commondir|gitdir|HEAD)\b", said.stderr)):
            break
        time.sleep(0.05)
    if said.returncode:
        raise Fail(said.stderr.strip() or f"git worktree list exited {said.returncode}")
    blocks = said.stdout.strip().split("\n\n")
    return [dict(line.partition(" ")[::2] for line in block.splitlines()) for block in blocks]


def dev_worktrees(main, timeout=None):
    """The entries of the main checkout and of the worktrees dev made of its repository: those dev opens, closes and
    removes. In a copy of a main checkout the original's, which git lists too, are none."""
    first, *others = worktrees(main, timeout)
    others = [entry for entry in others if entry.get("locked") == LOCK]
    common = common_dir(main, timeout) if others else ""
    if others and not common:
        raise Fail(f"{main} does not say where its repository is")
    return [first, *(entry for entry in others if not foreign(main, entry["worktree"], common))]


def find(entries, path):
    return next((entry for entry in entries if same(entry["worktree"], path)), None)


def reachable(main, path):
    """Fail when the folder of a worktree of main, which is not there, cannot be told from one on a disk that is not mounted:
    you delete the one, and not the folder that has it too."""
    if not os.path.isdir(Path(path).parent):
        raise Fail(f"{path} is not there, and neither is the folder it was in, as on a disk that is not mounted; nothing is changed. "
                   f"When it is gone for good, this has git forget it:\n\n  git -C {shlex.quote(str(main))} worktree remove -f -f "
                   f"{shlex.quote(str(path))}\n")


def within(path):
    """The folders of the worktrees that lie in the one at path; by path component, never itself, and only those there."""
    here = Path(os.path.realpath(path))
    return [entry["worktree"] for entry in worktrees(path) if os.path.isdir(entry["worktree"])
            and here in Path(os.path.realpath(entry["worktree"])).parents]


def named(entries, name):
    """The repo's worktree for name, found among those git lists, wherever it is: the one with the
    branch name checked out, as after git branch -m in it, else the one in the folder named for it."""
    return (next((entry for entry in entries[1:] if entry.get("branch") == f"refs/heads/{name}"), None)
            or next((entry for entry in entries[1:] if Path(entry["worktree"]).name == ident(name)), None))


def called(main, entries, name, command, more=""):
    """named, for dev wt close, dev wt rm and dev wt rename, the command, with more after the name, which go by what you see: the branch,
    or the folder's name. None without one; Fail for one that has another branch checked out than name says."""
    entry = named(entries, name)
    if not entry or "branch" not in entry or entry["branch"] == f"refs/heads/{name}":
        return entry
    # Several names share one C identifier; as for dev wt open <branch>, the worktree found by folder must have this branch
    # checked out, unless the name is the folder itself and no branch of its own, which is how a worktree with another
    # branch checked out since is addressed.
    folder = Path(entry["worktree"]).name
    if name == folder and not git(main, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False).stdout.strip():
        return entry
    other = label(entry) if ident(label(entry)) == folder else folder
    # The folder's own name, a branch still, is what was typed: switching back is the way.
    hint = f"git -C {entry['worktree']} switch {name} first" if other == name else f"dev wt {command} {other}{more}"
    raise Fail(f"{entry['worktree']} has {label(entry)} checked out, not {name}; {hint}")


def valid_name(name, where):
    """A folder name of letters, digits, . _ -, or one @ a location of such names joined by +."""
    part = r"[A-Za-z0-9._-]+"
    if not re.fullmatch(rf"{part}(@{part}(\+{part})*)?", name) or {".", ".."} & set(re.split(r"[@+]", name)):
        raise Fail(f"{where} {name!r}; a name is letters, digits, . _ -, or <name>@<folder>+<folder>...")


def owner(name):
    """The main checkout recorded for name, or None when no checkout holds it."""
    try:
        return (NAMES / name).read_text().strip() or None
    except FileNotFoundError:
        return None


def repo_key(main):
    """The repository's own folder, hashed: a name for its locks that dev repo name does not change."""
    common = git(main, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    return hashlib.sha1(os.path.realpath(common).encode()).hexdigest()[:12]


def repo_lock(main):
    """Held for the short writes to the repository's worktrees and config, and for dev repo name."""
    return held(f"repo-{repo_key(main)}", f"another dev in {main}")


def worktree_lock(main, folder):
    """Held for all of a dev wt open <branch> or dev wt rm of the worktree whose folder is folder, hook, picker,
    fetches and archiving included; another dev of that worktree waits, others go on."""
    return held(f"worktree-{repo_key(main)}-{folder}", f"another dev of the worktree {folder}")


def worktree_locks(main, folders):
    """worktree_lock of each of folders, in the order every dev takes them in, and once for two names that are one file, as Old
    and old can be."""
    files = {lock_file(f"worktree-{repo_key(main)}-{folder}").stat().st_ino: folder for folder in folders}
    return [worktree_lock(main, folder) for _, folder in sorted(files.items())]


def record(main, name):
    NAMES.mkdir(parents=True, exist_ok=True)
    (NAMES / name).write_text(os.path.realpath(main) + "\n")


def names_of(main):
    """The names recorded for the checkout main: one, and those dev repo name has not moved everything from yet."""
    return [file.name for file in (sorted(NAMES.iterdir()) if NAMES.is_dir() else [])
            if (holder := owner(file.name)) and same(holder, main)]


def claimed(main, name, unless_gone=False):
    """The other main checkout that holds name, or one its sessions would share their names with, as those of my.app and
    my-app; "" without one. A holder whose folder is gone keeps the name, since it may have moved and not yet run dev;
    unless_gone lets dev repo name take it over."""
    for file in NAMES.iterdir() if NAMES.is_dir() else ():
        if slug(file.name) == slug(name) and (holder := owner(file.name)) and not same(holder, main) \
                and not (unless_gone and not os.path.isdir(holder)):
            return holder
    return ""


def free_name(main):
    """The main checkout's folder name, or that name @ as many of its parent folders, nearest first and
    joined by +, as tell it apart from the checkouts that hold the shorter names; @ a hash of the path
    when a folder on the way is no valid name."""
    parts = Path(os.path.realpath(main)).parts[1:]
    parents = list(reversed(parts[:-1]))
    for depth in range(len(parents) + 1):
        name = main.name if depth == 0 else f"{main.name}@{'+'.join(parents[:depth])}"
        try:
            valid_name(name, "")
        except Fail:
            break
        if not claimed(main, name):
            return name
    name = f"{main.name}@{hashlib.sha1(os.path.realpath(main).encode()).hexdigest()[:4]}"
    if claimed(main, name):
        raise Fail(f"every name from {main.name} up is another checkout's; run dev repo name <name> here")
    return name


@functools.cache
def repo(main):
    """dev's name for the repository: git config dev.name, the main checkout's folder name when first set.

    Kept in the repo's config, which its worktrees share, the name, and with
    it the worktree and archive folders and session names, survives moving or
    renaming the main checkout. Which checkout holds a name is recorded under
    names/, so a second main checkout with the same folder name gets that name
    @ as much of its path as tells the two apart, hello@work; dev repo name <name>
    picks another.
    """
    name = configured_name(main)
    if not name:
        # Checked before it is written, so a checkout whose folder name will not
        # do asks for a name rather than leaving one dev wrote to fix by hand.
        valid_name(main.name, "the main checkout's folder name is")
        name = free_name(main)
        if name != main.name:
            print(f"dev: {main.name} is the name of another checkout; this one is {name} (git config dev.name)",
                  file=sys.stderr)
        git(main, "config", "--local", "dev.name", name)
        record(main, name)
        return name
    valid_name(name, "git config dev.name is")
    holder = owner(name)
    if holder is not None and not same(holder, main) and os.path.isdir(holder):
        raise Fail(f"git config dev.name {name} is also the name of {holder}; run dev repo name <name> here")
    if owner(name) is None or not same(owner(name), main):
        record(main, name)  # First run after the name was set by hand, or after a move.
    return name


def configured_name(main, timeout=None):
    return git(main, "config", "--local", "--get", "dev.name", check=False, timeout=timeout).stdout.strip()


def common_dir(main, timeout=None):
    return git(main, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False,
               timeout=timeout).stdout.strip()


def label(entry):
    if "branch" in entry:
        return entry["branch"].removeprefix("refs/heads/")
    return f"detached {entry.get('HEAD', '')[:9]}"


def typed(entry):
    """What a command is to have for the worktree entry: its branch, or its folder's name where none is checked out."""
    return label(entry) if "branch" in entry else Path(entry["worktree"]).name


def foreign(main, path, common=None):
    """The folder of the repository the checkout at path is of, when that is another than main's, as for the original's
    worktrees when main is a copy of a main checkout; else None. common is main's common_dir, when known."""
    theirs, common = Path(path) / ".git", common or common_dir(main)
    try:
        if not theirs.is_dir():
            target = theirs.read_text(errors="replace").removeprefix("gitdir:").strip()
            if not target or not os.path.isdir(target := os.path.realpath(theirs.parent / target)):  # Can be relative to path.
                return None
            if common and Path(target).is_relative_to(os.path.realpath(common)):  # A worktree's, or a submodule's in modules/.
                return None
            theirs = Path(target).parent.parent
    except OSError:
        return None
    return str(theirs) if common and not same(theirs, common) else None


def main_checkout(repair=True):
    """The main checkout of the repo dev runs in, or None outside one.

    A worktree's .git names its repository by full path, so moving the main
    checkout disconnects every worktree; repair in the main checkout, cheap
    and silent when nothing is wrong, reconnects them.
    """
    top = run("git", "rev-parse", "--show-toplevel", check=False)
    if top.returncode:
        if lost_worktree():
            raise Fail("this worktree cannot find its repository, whose main checkout moved; "
                       "run dev once in the main checkout, which reconnects it")
        return None
    if run("git", "rev-parse", "--show-superproject-working-tree").stdout.strip():
        raise Fail("this is a submodule; run dev in the repository that contains it")
    if Path(top.stdout.strip()).name == ".dev" and not run(
            "git", "-C", str(Path(top.stdout.strip()).parent), "rev-parse", "--show-toplevel", check=False).returncode:
        raise Fail(".dev here is a git repository of its own, inside a worktree; run dev in the worktree, "
                   "one folder up")
    first = worktrees(top.stdout.strip())[0]
    if "bare" in first:
        raise Fail("a bare repository has no main checkout")
    main = Path(first["worktree"])
    # Repair points each worktree at this repository: in a copy of a main checkout that would take the
    # original's worktrees, whose .git names the original, so nothing is repaired while one does.
    if repair and same(top.stdout.strip(), main) \
            and not any(foreign(main, e["worktree"]) for e in worktrees(main)[1:]):
        repaired = git(main, "worktree", "repair", check=False)
        if not repaired.returncode and (repaired.stdout + repaired.stderr).strip():
            print("dev: git worktree repair reconnected worktrees of the moved main checkout", file=sys.stderr)
    return main


def lost_worktree():
    """In a worktree whose .git names a repository folder that is gone; git's own error says not which."""
    for folder in [Path.cwd(), *Path.cwd().parents]:
        dotgit = folder / ".git"
        if dotgit.is_file():
            target = dotgit.read_text(errors="replace").removeprefix("gitdir:").strip()
            return "/.git/worktrees/" in target and not (folder / target).is_dir()
        if dotgit.exists():
            return False
    return False


def require_repo(what="this", repair=True):
    main = main_checkout(repair)
    if not main:
        raise Fail(f"not in a git repository, which {what} needs")
    return main


def registered():
    """[(name, main)] for the checkouts names/ records that are still there; a line for each that is gone."""
    found = []
    for file in sorted(NAMES.iterdir()) if NAMES.is_dir() else []:
        holder = file.read_text().strip()
        if os.path.isdir(holder) and git(holder, "rev-parse", "--show-toplevel", check=False).returncode == 0:
            found.append((file.name, Path(holder)))
        else:
            print(f"dev: {file.name} is held by {holder}, which is gone; dev repo name <name> in a checkout takes it over",
                  file=sys.stderr)
    return found


def registered_mains(first=None):
    """The main checkout of every registered repository, each once, the repository first before the others."""
    mains = [] if first is None else [first]
    for _, main in registered():
        if not any(same(main, m) for m in mains):
            mains.append(main)
    return mains


def everywhere(first=None):
    """[(main, entry)] for dev_worktrees of every registered repository, the repository first before the others."""
    return [(main, entry) for main in registered_mains(first) for entry in dev_worktrees(main)]
