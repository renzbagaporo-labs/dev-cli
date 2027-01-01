"""dev wt ls and dev agent ls: the worktrees and sessions, and the agents, as tables."""

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cli.branches import base_of, born, default_ref
from cli.restore import described, size, when
from common.caller import agents as running_agents
from common.conversations import jobs_in, uncovered
from common.layouts import pending
from common.login import CLOSED, closed
from common.names import Titles, clean, live_agents, shown_by, what_runs
from common.repositories import dev_worktrees, label, main_checkout, registered_mains, repo, worktrees
from common.runtime import Fail, git, patience, same, slug
from common.sessions import busy, dev_sessions, keyed, session
from common.sharing import page_url

def ahead_behind(main, entry):
    """+<ahead> -<behind> against the branch's upstream, else origin/HEAD, else the main checkout's
    branch; empty when level or the branch has no commits yet."""
    if not born(main, entry["HEAD"]):
        return ""
    upstream = None
    if "branch" in entry:
        result = git(main, "rev-parse", "--abbrev-ref", label(entry) + "@{upstream}", check=False)
        upstream = result.stdout.strip() if result.returncode == 0 else None
    upstream = upstream or (base_of(main, label(entry)) if "branch" in entry else default_ref(main))
    if not upstream:
        return ""
    behind, ahead = git(main, "rev-list", "--left-right", "--count", f"{upstream}...{entry['HEAD']}").stdout.split()
    return "" if ahead == behind == "0" else f"+{ahead} -{behind}"


def merged(main, entry):
    """origin/HEAD, else the main checkout's branch, has everything on the branch and has moved past
    it, as after a merge.

    A branch still at origin/HEAD, as a new one is, is not merged: it has
    nothing of its own yet.
    """
    into = "branch" in entry and base_of(main, label(entry))
    # ^{commit}: an annotated tag names a tag object, never the commit checked out.
    head = into and git(main, "rev-parse", "--verify", "--quiet", f"{into}^{{commit}}", check=False).stdout.strip()
    return ("branch" in entry and head and head != entry["HEAD"]
            and git(main, "merge-base", "--is-ancestor", entry["HEAD"], head, check=False).returncode == 0)


def age(main, entry):
    """How long ago the checked-out commit was made: 5m, 3h, 2d, 6w, 4mo, 1y."""
    stamp = git(main, "show", "-s", "--format=%ct", entry["HEAD"], check=False).stdout.strip()
    if not stamp.isdigit():
        return ""
    seconds = max(0, time.time() - int(stamp))
    for unit, size in (("y", 365 * 86400), ("mo", 30 * 86400), ("w", 7 * 86400), ("d", 86400), ("h", 3600)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return f"{int(seconds // 60)}m"


def human(kib):
    """A size in KiB as du -h writes it: 512K, 3.4M, 12G."""
    size, unit = float(kib), "K"
    for bigger in "MGT":
        if size < 1024:
            break
        size, unit = size / 1024, bigger
    return f"{size:.1f}{unit}" if size < 10 and unit != "K" else f"{size:.0f}{unit}"


def disk_usage(path):
    """(size, size of .dev/) of the worktree at path as du -h writes them, leaving out
    .git: the main checkout's holds the objects every worktree shares."""
    out = subprocess.run(["du", "-k", "-d", "1", path], capture_output=True, text=True).stdout
    sizes = {}
    for line in out.splitlines():
        kib, _, where = line.partition("\t")
        sizes[where[len(path):].lstrip("/")] = int(kib)
    if "" not in sizes:
        return "", ""
    return human(sizes[""] - sizes.get(".git", 0)), human(sizes.get(".dev", 0))


def unfetched_submodules(path):
    """The worktree has submodules not fetched, top level only, so a big repository stays quick."""
    return (Path(path) / ".gitmodules").exists() and any(
        line.startswith("-") for line in git(path, "submodule", "status", check=False).stdout.splitlines())


# Colour only for a terminal that wants it: https://no-color.org
COLOUR = sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
STYLES = {"dim": "2", "bold": "1", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}


def paint(text, style):
    return f"\033[{STYLES[style]}m{text}\033[0m" if COLOUR and style and text else text


def table(header, rows, details):
    columns = len(header) - 1
    widths = [max(len(header[i]), *(len(row[i][0]) for row in rows)) for i in range(columns)] if rows else \
        [len(title) for title in header[:-1]]
    print("  ".join(paint(title.ljust(width), "dim") for title, width in zip(header, widths + [0])).rstrip())
    for row in rows:
        cells = [paint(text.ljust(width), style if text else None) for (text, style), width in zip(row, widths)]
        print("  ".join(cells + [" ".join(paint(word, style) for word, style in row[columns])]).rstrip())
    for full, lines in details:
        print(f"\n{paint(full, 'bold')}")
        for line in lines:
            print(f"  {line}")
    if details and closed():
        print(f"\ndev: {CLOSED}")


def busy_state(full, agents, long, details):
    """The busy word and those of agents, its own, for the state column, and with long the detail lines, of the open session
    full, or None: then what runs on without it."""
    names = list(dict.fromkeys(busy(full, besides=shown_by(agents)))) if full else []
    if long and full:
        # The share link on a line of its own, as a long one wraps badly in a column.
        details.append((full, [page_url(full[3:]), *what_runs(full, agents, uncovered)]))
    elif long and agents:
        details.append((f"{agents[0]['worktree']}, closed", what_runs(None, agents, uncovered)))
    words = [(f"{a['kind']}: {a['state']}", "yellow" if a["state"] in ("blocked", "not begun") else "cyan") for a in agents]
    if agents and not full:
        words.insert(0, ("no session", "red"))
    if not names:
        return words
    more = f" +{len(names) - 2}" if len(names) > 2 else ""
    return [(f"busy: {', '.join(names[:2])}{more}", "cyan")] + words


def facts(main, path, entry, long):
    """What git and the disk say of the worktree: (its state as [(word, style)], its age, its sizes)."""
    state = []
    status = os.path.isdir(path) and git(path, "status", "--porcelain", "--untracked-files=normal",
                                                  "--ignore-submodules=dirty", check=False)
    if not status:
        state.append(("missing", "red"))
    elif status.returncode:
        state.append(("broken", "red"))
    else:
        if status.stdout.strip():
            state.append(("changed", "yellow"))
        state.append((ahead_behind(main, entry), None))
        if not same(path, main):
            if merged(main, entry):
                state.append(("merged", "green"))
            if unfetched_submodules(path):
                state.append(("no submodules", "dim"))
    return state, age(main, entry), disk_usage(path) if long and status else ("", "") if long else ()


def ls_rows(main, opened, agents, long, details):
    """A row per worktree of main, then a row per open session, of opened, of the repo left without one."""
    rows, listed, probed = [], set(), {}
    ours, live = [e["worktree"] for e in dev_worktrees(main)], {name: full for full, name, _ in opened}
    entries = worktrees(main)
    with ThreadPoolExecutor(8) as pool:  # git takes a while for each of a big repository's.
        known = dict(zip([entry["worktree"] for entry in entries], pool.map(lambda entry: facts(main, entry["worktree"], entry, long), entries)))
    for entry in entries:
        path = entry["worktree"]
        name = session(main, path)
        listed.add(name)
        full = keyed(name, main, opened)
        state, old, sizes = known[path]
        if path in ours and (waits := pending(path, bool(full), probed)):
            state.append((f"to restore: {size(waits['windows'])}, {when(waits)}" if long else
                          f"to restore, {'closed by you' if waits.get('closed') else 'cut off'}", "cyan" if waits.get("closed") else "yellow"))
            if long:
                details.append((f"{name}, to restore", described(waits, path)))
        if jobs := jobs_in(path):
            state.append((f"in the background: {len(jobs)} claude", "cyan"))
            if long:
                details.append((f"{name}, in Claude Code's background", [f"claude attach {job}  {called}" for job, called in jobs]))
        # Those of an open session of this name in another repository are not this one's.
        state += busy_state(full, agents.get(name, []) if full or name not in live else [], long, details)
        if path not in ours:
            state.append(("not managed by dev", "dim"))
        rows.append([(full[:2] if full else "", "bold"), (name, None), (label(entry), None),
                     (old, "dim"), *((size, None) for size in sizes), [(word, style) for word, style in state if word]])
    # Sessions and agents of this repo left without a worktree, which went outside dev.
    for name in sorted({*live, *agents}):
        if name.startswith(f"{slug(repo(main))}/") and name not in listed and (name not in live or keyed(name, main, opened)):
            listed.add(name)
            rows.append([((live.get(name) or "")[:2], "bold"), (name, None), ("", None), ("", None), *[("", None)] * long * 2,
                         [("no worktree", "red"), *busy_state(live.get(name), agents.get(name, []), long, details)]])
    return rows, listed


def every_session(opened, agents):
    """[(full, name, folder)] by name of the open sessions and, full "", of those that agents run on without."""
    return sorted([*opened, *(("", name, own[0]["folder"]) for name, own in agents.items()
                              if name not in [one[1] for one in opened])], key=lambda one: one[1])


def session_rows(listed, opened, agents, long, details):
    """A row per session not listed yet, of a repository dev has not named."""
    rows = []
    for full, name, path in every_session(opened, agents):
        if name in listed:
            continue
        state = [("no worktree", "red")] if not os.path.isdir(path) else [("not registered", "dim")]
        rows.append([(full[:2], "bold"), (name, None), ("", None), ("", None), *[("", None)] * long * 2,
                     state + busy_state(full, agents.get(name, []), long, details)])
    return rows


def cmd_ls(long=False, everything=False):
    with patience("asking git about each worktree"):
        header, rows, details, main = listing(long, everything)
    table(header, rows, details)


def cmd_agents():
    """Print the agents dev started in herdr-core, by which dev agent tell and the tools of dev agent mcp go; it writes nothing."""
    found = running_agents(looks=True)
    if not found:
        return print("dev: no agent runs that dev started in herdr-core; dev wt ls shows any others")
    header = ["WORKTREE", "NAME", "ID", "STATE", "TITLE"]
    table(header, [[(agent["worktree"], None), (agent["name"], "bold"), (agent["ref"], "dim"),
                    (agent["state"], "yellow" if agent["state"] in ("blocked", "not begun") else "cyan"), [(clean(agent["title"]), None)]]
                   for agent in found], [])


def listing(long, everything):
    """(the header, the rows, the details, the main checkout) of the table."""
    details = []  # (session, [share link, "window.pane  command line"...]) of the open ones, for -l
    opened = dev_sessions()
    main = main_checkout()
    try:
        agents = live_agents(Titles())
    except Fail as error:
        print(f"dev: agents are not listed: {error}", file=sys.stderr)
        agents = {}
    rows, listed = [], set()
    if everything:
        for repo_main in registered_mains(main):
            more, names = ls_rows(repo_main, opened, agents, long, details)
            rows += more
            listed |= names
        rows += session_rows(listed, opened, agents, long, details)
    elif main:
        rows, _ = ls_rows(main, opened, agents, long, details)
    else:
        # Sessions only, with the folder each started in.
        for full, name, path in every_session(opened, agents):
            state = [("missing", "red")] if not os.path.isdir(path) else []
            rows.append([(full[:2], "bold"), (name, None), (path, "dim"), state + busy_state(full, agents.get(name, []), long, details)])
        return ["KEY", "SESSION", "PATH", "STATE"], rows, details, None
    rows.sort(key=lambda row: not any(word.startswith("to restore") and word.endswith("cut off") for word, _ in row[-1]))
    return ["KEY", "WORKTREE", "BRANCH", "AGE"] + ["SIZE", ".DEV"] * long + ["STATE"], rows, details, main
