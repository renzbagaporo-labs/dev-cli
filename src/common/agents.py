"""The agents that run in dev's herdr-core server, and the panes attached to them."""

import contextlib
import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from common.runtime import HERE, Fail
from common.sessions import client_session, is_dev_session

AGENTS = r"(claude|codex|agy|cursor|opencode|grok)"

# Agents in hc terminals. In a dev session the shell runs claude, codex and agy through
# dev __agent, which starts each in a terminal of dev's own herdr-core (hc) server and puts the pane
# on it. The agent reports its state to hc itself (OSC 7501); hc types into it only after a person's
# draft and never into a dialog; and it keeps running if the pane goes, so dev ls, close and rm ask
# hc about a session's agents as well as tmux.
# Arguments that run an agent without its interactive screen, or only print: run as they are.
HEADLESS = {
    "claude": {"-p", "--print", "-h", "--help", "-v", "--version", "mcp", "config", "doctor", "update", "install",
               "setup-token", "plugin", "migrate-installer", "auth"},
    "codex": {"exec", "e", "login", "logout", "mcp", "mcp-server", "app-server", "completion", "sandbox", "debug",
              "apply", "a", "cloud", "features", "queue", "help", "-h", "--help", "-V", "--version"},
    "agy": {"-p", "--print", "--prompt", "-h", "--help", "-v", "--version", "acp"},
}
HC_HOME = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "dev-cli/hc"
HC_SOCKET = HC_HOME / "core.sock"
# What dev's hc server starts with: enough to run, nothing of the shell that started it, whose
# variables would reach every agent. Each agent gets its own pane's environment on top.
HC_KEEP = ("HOME", "USER", "LOGNAME", "SHELL", "PATH", "LANG", "LC_ALL", "TERM")


class HcDown(Exception):
    """dev's hc server is not running."""


def hc_binary():
    """herdr-core, beside dev, as it is installed, else on PATH; None without it."""
    beside = HERE / "herdr-core"
    return str(beside) if os.access(beside, os.X_OK) else shutil.which("herdr-core")


def hc_env(base):
    """base, pointed at dev's own hc server: its socket, and a runtime folder of its own, so the
    server never starts as a systemd user service but as a process dev starts and stops."""
    return {**base, "HC_SOCKET": str(HC_SOCKET), "HC_SESSION": "dev-cli", "XDG_RUNTIME_DIR": str(HC_HOME / "run")}


def hc_call(method, timeout=30, **params):
    """One JSON-RPC call to dev's hc server; its result. HcDown when none runs."""
    conn = socket.socket(socket.AF_UNIX)
    conn.settimeout(timeout)
    try:
        conn.connect(str(HC_SOCKET))
    except OSError:
        conn.close()
        raise HcDown()
    with conn, conn.makefile("rw", encoding="utf-8") as stream:
        stream.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n")
        stream.flush()
        for line in stream:
            message = json.loads(line)
            if message.get("id") == 1:
                if "error" in message:
                    error = message["error"]
                    raise Fail(f"hc {method}: {error.get('message')} ({(error.get('data') or {}).get('kind', '')})")
                return message["result"]
    raise HcDown()


def hc_running():
    try:
        hc_call("server.status", timeout=5)
        return True
    except (HcDown, OSError):
        return False


def hc_start():
    """Start dev's hc server unless it runs, from a clean environment."""
    if hc_running():
        return
    run_dir = HC_HOME / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(run_dir, 0o700)
    clean = hc_env({k: os.environ[k] for k in HC_KEEP if k in os.environ})
    result = subprocess.run([hc_binary(), "server", "start"], env=clean, cwd="/", stdin=subprocess.DEVNULL,
                            capture_output=True, text=True)
    deadline = time.monotonic() + 15
    while not hc_running():
        if time.monotonic() > deadline:
            raise Fail(f"hc did not start: {(result.stderr or result.stdout).strip()}")
        time.sleep(0.1)


def hc_stop():
    """End every agent in dev's hc server, then the server."""
    if not hc_running():
        return
    subprocess.run([hc_binary(), "server", "stop"], env=hc_env(os.environ), cwd="/", stdin=subprocess.DEVNULL,
                   capture_output=True, text=True)


def agents_of(name):
    """The live agents of the session <key> name, as hc lists them: [{name, status, ...}]."""
    if not hc_binary():
        return []
    try:
        listed = hc_call("terminal.list", labels={"dev.session": name})
    except HcDown:
        return []
    return [t for t in listed.get("terminals", []) if t.get("state") == "live"]


def agent_word(terminal):
    """An agent's state as dev shows it: done counts as idle, as hc reports done after every turn."""
    status = terminal.get("status")
    word = status.get("state") if isinstance(status, dict) else status
    return {"done": "idle", None: "running"}.get(word, word)


def agent_line(terminal):
    """An agent as dev ls -l and a refusal list it."""
    return f"{terminal['name']}  {agent_word(terminal)} (hc)"


def agent_lines(name):
    """A line per live agent of the session, for refusals."""
    return [agent_line(t) for t in agents_of(name)]


def kill_agents(name):
    for terminal in agents_of(name):
        with contextlib.suppress(Fail, HcDown):
            hc_call("terminal.kill", terminal=terminal["name"])


def name_process(name):
    """Show this process as name in ps and dev ls, rather than python3."""
    with contextlib.suppress(Exception):
        import ctypes
        ctypes.CDLL(None).prctl(15, name.encode()[:15], 0, 0, 0)  # PR_SET_NAME


def cmd_agent(kind, args):
    """dev __agent <kind> [args]: the agent in an hc terminal, this pane on it; as it is outside a dev
    session, off a terminal, for a headless run, or without herdr-core."""
    real = shutil.which(kind)
    if not real:
        raise Fail(f"{kind} is not installed")
    full = client_session()
    wrap = (sys.stdin.isatty() and sys.stdout.isatty() and hc_binary() and full and is_dev_session(full)
            and not HEADLESS.get(kind, set()) & set(args))
    if not wrap:
        os.execv(real, [kind, *args])
    hc_start()
    taken = {t.get("name") for t in hc_call("terminal.list").get("terminals", [])}
    base = f"{full[:2]}-{kind}"
    name = next(n for n in (base if i == 1 else f"{base}-{i}" for i in itertools.count(1)) if n not in taken)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HC_")}
    hc_call("terminal.run", argv=[real, *args], cwd=os.getcwd(), name=name, env=env, no_parent=True,
            no_notify=True, rm=True, labels={"dev.session": full[3:], "dev.kind": kind,
                                             "dev.pane": os.environ.get("TMUX_PANE", "")})
    attach(name, kind)


def attach(name, kind=None):
    """Put this terminal on the agent name until it ends; again after hc restarts, which ends every
    attachment but not the agents."""
    name_process(kind or (name.split("-")[1] if "-" in name else name))
    while True:
        try:
            core = hc_call("server.status")["pid"]
        except HcDown:
            return
        subprocess.call([hc_binary(), "attach", name], env=hc_env(os.environ))
        try:
            terminal = hc_call("terminal.get", terminal=name)
        except (Fail, HcDown):
            return  # It ended, and hc removed it; or hc is gone.
        if terminal.get("state") != "live":
            return
        try:
            restarted = hc_call("server.status")["pid"] != core
        except HcDown:
            return
        if not restarted:
            print(f"dev: {name} runs on; dev __attach {name} puts a pane back on it", file=sys.stderr)
            return
