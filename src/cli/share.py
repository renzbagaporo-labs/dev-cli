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

def for_agent():
    """Whether dev does what an agent asked of dev mcp, which runs outside the agent's sandbox, so that what the agent may
    not reach is for dev to refuse."""
    return bool(os.environ.get("DEV_MCP"))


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
    """(claude, codex, agy, cursor, opencode or grok, its pid, its labels in herdr-core where dev started it), from the
    processes dev runs under; the first is "agent" for one that nothing tells of, "me" for you."""
    kind, own, nobody = "", "", "agent" if for_agent() else "me"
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
            return kind or nobody, own, ours[pid] if kind == ours[pid].get("dev.kind") else {}
    return kind or nobody, own, {}


def session_id(pid):
    """The agent's session id from its environment, else its pid, which tells running sessions apart."""
    # CLAUDE_CODE_SESSION_ID is what claude --resume takes; Claude Code's other *_SESSION_ID are not.
    keys = ["CLAUDE_CODE_SESSION_ID"] + sorted(
        k for k in os.environ if re.fullmatch(r"(CODEX|CURSOR|OPENCODE|ANTIGRAVITY)\w*_(SESSION|THREAD|CONVERSATION)_ID", k))
    return next((os.environ[k] for k in keys if os.environ.get(k)), pid)


def within(session):
    """The folders an agent may have files sent from by the tools of dev mcp: that of its open session, none for "", and the
    one for temporary files. None for any, in a shell."""
    return [*(Path(path).resolve() for _, name, path in dev_sessions() if name == session),
            Path(tempfile.gettempdir()).resolve()] if for_agent() else None


def here():
    """(name, folder) of the open session in whose folder dev runs, "" and None outside them."""
    cwd = Path.cwd().resolve()
    found = [(name, Path(path)) for _, name, path in dev_sessions() if Path(path).resolve() in (cwd, *cwd.parents)]
    return max(found, key=lambda one: len(str(one[1])), default=("", None))


def pane():
    """The tmux window.pane dev runs in, as dev ls -l lists it, or ""."""
    if not os.environ.get("TMUX_PANE"):
        return ""
    return tmux("display-message", "-p", "-t", os.environ["TMUX_PANE"], "#{window_index}.#{pane_index}",
                check=False).stdout.strip()


def cmd_share(file, note, sender, given_session, curl):
    found, pid, labels = agent() if file else ("", "", {})
    if for_agent():  # Not by git, which an agent can have name any folder.
        own = labels.get("dev.session")
        name, top = next(((name, Path(path)) for _, name, path in dev_sessions() if name == own), (own, None)) if own else here()
        if not top:
            raise Fail("where you work, dev has no open session, so there is no page for the file")
    else:
        main = require_repo("dev share")
        top = Path(run("git", "rev-parse", "--show-toplevel").stdout.strip())
        name = session(main, top)
    if dev_sessions():
        start_server()  # For a session opened before dev had it, or a server that died.
    url = page_url(name)
    if curl:
        password = stored()
        key = f"-H 'Authorization: Bearer {upload_key(password)}' \\\n  " if password else ""
        return print(f"curl {key}--data-binary @FILE \\\n  '{url}upload?name=FILE'")
    if file is None:
        return print(url)
    try:
        with open_file(file, within(labels.get("dev.session"))) as src:
            entry = share_file(top, src, file.name, note, sender or found,
                               given_session or (session_id(pid) if pid else ""), pane(), linked=not for_agent(),
                               **({"agent": own, "by": name_of(own)} if not sender and (own := labels.get("dev.id")) else {}))
    except OSError as error:
        raise Fail(f"cannot share {file}: {error.strerror or error}")
    print(f"{url}#{quote(entry['file'])}")
