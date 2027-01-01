"""Branches: where a new one starts, making its worktree, deleting a merged one, dev repo init and dev repo base."""

import re
import subprocess
import sys
from pathlib import Path

from common.repositories import label, main_checkout, repo_lock, require_repo, worktrees
from common.runtime import LOCK, Fail, git, patience, run, say

def known(main, name):
    """A local branch, tag or remote-tracking branch of exactly this name exists."""
    refs = git(main, "for-each-ref", "--format=%(refname)").stdout.split()
    return any(ref in (f"refs/heads/{name}", f"refs/tags/{name}")
               or re.fullmatch(rf"refs/remotes/[^/]+/{re.escape(name)}", ref) for ref in refs)


def fetch_name(main, name):
    """Fetch name from each remote that has it as a branch or tag, and nothing else.

    ls-remote with the refs named asks the server for just those, so on a
    repository with many branches this costs a round trip per remote rather
    than a fetch of everything. A remote that cannot be reached is reported
    and skipped.
    """
    for remote in git(main, "remote").stdout.split():
        wanted = (f"refs/heads/{name}", f"refs/tags/{name}")
        answer = git(main, "ls-remote", remote, *wanted, check=False)
        if answer.returncode:
            print(f"dev: cannot reach {remote}; going by what is known locally", file=sys.stderr)
            continue
        for ref in {line.split("\t")[-1] for line in answer.stdout.splitlines()} & set(wanted):
            into = f"refs/remotes/{remote}/{name}" if ref.startswith("refs/heads/") else ref
            git(main, "fetch", "--quiet", "--no-tags", remote, f"+{ref}:{into}", check=False)


def fetch_default(main):
    """Bring origin's default branch up to date, the base of a new branch, and nothing else.

    origin/HEAD, which git clone sets, is missing after a fetch into a remote
    added or renamed since, a clone of an empty or single branch, and names a
    branch gone when origin's default is renamed and pruned. A branch it names
    that origin still has is fetched again; otherwise origin is asked for its
    default branch, which is fetched and set as origin/HEAD, as git remote
    set-head origin -a does. ("origin/HEAD", None), or (None, why) when there
    is no origin, or origin's HEAD names none of its branches, as when origin is
    empty at the start of a repository; fails when origin cannot be reached or
    fetched, unless origin/HEAD names a commit still, which is taken as it is.
    """
    head = git(main, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).stdout.strip()
    known = False  # origin/HEAD names a branch known locally, which a failed fetch falls back to.
    if head.startswith("refs/remotes/origin/"):
        branch = head.removeprefix("refs/remotes/origin/")
        if not git(main, "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{branch}:{head}",
                   check=False).returncode:
            return "origin/HEAD", None
        # Origin cannot be reached, or no longer has the branch, as when its default is renamed and
        # the old one deleted: which of the two, ls-remote below tells.
        known = born(main, head)
    if "origin" not in git(main, "remote").stdout.split():
        if known:
            print(f"dev: cannot fetch origin's {branch}; starting from the one known locally", file=sys.stderr)
            return "origin/HEAD", None
        return None, "there is no remote named origin"
    answer = git(main, "ls-remote", "--symref", "origin", "HEAD", check=False)
    found = re.match(r"ref: refs/heads/(\S+)\tHEAD$", answer.stdout.partition("\n")[0])
    if not answer.returncode and found:
        branch = found[1]
        head = f"refs/remotes/origin/{branch}"
        if not git(main, "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{branch}:{head}",
                   check=False).returncode:
            git(main, "symbolic-ref", "refs/remotes/origin/HEAD", head)
            print(f"dev: set origin/HEAD to origin/{branch}, origin's default branch", file=sys.stderr)
            return "origin/HEAD", None
    if known:
        print(f"dev: cannot fetch origin's {branch}; starting from the one known locally", file=sys.stderr)
        return "origin/HEAD", None
    if not answer.returncode and not found:
        # Nothing at all for an empty origin; a commit alone for a detached HEAD; nothing either for
        # a HEAD naming a branch origin does not have, as a bare repository made by hand can.
        if answer.stdout.strip() or git(main, "ls-remote", "--heads", "origin", check=False).stdout.strip():
            return None, ("origin's HEAD names none of its branches, which git remote set-head origin "
                          "<branch>, once fetched, sets")
        return None, "origin has no branches yet"
    if born(main, "refs/remotes/origin/HEAD"):
        # A plain ref, not a name for a branch, which a fetch cannot bring up to date.
        print("dev: cannot reach origin; starting from origin/HEAD as known locally", file=sys.stderr)
        return "origin/HEAD", None
    why = "origin cannot be reached" if answer.returncode else f"origin's {found[1]} cannot be fetched"
    raise Fail(f"no origin/HEAD to start a new branch from, and {why}; pass --from <ref>, "
               "or run git remote set-head origin <branch> once origin/<branch> is fetched")


def born(main, ref):
    """ref names a commit; a branch made with git init or --orphan names none until its first."""
    return not git(main, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).returncode


def local_default(main):
    """refs/heads/<branch> of the main checkout's branch when it has commits, the base a repository
    without origin's has; in full, as a tag may have the same name."""
    branch = worktrees(main)[0].get("branch")
    return branch if branch and born(main, branch) else None


def configured_base(main):
    """git config dev.base, the default base dev repo init and dev repo base record; empty when unset."""
    return git(main, "config", "--local", "--get", "dev.base", check=False).stdout.strip()


def default_ref(main):
    """What a branch without a base of its own is measured against: dev.base, else origin/HEAD, else
    the main checkout's branch; None for none of those with a commit."""
    for ref in (configured_base(main), "refs/remotes/origin/HEAD"):
        if ref and born(main, ref):
            return ref
    return local_default(main)


def base_of(main, branch):
    """The base branch started from, git config branch.<branch>.devBase, else default_ref."""
    own = git(main, "config", "--local", "--get", f"branch.{branch}.devBase", check=False).stdout.strip()
    # Never the branch itself, which everything on it is merged into.
    if own and own != f"refs/heads/{branch}" and born(main, own):
        return own
    fallback = default_ref(main)
    return None if fallback == f"refs/heads/{branch}" else fallback


def remote_branch(main, ref):
    """(remote, branch) when ref is a remote's branch, as origin/main or refs/remotes/origin/main,
    with <remote>/HEAD read as the branch it names; else None."""
    full = ref if ref.startswith("refs/remotes/") else f"refs/remotes/{ref}"
    # origin/main~1 or origin/main^{tree} name no branch to fetch.
    if git(main, "check-ref-format", full, check=False).returncode:
        return None
    target = git(main, "symbolic-ref", "--quiet", full, check=False).stdout.strip()
    full = target or full
    for remote in git(main, "remote").stdout.split():
        if full.startswith(f"refs/remotes/{remote}/"):
            return remote, full.removeprefix(f"refs/remotes/{remote}/")
    return None


def fetch_base(main, ref):
    """Bring ref up to date when it is a remote's branch, fetching that branch alone; a remote that
    cannot be reached leaves the one known locally."""
    found = remote_branch(main, ref)
    if not found:
        return
    remote, branch = found
    if git(main, "fetch", "--quiet", "--no-tags", remote, f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}",
           check=False).returncode:
        print(f"dev: cannot fetch {remote}'s {branch}; starting from the one known locally", file=sys.stderr)


def display(ref):
    """A ref as you would type it: main, origin/main, v1.0, or a commit's first 9 digits."""
    for prefix in ("refs/heads/", "refs/remotes/", "refs/tags/"):
        if ref.startswith(prefix):
            return ref.removeprefix(prefix)
    return ref[:9] if re.fullmatch(r"[0-9a-f]{40}", ref) else ref


def default_start(main, branch):
    """Where a new branch starts by default, as (ref, note): ref None for no commits at all, and
    note, when not None, says why the start is what it is."""
    configured = configured_base(main)
    if configured:
        fetch_base(main, configured)
        if born(main, configured):
            return configured, None
        if configured == worktrees(main)[0].get("branch"):
            return None, f"{branch} starts with no commits, as {display(configured)}, dev.base, has none yet"
        raise Fail(f"dev.base is {configured}, which names no commit; dev repo base <ref> sets another")
    start, why = fetch_default(main)
    if start:
        # In full: a local branch named origin/main would take the short name.
        return git(main, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).stdout.strip() \
            or start, None
    first = worktrees(main)[0]
    local = local_default(main)
    if local:
        return local, f"{why}; {branch} starts from {display(local)}, the main checkout's branch"
    if "branch" not in first:
        return first["HEAD"], f"{why}; {branch} starts from {first['HEAD'][:9]}, the main checkout's commit"
    return None, f"{why}; {branch} starts with no commits, as {label(first)} has none yet"


def suggestions(main, default):
    """The bases worth offering, as (ref, what it is): default first, then each remote's default
    branch, then the main checkout's branch unless it only tracks one of those; each once."""
    offered = [(default, "the default")]
    for remote in git(main, "remote").stdout.split():
        target = git(main, "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD", check=False).stdout.strip()
        if target:
            offered.append((target, f"{remote}'s default branch"))
    local = local_default(main)
    if local:
        # @{upstream} takes a branch's short name, which it reads as a branch whatever tags there are.
        tracked = git(main, "rev-parse", "--symbolic-full-name", f"{display(local)}@{{upstream}}",
                      check=False).stdout.strip()
        if tracked not in {full(main, ref) for ref, _ in offered}:
            offered.append((local, "the main checkout's branch"))
    seen, unique = set(), []
    for ref, what in offered:
        if full(main, ref) not in seen:
            seen.add(full(main, ref))
            unique.append((ref, what))
    return unique


def full(main, ref):
    """ref's full name, refs/remotes/origin/main for origin/main, through <remote>/HEAD to its branch;
    for anything else that names a commit, as HEAD, main~1 or a short id, that commit's full id, so
    it does not move; ref itself when it names nothing."""
    name = git(main, "rev-parse", "--symbolic-full-name", ref, check=False).stdout.strip()
    if name.startswith("refs/"):
        return name
    commit = git(main, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).stdout.strip()
    return commit or ref


def pick_base(main, branch, offered):
    """Ask, with fzf, where branch starts: the bases offered first, the default on top, then every
    branch and tag, searched as you type; what is typed and matches none is taken as a ref itself."""
    lines, picked, listed = [], {}, set()
    facts = {}
    for line in git(main, "for-each-ref", "--format=%(refname)%09%(objectname:short=8)%09%(committerdate:relative)",
                    "refs/heads/", "refs/remotes/", "refs/tags/").stdout.splitlines():
        ref, sha, when = line.split("\t")
        facts[ref] = f"{sha}  {when}"
    # Two refs of the same short name, as a branch origin/main beside origin's main, or a tag and a
    # branch, are each shown as git tells them apart: heads/origin/main, remotes/origin/main.
    names = [display(name) for name in facts if not name.endswith("/HEAD")]
    shared = {name for name in names if names.count(name) > 1}

    def shown(name):
        return name.removeprefix("refs/") if display(name) in shared else display(name)

    for ref, what in offered:
        name = full(main, ref)
        lines.append(f"{shown(name)}\t{what}\t{facts.get(name, '')}")
        picked[shown(name)], listed = ref, listed | {name}
    for name, fact in facts.items():
        if name not in listed and not name.endswith("/HEAD"):
            lines.append(f"{shown(name)}\t\t{fact}")
            picked[shown(name)] = name
    try:
        # --nth 1: search the names only, so a commit id typed is not matched in another line's id.
        result = subprocess.run(["fzf", "--delimiter", "\t", "--nth", "1", "--tiebreak", "index", "--print-query",
                                 "--header", f"start {branch} from: Enter takes the first; type to search"],
                                input="\n".join(lines) + "\n", stdout=subprocess.PIPE, text=True)
    except FileNotFoundError:
        raise Fail("fzf is not installed; pass --from <ref>")
    if result.returncode == 130:
        raise Fail(f"no base picked, so {branch} was not made")
    if result.returncode not in (0, 1):
        raise Fail(f"fzf exited {result.returncode}")
    query, _, chosen = result.stdout.partition("\n")
    chosen = chosen.strip("\n").split("\t")[0]
    if chosen:
        return picked.get(chosen, chosen)
    if query.strip():
        return query.strip()
    raise Fail(f"no base picked, so {branch} was not made")


def add(main, branch, path, base):
    add = ["worktree", "add", "--lock", "--reason", LOCK]
    if not base:
        # Looked up even when a remote's branch of the name is known, which may be behind what was
        # pushed from another machine since; a local branch or tag stays as it is.
        if not born(main, f"refs/heads/{branch}") and not born(main, f"refs/tags/{branch}"):
            fetch_name(main, branch)
        if known(main, branch):
            local = born(main, f"refs/heads/{branch}")
            with repo_lock(main), patience(f"making {path}"):
                # With the branch on several remotes, git refuses to guess; take origin's.
                git(main, "-c", "checkout.defaultRemote=origin", *add, str(path), branch)
                tracked = git(main, "config", "--local", "--get", f"branch.{branch}.remote",
                              check=False).stdout.strip()
                if not local and tracked not in ("", "origin") and "origin" in git(main, "remote").stdout.split():
                    # A fork's: it tracks upstream's, but git push goes to origin, never upstream.
                    git(main, "config", "--local", f"branch.{branch}.pushRemote", "origin")
                    say(f"{branch} tracks {tracked}/{branch}; git push sends it to origin")
            return
        start, note = default_start(main, branch)
        offered = suggestions(main, start) if start else []
        # Without a terminal, as for an agent or a script, fzf would wait where nobody sees it.
        if len(offered) > 1 and sys.stdin.isatty():
            base = pick_base(main, branch, offered)
        elif not start:
            say(note)
            with repo_lock(main):
                return git(main, *add, "--orphan", "-b", branch, str(path))
        else:
            base = start
    else:
        start = note = None
    if base != start:
        fetch_base(main, base)
    if not born(main, base):
        raise Fail(f"{base} names no commit to start {branch} from")
    # Resolved now: once the branch exists, a base such as a short commit id of the same name as the
    # branch would name the branch itself.
    recorded = full(main, base)
    # Always a new branch, so an existing one fails here instead of --from being ignored. --no-track:
    # from a remote-tracking ref, git would make it the upstream, where git push would then go.
    with repo_lock(main), patience(f"making {path}"):
        git(main, *add, "-b", branch, "--no-track", str(path), base)
        # In full, so a tag or a branch made later with the same short name cannot change what it means.
        git(main, "config", "--local", f"branch.{branch}.devBase", recorded)
    say(note if note and base == start else f"{branch} starts from {display(base)}")


def remove_branch(main, branch, force):
    if not born(main, f"refs/heads/{branch}"):
        return f"no branch {branch} to delete, as it had no commits"
    if not force:
        into = base_of(main, branch)
        # So a pull request merged on the forge counts; offline is not an error.
        if into and remote_branch(main, into):
            remote, name = remote_branch(main, into)
            git(main, "fetch", "--quiet", "--no-tags", remote, f"+refs/heads/{name}:refs/remotes/{remote}/{name}",
                check=False)
        code = git(main, "merge-base", "--is-ancestor", f"refs/heads/{branch}", into,
                   check=False).returncode if into else 128
        if not code and not into.startswith("refs/"):
            # A commit, not a ref: only another branch, tag or remote branch keeps the commits.
            # --exclude takes the name as --branches lists it, without refs/heads/.
            if git(main, "rev-list", "-1", f"refs/heads/{branch}", "--not", f"--exclude={branch}",
                   "--branches", "--tags", "--remotes").stdout.strip():
                return (f"kept branch {branch}, the only branch or tag with its commits, which started from "
                        f"the commit {display(into)}; to delete it: git branch -D {branch}")
        if code:
            first = worktrees(main)[0]
            why = (f"is not merged into {display(into)}" if code == 1 and into
                   else f"could not be checked against {display(into)}" if into
                   else "has nothing to be merged into: no origin/HEAD, and the main checkout is "
                   + ("on no branch" if "branch" not in first else f"on {label(first)}, which has no commits"))
            return f"kept branch {branch}, which {why}; to delete it: git branch -D {branch}"
    with repo_lock(main):
        git(main, "branch", "-D", branch)
    return f"deleted branch {branch}"


def cmd_init(ref):
    """Record where new branches start by default, git config dev.base; in a folder that is not a
    repository yet, make one first, on main."""
    main = main_checkout()
    if not main:
        if not run("git", "rev-parse", "--git-dir", check=False).returncode:
            raise Fail("this is a bare repository, or inside a repository's .git, which has no main checkout")
        if ref:
            raise Fail("not in a git repository; dev repo init without a ref makes one here")
        git(Path.cwd(), "init", "--quiet", "-b", "main")
        print(f"dev: made a git repository in {Path.cwd()}, on main", file=sys.stderr)
        main = main_checkout()
    if ref is None:
        current = configured_base(main)
        if current:
            print(f"dev: new branches start from {display(current)}, git config dev.base; dev repo base <ref> sets another")
            return
        # An origin that cannot be reached fails here, rather than the local branch being recorded.
        start, _ = fetch_default(main)
        first = worktrees(main)[0]
        ref = full(main, start) if start else first.get("branch")
        if not ref:
            raise Fail("the main checkout is on no branch and there is no origin/HEAD; dev repo base <ref> names the base")
    else:
        ref = given_base(main, ref)
    record_base(main, ref)


def cmd_base(ref):
    """Record ref as what new branches start from by default; without one print that, and write and fetch nothing."""
    main = require_repo("dev repo base", repair=ref is not None)
    if ref is not None:
        return record_base(main, given_base(main, ref))
    if current := configured_base(main):
        return print(display(current))
    origin = "origin" in git(main, "remote").stdout.split()
    head = git(main, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).stdout.strip()
    first = worktrees(main)[0]
    own, what = (first["branch"], "the main checkout's branch") if "branch" in first else (first["HEAD"], "the main checkout's commit")
    base = head or ("" if origin else own)
    if head:
        what = "origin's default branch"
    elif origin:
        what = f"the default branch of origin, which is asked for it then, or, while origin has no branches, from {display(own)}, {what}"
    print(f"dev: no base is recorded; new branches start from {what}. "
          "dev repo base <ref> records one", file=sys.stderr)
    if base:
        print(display(base))


def given_base(main, ref):
    """The full name of ref, fetched when it is a remote's branch; Fail for one that names no commit."""
    # As git would read it here: HEAD in a worktree is that worktree's.
    ref = full(Path(run("git", "rev-parse", "--show-toplevel").stdout.strip()), ref)
    fetch_base(main, ref)
    if not born(main, ref):
        raise Fail(f"{ref} names no commit; the base is a branch, a remote's branch, a tag or a commit")
    return full(main, ref)


def record_base(main, ref):
    git(main, "config", "--local", "dev.base", ref)
    print(f"dev: new branches start from {display(ref)}, git config dev.base; on a terminal, "
          "dev wt open <branch> offers the others too")
