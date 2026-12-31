"""dev __blocked, which tmux's status line runs every few seconds for each terminal: so it imports next to nothing."""

import json
import os
import signal
import socket


def socket_path():
    """The socket of dev's own herdr-core server."""
    return os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "dev-cli/hc/core.sock")


def agent_word(terminal):
    """An agent's state as dev has it everywhere: idle, working, blocked, or unknown when hc tells none of them, or for an
    agent outside hc, {}. done counts as idle, as hc reports it after every turn, and so does error, for a turn that ended in
    one, as at a usage limit: the agent waits at its prompt."""
    status = terminal.get("status")
    word = status.get("state") if isinstance(status, dict) else status
    return {"idle": "idle", "done": "idle", "error": "idle", "working": "working", "blocked": "blocked"}.get(word, "unknown")


def cmd_blocked():
    """dev __blocked: "2 blocked" when two agents are: it starts nothing, prints nothing when it cannot tell, and ends in any
    case."""
    signal.alarm(3)
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(1)
            conn.connect(socket_path())
            conn.sendall(b'{"jsonrpc": "2.0", "id": 1, "method": "terminal.list", "params": {}}\n')
            with conn.makefile(encoding="utf-8") as lines:
                said = next(message for message in map(json.loads, lines) if message.get("id") == 1)
        blocked = sum(one.get("state") == "live" and bool((one.get("labels") or {}).get("dev.session")) and agent_word(one) == "blocked"
                      for one in said["result"]["terminals"])
        if blocked:
            print(f"{blocked} blocked", flush=True)
    except Exception:
        pass
