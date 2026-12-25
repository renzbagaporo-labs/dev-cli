"""What the page's sidebar shows: every named repository's worktrees, with their agents and files."""

import contextlib
import itertools
import json
import os
import re
import socket
import threading
import time
import unicodedata
from pathlib import Path

from common.agents import AGENTS, agent_word, hc_binary, hc_call, HcDown
from common.repositories import common_dir, configured_name, foreign, label, worktrees
from common.runtime import LOCK, NAMES, Fail, run, same, slug, tmux, version
from common.sessions import dev_sessions, is_dev_session
from common.sharing import read_lines, read_log, terminal_on

# An agent's names, and what else its terminal title says besides the task, when a part of the title is only that.
KINDS = {"claude": "claude|claude code", "codex": "codex|openai codex", "agy": "agy|antigravity", "grok": "grok|grok build",
         "opencode": "opencode|oc", "cursor": "cursor|cursor agent|agent"}
NO_TASK = "|".join(KINDS.values()) + "|ready|idle|working|thinking|running|waiting|starting|action required"
TITLE_MAX = 120


def clean(text):
    """A title from a terminal or an agent's file, which is any text at all, as one plain line of at most TITLE_MAX."""
    text = "".join(" " if c.isspace() else c for c in str(text) if c.isspace() or unicodedata.category(c)[0] != "C")
    text = " ".join(text.split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


def task_in(title, places=()):
    """The task a terminal title names, "" when it names none: without a spinner or status sign, and the agent's name,
    its state and places, the folder and the like, at either end."""
    def said(part):
        word = part.strip("[]()!.\N{HORIZONTAL ELLIPSIS} ").lower()
        return (not word or word in known or re.fullmatch(NO_TASK, word)
                or re.fullmatch(r"[~/]\S*", part)
                or re.match(AGENTS + r"(-agent)? (resume\b|-)", word))  # Or its title for a command.

    if re.match(r"\S+@\S+: ?[~/]", title):  # A shell's own title.
        return ""
    known = {str(place).lower() for place in places}
    text = clean(title)
    # Symbols, and what is drawn with punctuation; a bracket, a quote, #, @, $ or / may begin a task.
    signs = lambda c: unicodedata.category(c) in ("So", "Sk") or c in " *\u00b7\u2022\u2026-\u2013\u2014|:"
    text = "".join(itertools.dropwhile(signs, text))
    parts = re.split(r"( [-|\u00b7\u2022\u2013\u2014] |: )", text)  # Each second one a separator.
    while parts and said(parts[0]):
        parts = parts[2:]
    while parts and said(parts[-1]):
        parts = parts[:-2]
    return "".join(parts).strip(" |")


def tail_titles(log):
    """The title a Claude Code transcript ends with: the one given to the session, else the one Claude Code made."""
    with log.open("rb") as file:
        file.seek(max(0, log.stat().st_size - (1 << 18)))
        lines = file.read().decode(errors="replace").splitlines()
    found = {}
    for line in lines:
        if '-title"' in line[:200]:
            with contextlib.suppress(ValueError, AttributeError, TypeError, RecursionError):
                entry = json.loads(line)
                found[entry.get("type")] = entry.get("customTitle") or entry.get("aiTitle")
    return found.get("custom-title") or found.get("ai-title") or ""


def codex_titles(index):
    """{session id: name} of Codex's session_index.jsonl, to which a new name is appended."""
    return {e["id"]: e.get("thread_name") or "" for e in read_lines(index) if "id" in e}


class Titles:
    """The names agents' own files give their sessions, each file read again only when it changed."""

    def __init__(self):
        self.files = {}

    def read(self, path, parse, default):
        try:
            stat = path.stat()
            stamp = stat.st_mtime_ns, stat.st_size
            if self.files.get(path, (None,))[0] != stamp:
                self.files[path] = stamp, parse(path)
            return self.files[path][1]
        except (OSError, ValueError, TypeError, RecursionError):
            return default

    def of_session(self, kind, session, folder):
        """The name of the session with this id, that ran in folder; "" without one."""
        if not re.fullmatch(r"[\w-]{8,64}", str(session)):
            return ""
        if kind == "codex":
            home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            return clean(self.read(home / "session_index.jsonl", codex_titles, {}).get(session, ""))
        if kind == "claude":
            home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            log = home / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder)) / f"{session}.jsonl"
            return clean(self.read(log, tail_titles, ""))
        return ""

    def of_process(self, kind, pid, folder):
        """(session id, its name) of the agent that is the process pid, by what the agent itself records of it."""
        if kind == "claude":  # Its sessions/<pid>.json, which it keeps up to date.
            home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            own = self.read(home / "sessions" / f"{pid}.json", lambda path: json.loads(path.read_text()), {})
            if isinstance(own, dict) and str(own.get("pid")) == str(pid) and own.get("sessionId"):
                name = "" if own.get("nameSource") == "derived" else clean(own.get("name") or "")
                return own["sessionId"], name or self.of_session(kind, own["sessionId"], folder)
        if kind == "codex":  # The one transcript it holds open, where the system tells; with subagents it holds more.
            opened = set()
            with contextlib.suppress(OSError):
                for link in os.scandir(f"/proc/{pid}/fd"):
                    with contextlib.suppress(OSError):
                        opened |= set(re.findall(r"/rollout-.*?-([0-9a-f]{8}(?:-[0-9a-f]+){4})\.jsonl$", os.readlink(link.path)))
            if len(opened) == 1:
                return (session := opened.pop()), self.of_session(kind, session, folder)
        return "", ""


def live_agents(titles, places):
    """{session name: its agents} for the open sessions, in the order of their panes: [{kind, title, state, session,
    pane}]. title is what the session is about, state one of idle, working and blocked, session its id and pane the
    tmux window.pane, each "" when nothing tells it for certain. places has (folder, words its title may be made of)
    for each session."""
    try:
        listed = hc_call("terminal.list", timeout=5).get("terminals", []) if hc_binary() else []
    except (Fail, HcDown, OSError):
        listed = []
    hc = {t["name"]: t for t in listed if t.get("state") == "live" and (t.get("labels") or {}).get("dev.session")}
    children, commands = {}, {}
    for line in run("ps", "-A", "-ww", "-o", "pid=,ppid=,command=", check=False).stdout.splitlines():
        pid, parent, *command = line.split(None, 2)
        commands[pid] = command[0].split() if command else []
        children.setdefault(parent, []).append(pid)

    def kind_of(pid):
        words = commands.get(pid) or [""]
        if any("/cursor-agent/" in word for word in words[:3]):
            return "cursor"  # Which its command agent does not tell.
        names = [Path(word).name.lower() for word in words[:2]]
        # The program, or the script a runtime runs.
        for name in names if re.fullmatch(r"node|bun|deno|python[\d.]*", names[0]) else names[:1]:
            if match := re.fullmatch(AGENTS + r"(\.js|-.*)?", name):
                return match[1]
        return ""

    def agents_in(pid):
        """(kind, pid) of the agents under the process pid, kind an hc terminal for one attached there; what an agent
        itself runs is not looked at."""
        words = commands.get(pid) or [""]
        if len(words) > 2 and Path(words[0]).name == "herdr-core" and words[1] == "attach":
            return [(hc.pop(words[2]), "")] if words[2] in hc else []
        if kind := kind_of(pid):
            return [(kind, pid)]
        return [found for child in children.get(pid, []) for found in agents_in(child)]

    def add(name, kind, pid, title, pane_at):
        state, (folder, words) = "", places.get(name, ("", ()))
        if isinstance(kind, dict):
            terminal, word = kind, agent_word(kind)
            kind, title, state = terminal["labels"].get("dev.kind") or "agent", terminal.get("title"), word
            pid = next((p for k, p in agents_in(str(terminal.get("pid"))) if k == kind), "")
        session, recorded = titles.of_process(kind, pid, folder) if pid else ("", "")
        found.setdefault(name, []).append({
            "kind": kind, "title": task_in(title or "", words) or recorded, "session": session, "pane": pane_at,
            "state": state if state in ("idle", "working", "blocked") else ""})

    found, host = {}, socket.gethostname()
    # The title last, as it may hold anything; tmux's own is the host's name.
    panes = tmux("list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{window_index}.#{pane_index}\t#{pane_title}",
                 check=False)
    for line in panes.stdout.splitlines():
        full, pid, pane_at, title = [*line.split("\t", 3), "", "", ""][:4]
        if is_dev_session(full):
            for kind, agent_pid in agents_in(pid):
                add(full[3:], kind, agent_pid, "" if title in (host, host.partition(".")[0]) else title, pane_at)
    for terminal in [*hc.values()]:  # Those no pane shows.
        add(terminal["labels"]["dev.session"], terminal, "", "", "")
    return found


class Tree:
    """What the page's sidebar shows. However many pages are open, tmux and herdr-core are asked at most every LIVE
    seconds. git is asked for the worktrees by a thread of its own, every GIT seconds while a page asks or when a
    session opens that is not among them, so a slow one keeps no answer waiting: the last list stands meanwhile."""
    LIVE, GIT, PATIENCE = 1.5, 10, 10

    def __init__(self):
        self.lock = threading.Lock()
        self.repos = {}  # Each named repository to [(name, label, folder, is main)], replaced as a whole.
        self.listed = threading.Condition()
        self.listing, self.lists, self.last = False, 0, 0
        self.state, self.looked, self.live = None, 0, set()
        self.titles = Titles()
        self.logs = {}  # A log.jsonl to (its time and size, how many files, the last one's entry).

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
        """(how many files, the last one's entry) of the folder's log, read again when it changed."""
        log = Path(folder) / ".dev/share/log.jsonl"
        try:
            stat = log.stat()
        except OSError:
            return 0, None
        stamp = stat.st_mtime_ns, stat.st_size
        if self.logs.get(log, (None,))[0] != stamp:
            entries = read_log(log.parent)
            last = entries[-1] if entries else {}
            last = {key: last[key] for key in ("file", "name", "time") if key in last}
            self.logs[log] = stamp, len(entries), last or None
        return self.logs[log][1:]

    def look(self):
        """{version, repos: [{name, worktrees: [{name, label, main, open, agents, files, last}]}]}."""
        with self.lock:
            if self.state and time.monotonic() - self.looked < self.LIVE:
                return self.state
            live = {name: path for _, name, path in dev_sessions()}
            known = {row[0] for rows in self.repos.values() for row in rows}
            # The first page waits for the first list, any other shows the last.
            self.refresh(0 if set(live) - known - self.live else self.GIT, wait=0 if self.lists else 3)
            self.live = set(live)
            repos = self.rows(live)
            agents = live_agents(self.titles, {row[0]: (row[2], {row[1], repo_name, Path(row[2]).name, *row[0].split("/")})
                                               for repo_name, rows in repos.items() for row in rows})
            self.state = {"version": version(), "terminal": terminal_on(), "repos": [{"name": repo_name, "worktrees": [
                {"name": name, "label": branch, "main": is_main, "open": name in live, "agents": agents.get(name, []),
                 **dict(zip(("files", "last"), self.shared(path)))} for name, branch, path, is_main in rows]}
                for repo_name, rows in repos.items()]}
            self.looked = time.monotonic()
            return self.state

    def entries(self, folder):
        """The folder's log, an agent's entries with the title of the session they came from, where it has one."""
        entries = read_log(Path(folder) / ".dev/share")
        with self.lock:
            for entry in entries:
                if title := self.titles.of_session(entry.get("from"), entry.get("session"), folder):
                    entry["title"] = title
        return entries
