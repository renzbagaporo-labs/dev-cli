"""dev share: sharing a file, from the agent dev runs under or from you."""

import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote

from common.agents import HcDown, hc_agents
from common.login import stored, upload_key
from common.names import kind_in, name_of, serves
from common.repositories import require_repo
from common.runtime import Fail, run, tmux
from common.sessions import dev_sessions, session
from common.sharing import open_file, page_url, share_file, start_server

def parents():
    """(pid, its command line's words) of the processes dev runs under, the nearest first. The first process counts: in
    Codex's sandbox it is Codex's."""
    pid = os.getppid()
    while pid > 0:
        out = run("ps", "-ww", "-o", "ppid=,command=", "-p", str(pid), check=False).stdout.split()
        if len(out) < 2:
            break
        yield str(pid), out[1:]
        pid = int(out[0])


def agent():
    """(claude, codex, agy, cursor, opencode or grok, its pid, its id where dev started it), from the processes dev runs
    under, else ("me", "", "")."""
    kind, own = "", ""
    try:
        ours = {str(t["pid"]): t["labels"] for t in hc_agents()}
    except (Fail, HcDown, OSError):
        ours = {}
    for pid, words in parents():
        if found := kind_in(words):
            kind, own = kind or found, own or pid
        if serves(words):  # The one several codex or agy share, under any of them.
            break
        if pid in ours:
            return kind or "me", own, ours[pid].get("dev.id", "") if kind == ours[pid].get("dev.kind") else ""
    return kind or "me", own, ""


def session_id(pid):
    """The agent's session id from its environment, else its pid, which tells running sessions apart."""
    # CLAUDE_CODE_SESSION_ID is what claude --resume takes; Claude Code's other *_SESSION_ID are not.
    keys = ["CLAUDE_CODE_SESSION_ID"] + sorted(
        k for k in os.environ if re.fullmatch(r"(CODEX|CURSOR|OPENCODE|ANTIGRAVITY)\w*_(SESSION|THREAD|CONVERSATION)_ID", k))
    return next((os.environ[k] for k in keys if os.environ.get(k)), pid)


def within():
    """The folders an agent may share files from with the tools of dev mcp, which run outside its sandbox: its worktree
    and the one for temporary files. None for any, in a shell."""
    if not os.environ.get("DEV_MCP"):
        return None
    top = run("git", "rev-parse", "--show-toplevel", check=False).stdout.strip()
    top = Path(top).resolve() if top else None
    home = Path.home().resolve()
    return [*([top] if top and top not in (home, *home.parents) else []), Path(tempfile.gettempdir()).resolve()]


def pane():
    """The tmux window.pane dev runs in, as dev ls -l lists it, or ""."""
    if not os.environ.get("TMUX_PANE"):
        return ""
    return tmux("display-message", "-p", "-t", os.environ["TMUX_PANE"], "#{window_index}.#{pane_index}",
                check=False).stdout.strip()


def cmd_share(file, note, sender, given_session, curl):
    main = require_repo("dev share")
    top = Path(run("git", "rev-parse", "--show-toplevel").stdout.strip())
    if dev_sessions():
        start_server()  # For a session opened before dev had it, or a server that died.
    url = page_url(session(main, top))
    if curl:
        password = stored()
        key = f"-H 'Authorization: Bearer {upload_key(password)}' \\\n  " if password else ""
        return print(f"curl {key}--data-binary @FILE \\\n  '{url}upload?name=FILE'")
    if file is None:
        return print(url)
    found, pid, own = agent()
    try:
        with open_file(file, within()) as src:
            entry = share_file(top / ".dev/share", src, file.name, note, sender or found,
                               given_session or (session_id(pid) if pid else ""), pane(),
                               **({} if sender or not own else {"agent": own, "by": name_of(own)}))
    except (FileNotFoundError, NotADirectoryError, PermissionError) as error:
        raise Fail(f"cannot share {file}: {error.strerror}")
    print(f"{url}#{quote(entry['file'])}")
