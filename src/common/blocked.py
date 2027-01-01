"""dev __blocked, which tmux's status line runs every few seconds for each terminal: so it imports next to nothing."""

import json
import os
import signal
import socket
import time

LONG = 60  # Seconds after which an agent that has begun nothing is not merely slow to start.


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


def state_of(terminal):
    """agent_word, and "not begun" for an agent whose state nothing tells and that, long after its start, has no conversation, by
    its file of common/conversations.py: most likely it asks something first, such as whether to trust the folder, or to sign in."""
    word, own = agent_word(terminal), (terminal.get("labels") or {}).get("dev.id")
    if word == "unknown" and own and time.time() - terminal.get("created_ms", 0) / 1000 > LONG:
        try:
            data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
            with open(os.path.join(data, "dev-cli/conversations", f"{own}.json"), encoding="utf-8") as file:
                if json.load(file).get("why") == "starting":
                    return "not begun"
        except (OSError, ValueError, AttributeError):
            pass
    return word


def who_wait(states):
    """"2 blocked, 1 not begun", for the agents with these states, "" when none waits for you."""
    return ", ".join(f"{count} {word}" for word in ("blocked", "not begun") if (count := states.count(word)))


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
        if waits := who_wait([state_of(one) for one in said["result"]["terminals"]
                             if one.get("state") == "live" and (one.get("labels") or {}).get("dev.session")]):
            print(waits, flush=True)
    except Exception:
        pass
