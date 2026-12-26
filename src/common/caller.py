"""Who runs dev, an agent or you: for dev share, dev tell and dev mcp."""

import contextlib
import os
import re
import tempfile
from pathlib import Path

from common.agents import HC_SOCKET, HcBarred, HcDown, hc_agents, named
from common.names import Titles, claude_session, kind_in, live_agents, places, serves
from common.runtime import Fail, parents, tmux
from common.sessions import dev_sessions


def for_agent():
    """Whether dev does what an agent asked of dev mcp, which runs outside the agent's sandbox, so that what the agent may
    not reach is for dev to refuse."""
    return bool(os.environ.get("DEV_MCP"))


def terminals():
    """hc_agents, none while herdr-core does not run."""
    try:
        return hc_agents()
    except HcBarred:
        raise Fail("this process may not connect to herdr-core, as in Codex's sandbox: use the tools of the MCP server "
                   "dev-cli, which dev mcp is, instead")
    except HcDown:
        return []


def agents():
    """The running agents dev started, as live_agents has them, with their session (worktree)."""
    running = terminals()
    return [{**a, "worktree": name} for name, found in (live_agents(Titles(), places(), running) if running else {}).items()
            for a in found if a["ref"]]


def under():
    """(claude, codex, agy, cursor, opencode or grok, its pid, its labels in herdr-core where dev started it), from the
    processes dev runs under, else its environment, as a sandbox can hide the processes outside; "" for what nothing tells."""
    kind, own, labels = "", "", {}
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
            labels = ours[pid] if kind == ours[pid].get("dev.kind") else {}
            break
    return kind or ("claude" if os.environ.get("CLAUDECODE") else "codex" if os.environ.get("CODEX_THREAD_ID") else ""), own, labels


def session_id(kind, pid):
    """The id of the session the agent, of this kind and process, has, else its pid, which tells running sessions apart."""
    if kind == "claude" and pid and (own := claude_session(pid).get("sessionId")):
        return own
    # CLAUDE_CODE_SESSION_ID is what claude --resume takes; Claude Code's other *_SESSION_ID are not.
    keys = ["CLAUDE_CODE_SESSION_ID"] + sorted(
        k for k in os.environ if re.fullmatch(r"(CODEX|CURSOR|OPENCODE|ANTIGRAVITY)\w*_(SESSION|THREAD|CONVERSATION)_ID", k))
    return next((os.environ[k] for k in keys if os.environ.get(k)), pid)


def caller(others=None):
    """Who runs dev, None for you: {kind, worktree, session, pane} of an agent, each "" when nothing tells it. The one of
    others, by default agents(), that it is has all they have; one dev started that is none of them its id and last name."""
    kind, pid, labels = under()
    own = labels.get("dev.id")
    if own and others is None:
        others = []
        with contextlib.suppress(Fail):
            others = agents()
    me = next((a for a in others or () if own and a["id"] == own), None)
    # What dev mcp runs is an agent's, also when nothing tells of what kind.
    in_hc = os.environ.get("HC_TERMINAL_ID") and os.environ.get("HC_SOCKET") == str(HC_SOCKET)
    if not (me or kind or in_hc or for_agent()):
        return None
    me = me or {"kind": kind, "worktree": labels.get("dev.session") or here()[0], "session": "",
                **({"id": own, "name": named().get(own, "")} if own else {})}
    return {**me, "session": me["session"] or session_id(kind, pid), "pane": me.get("pane") or pane()}


def shared_by(me):
    """What share_file logs of the caller."""
    if not me:
        return {"sender": "me", "pane": pane()}
    return {"sender": me["kind"] or "agent", "session": me["session"], "pane": me["pane"], "agent": me.get("id", ""),
            "by": me.get("name", "")}


def here():
    """(name, folder) of the open session in whose folder dev runs, "" and None outside them."""
    cwd = Path.cwd().resolve()
    found = [(name, Path(path)) for _, name, path in dev_sessions() if Path(path).resolve() in (cwd, *cwd.parents)]
    return max(found, key=lambda one: len(str(one[1])), default=("", None))


def works_in(me):
    """(name, folder) of the open session the caller works in: an agent's own, wherever it runs dev, else the one here;
    None for the folder without one."""
    if not me or not me.get("id"):
        return here()
    return next(((name, Path(path)) for _, name, path in dev_sessions() if name == me["worktree"]), (me["worktree"], None))


def pane():
    """The tmux window.pane dev runs in, as dev ls -l lists it, or ""."""
    if not os.environ.get("TMUX_PANE"):
        return ""
    return tmux("display-message", "-p", "-t", os.environ["TMUX_PANE"], "#{window_index}.#{pane_index}",
                check=False).stdout.strip()


def within(me):
    """The folders the caller may have files sent from by the tools of dev mcp: that of its open session, where it is certain
    which agent it is, and the one for temporary files. None for any, in a shell."""
    if not for_agent():
        return None
    own = works_in(me)[1] if me and me.get("id") else None
    return [folder.resolve() for folder in (own, Path(tempfile.gettempdir())) if folder]
