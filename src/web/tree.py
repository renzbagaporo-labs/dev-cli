"""What the page's sidebar shows: every named repository's worktrees, with their agents and files."""

import os
import threading
import time
from pathlib import Path

from common.agents import NAMED, named
from common.names import Titles, live_agents
from common.repositories import common_dir, configured_name, foreign, label, worktrees
from common.runtime import LOCK, NAMES, Fail, same, slug, version
from common.sessions import dev_sessions
from common.sharing import read_log, terminal_on


class Tree:
    """What the page's sidebar shows. However many pages are open, tmux and herdr-core are asked at most every LIVE
    seconds. git is asked for the worktrees by a thread of its own, every GIT seconds while a page asks or when a
    session opens that is not among them, so a slow one keeps no answer waiting: the last list stands meanwhile."""
    LIVE, GIT, PATIENCE = 1.5, 10, 10
    SHOWN = "kind", "title", "state", "session", "pane", "name", "ref", "id"  # What the page has of an agent.

    def __init__(self):
        self.lock = threading.Lock()
        self.repos = {}  # Each named repository to [(name, label, folder, is main)], replaced as a whole.
        self.listed = threading.Condition()
        self.listing, self.lists, self.last = False, 0, 0
        self.state, self.looked, self.live = None, 0, set()
        self.titles, self.agents = Titles(), {}
        self.logs = {}  # A log.jsonl to (its time and size, how many files).

    def refresh(self, older, wait=0):
        """List the worktrees again when the last list is more than older seconds old; wait at most wait seconds."""
        with self.listed:
            lists = self.lists
            if not self.listing:
                if time.monotonic() - self.last < older and lists:
                    return
                self.listing = True
                threading.Thread(target=self.list_worktrees, daemon=True).start()
            self.listed.wait_for(lambda: self.lists > lists, wait)

    def list_worktrees(self):
        repos = {}
        try:
            for file in sorted(NAMES.iterdir()) if NAMES.is_dir() else []:
                try:
                    repos[file.name] = self.rows_of(file.name, file.read_text().strip())
                except (Fail, OSError, UnicodeDecodeError):
                    repos[file.name] = self.repos.get(file.name, [])  # A git that fails or hangs: as it was.
        finally:
            with self.listed:
                self.repos, self.last, self.listing = repos, time.monotonic(), False
                self.lists += 1
                self.listed.notify_all()

    def rows_of(self, repo_name, main):
        """The main checkout and the worktrees dev made of the repository dev calls repo_name, none when the checkout
        is gone or has that name no more. Another worktree has no session, and may have the folder name of one of
        dev's."""
        if not os.path.isdir(main) or configured_name(main, self.PATIENCE) != repo_name:
            return []
        common, rows = common_dir(main, self.PATIENCE), []
        if not common:
            raise Fail(f"{main} does not say where its repository is")
        for entry in worktrees(main, self.PATIENCE):
            path = entry["worktree"]
            if same(path, main):
                rows.append((slug(repo_name), label(entry), path, True))
            elif entry.get("locked") == LOCK and not foreign(main, path, common):
                rows.append((f"{slug(repo_name)}/{slug(Path(path).name)}", label(entry), path, False))
        return rows

    def rows(self, live):
        """{repository: its rows}, each name once in all, as it is an address: the folder of the open session of that
        name, by live, {name: folder}, else the first there is. my.app and my-app have one name for their sessions."""
        found, placed = {}, set()
        for repo_name, rows in self.repos.items():
            for row in rows:
                name, path = row[0], row[2]
                if name not in placed and os.path.isdir(path) and (name not in live or same(live[name], path)):
                    placed.add(name)
                    found.setdefault(repo_name, []).append(row)
        for name, path in sorted(live.items()):  # The sessions of no worktree above, whose folder went outside dev.
            if name not in placed:
                repo_name = next((r for r in found if name.startswith(f"{slug(r)}/")), name.partition("/")[0])
                found.setdefault(repo_name, []).append((name, name.partition("/")[2] or name, path, False))
        return found

    def folder(self, name):
        """The folder of the worktree called name, for one whose session is closed; None without it."""
        def found():
            return next((Path(row[2]) for rows in self.rows({}).values() for row in rows if row[0] == name), None)

        if not found():
            self.refresh(self.LIVE, wait=3)
        return found()

    def shared(self, folder):
        """How many files the folder's log has, read again when it changed."""
        log = Path(folder) / ".dev/share/log.jsonl"
        try:
            stat = log.stat()
        except OSError:
            return 0
        stamp = stat.st_mtime_ns, stat.st_size
        if self.logs.get(log, (None,))[0] != stamp:
            self.logs[log] = stamp, len(read_log(log.parent))
        return self.logs[log][1]

    def look(self):
        """{version, terminal, unsure, repos: [{name, worktrees: [{name, label, main, open, agents, files}]}]}. unsure says why
        the agents are those last seen, "" for those now."""
        with self.lock:
            if self.state and time.monotonic() - self.looked < self.LIVE:
                return self.state
            live = {name: path for _, name, path in dev_sessions()}
            known = {row[0] for rows in self.repos.values() for row in rows}
            # The first page waits for the first list, any other shows the last.
            self.refresh(0 if set(live) - known - self.live else self.GIT, wait=0 if self.lists else 3)
            self.live = set(live)
            repos = self.rows(live)
            unsure = ""
            try:
                self.agents = live_agents(self.titles)
            except Fail as error:
                unsure = str(error)
            self.state = {"version": version(), "terminal": terminal_on(), "unsure": unsure, "repos": [{"name": repo_name, "worktrees": [
                {"name": name, "label": branch, "main": is_main, "open": name in live, "agents": [{key: agent[key] for key in self.SHOWN} for agent in self.agents.get(name, [])],
                 "files": self.shared(path)} for name, branch, path, is_main in rows]}
                for repo_name, rows in repos.items()]}
            self.looked = time.monotonic()
            return self.state

    def entries(self, folder):
        """The folder's log, an agent's entries with the title of the session they came from, where it has one, and by
        the name the agent has now, or had last."""
        entries = read_log(Path(folder) / ".dev/share")
        with self.lock:
            names = self.titles.read(NAMED, lambda path: named(), {})
            for entry in entries:
                for who, name in (("agent", "by"), ("to", "to_name")):
                    if isinstance(entry.get(who), str) and entry[who] in names:
                        entry[name] = names[entry[who]]
                if title := self.titles.of_session(entry.get("from"), entry.get("session"), folder):
                    entry["title"] = title
        return entries
