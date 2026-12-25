"""dev share: sharing a file, from the agent dev runs under or from you."""

import os
import re
from pathlib import Path
from urllib.parse import quote

from common.agents import AGENTS, HcDown, hc_agents
from common.login import stored, upload_key
from common.names import name_of
from common.repositories import require_repo
from common.runtime import Fail, run, tmux
from common.sessions import dev_sessions, session
from common.sharing import page_url, share_file, start_server

def serves(words):
    """Whether the arguments of a codex or agy, words, run it as a background server: by the first that is no option."""
    words = iter(words)
    for word in words:
        if not word.startswith("-"):
            return word in ("app-server", "server")
        if word in ("-c", "--config", "--enable", "--disable", "-p", "--profile", "-C", "--cd", "-m", "--model"):
            next(words, "")  # Its value.
    return False


def agent():
    """(claude, codex, agy, cursor, opencode or grok, its pid, its id where dev started it), from the processes dev runs
    under, else ("me", "", "")."""
    pid, kind, own = os.getppid(), "", ""
    try:
        ours = {str(t["pid"]): t["labels"] for t in hc_agents()}
    except (Fail, HcDown, OSError):
        ours = {}
    while pid > 1:
        out = run("ps", "-o", "ppid=,command=", "-p", str(pid), check=False).stdout.split()
        if len(out) < 2:
            break
        # The program, or the script a runtime such as node runs: claude, codex-<platform>, cursor-agent.
        for n, word in enumerate(out[1:3], 2):
            if match := re.match(AGENTS, Path(word).name.lower()):
                kind, own = kind or match[1], own or str(pid)
                if match[1] in ("codex", "agy") and serves(out[n:]):  # The one several codex or agy share, under any of them.
                    return kind, own, ""
        if str(pid) in ours:
            return kind or "me", own, ours[str(pid)].get("dev.id", "") if kind == ours[str(pid)].get("dev.kind") else ""
        pid = int(out[0])
    return kind or "me", own, ""


def session_id(pid):
    """The agent's session id from its environment, else its pid, which tells running sessions apart."""
    # CLAUDE_CODE_SESSION_ID is what claude --resume takes; Claude Code's other *_SESSION_ID are not.
    keys = ["CLAUDE_CODE_SESSION_ID"] + sorted(
        k for k in os.environ if re.fullmatch(r"(CODEX|CURSOR|OPENCODE|ANTIGRAVITY)\w*_(SESSION|THREAD|CONVERSATION)_ID", k))
    return next((os.environ[k] for k in keys if os.environ.get(k)), pid)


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
        with open(file, "rb") as src:
            entry = share_file(top / ".dev/share", src, file.name, note, sender or found,
                               given_session or (session_id(pid) if pid else ""), pane(),
                               **({} if sender or given_session or not own else {"agent": own, "by": name_of(own)}))
    except (FileNotFoundError, IsADirectoryError, PermissionError) as error:
        raise Fail(f"cannot share {file}: {error.strerror}")
    print(f"{url}#{quote(entry['file'])}")
