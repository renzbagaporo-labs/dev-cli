"""The agents that run in dev's herdr-core server, and the panes attached to them."""

import contextlib
import fcntl
import itertools
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from common.runtime import DATA, HERE, Fail, git, held, read_lines, run, unmarked
from common.sessions import client_session, is_dev_session
from common.units import in_unit

AGENTS = r"(claude|codex|agy|cursor|opencode|grok)"
LASTING = rf"dev-{AGENTS}-([0-9]{{1,9}})"  # An agent's name in herdr-core.
# Every name each agent dev started had, a line each, the last its latest: {time, id, name, ref, kind,
# worktree, title}, with the title its session has, once another, a minute or more later.
NAMED = DATA / "agents.jsonl"
TIME = "%Y-%m-%dT%H:%M:%S%z"

# Agents in hc terminals. In a dev session the shell runs claude, codex and agy through
# dev __agent, which starts each in a terminal of dev's own herdr-core (hc) server and puts the pane
# on it. The agent reports its state to hc itself (OSC 7501); hc types into it only after a person's
# draft and never into a dialog; and it keeps running if the pane goes, so dev ls, close and rm ask
# hc about a session's agents as well as tmux.
# Options and commands that run an agent without its interactive screen, or only print.
HEADLESS = {kind: set(words.split()) for kind, words in {
    "claude": "-p --print -h --help -v --version --bg --background --desktop auth auto-mode config doctor gateway import install "
              "logs mcp migrate-installer plugin plugins purge respawn rm setup-token stop kill ultrareview update upgrade",
    "codex": "-h --help -V --version exec e review login logout mcp mcp-server plugin app-server remote-control completion update "
             "doctor sandbox debug apply a cloud queue archive delete unarchive migrate-rollouts migrate-nfs-db exec-server "
             "features help",
    "agy": "-p --print --prompt -h --help -v --version --hub acp agent agents changelog conversations help install login logout "
           "mcp mic-serve models plugin plugins remote-control server update usage",
    "cursor": "-p --print -h --help -v --version",
    "opencode": "-h --help -v --version run serve web acp",
    "grok": "-p --single -h --help -v --version",
}.items()}
# The options after which an argument is their value; after those in MANY several can be, after those in MAYBE one or none.
VALUED = {kind: set(words.split()) for kind, words in {
    "claude": "--agent --agents --append-system-prompt --autocompact --debug-file --effort --environment --fallback-model "
              "--input-format --json-schema --max-budget-usd --model -n --name --output-format --permission-mode "
              "--permission-prompts --plugin-dir --plugin-url --remote-control-session-name-prefix --session-id "
              "--setting-sources --settings --system-prompt --system-prompt-snapshot",
    "codex": "-c --config --enable --disable --remote --remote-auth-token-env --env -m --model --local-provider -p --profile "
             "-s --sandbox -C --cd --add-dir -a --ask-for-approval",
    "agy": "--add-dir --agent --conversation -r --resume --effort --hub-port -i --prompt-interactive --input-format --json-schema "
           "--log-file --mode --model --output-format --print-timeout --project --settings",
    "cursor": "--api-key --model --output-format --workspace",
    "opencode": "-m --model -s --session --prompt --agent --port --hostname",
    "grok": "-m --model --cwd",
}.items()}
MANY = {"claude": {"--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools", "--disallowed-tools", "--file",
                   "--mcp-config", "--tools"}, "codex": {"-i", "--image"}}
MAYBE = {"claude": {"--cloud", "-d", "--debug", "--from-pr", "--prompt-suggestions", "--remote-control", "-r", "--resume",
                    "--teleport", "-w", "--worktree"}, "cursor": {"--resume"}}
HC_HOME = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "dev-cli/hc"
HC_SOCKET = HC_HOME / "core.sock"
# What dev's hc server starts with: enough to run, nothing of the shell that started it, whose
# variables would reach every agent. Each agent gets its own pane's environment on top.
HC_KEEP = ("HOME", "USER", "LOGNAME", "SHELL", "PATH", "LANG", "LC_ALL", "TERM")


class HcDown(Exception):
    """dev's hc server is not running."""


class HcBarred(Fail):
    """This process may not connect to dev's hc server, as in Codex's sandbox."""

    def __init__(self):
        super().__init__("this process may not connect to herdr-core, as in Codex's sandbox: use the tools of the MCP server "
                         "dev-cli, which dev mcp is, instead")


class HcSilent(Fail):
    """dev's hc server runs and gives no answer."""

    def __init__(self):
        super().__init__("herdr-core, which the agents run in, gives no answer")


def options_of(kind, args):
    """(the options, the first argument that is none and no option's value, "" without one) of what an agent is started with."""
    options, first, rest = set(), "", list(args)
    while rest:
        name, value, _ = rest.pop(0).partition("=")
        if name == "--":
            break  # What follows is a prompt, whatever it looks like.
        if not name.startswith("-") or name == "-":
            first = first or name
            continue
        if not name.startswith("--"):  # One letter or several, the last with its value, as in -cp or -mo3.
            for at, letter in enumerate(name[1:], 2):
                options.add(f"-{letter}")
                if any(f"-{letter}" in takes.get(kind, ()) for takes in (VALUED, MANY, MAYBE)):
                    name, value = f"-{letter}", name[at:] or value
                    break
        options.add(name)
        if value:
            continue
        if name in VALUED.get(kind, ()) or name in MANY.get(kind, ()):
            rest = rest[1:]
        while rest and not rest[0].startswith("-") and (name in MANY.get(kind, ()) or name in MAYBE.get(kind, ())):
            rest.pop(0)
            if name in MAYBE.get(kind, ()):
                break
    return options, first


def headless(kind, args):
    """Whether an agent started with args has no interactive screen: it is none you opened to work with."""
    options, first = options_of(kind, args)
    return bool(HEADLESS.get(kind, set()) & {*options, first})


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
        with conn:
            conn.connect(str(HC_SOCKET))
            with conn.makefile("rw", encoding="utf-8") as stream:
                stream.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n")
                stream.flush()
                for line in stream:
                    message = json.loads(line)
                    if message.get("id") == 1:
                        if "error" in message:
                            error = message["error"]
                            raise Fail(f"hc {method}: {error.get('message')} ({(error.get('data') or {}).get('kind', '')})")
                        return message["result"]
    except PermissionError:
        raise HcBarred()
    except (TimeoutError, socket.timeout, BlockingIOError):  # The first two are one from Python 3.10 on.
        raise HcSilent()
    except OSError:
        pass
    raise HcDown()


def hc_running():
    try:
        hc_call("server.status", timeout=5)
        return True
    except (HcDown, HcSilent):
        return False


def hc_start():
    """Start dev's hc server unless it runs, from a clean environment, in a unit of its own."""
    if hc_running():
        return
    run_dir = HC_HOME / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(run_dir, 0o700)
    clean = hc_env({k: os.environ[k] for k in HC_KEEP if k in os.environ})
    result = subprocess.run(in_unit(f"core-{secrets.token_hex(4)}", [hc_binary(), "server", "start"]), env=clean, cwd="/",
                            stdin=subprocess.DEVNULL, capture_output=True, text=True)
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


def hc_terminals(**given):
    """hc's terminals, each with its labels and a name; one without, as an agent can start, by its address."""
    return [{**t, "name": t.get("name") or t["address"], "labels": t.get("labels") or {}}
            for t in hc_call("terminal.list", **given).get("terminals", [])]


def hc_agents(timeout=5):
    """The live agents dev started, of every session, as hc lists them; none while hc does not run."""
    try:
        return [t for t in hc_terminals(timeout=timeout) if t.get("state") == "live" and t["labels"].get("dev.session")]
    except HcDown:
        return []


def cmd_blocked():
    """dev __blocked: "2 blocked" when two agents are, for tmux's status line, which runs it again and again: it starts
    nothing, prints nothing when it cannot tell, and ends in any case."""
    signal.alarm(3)
    with contextlib.suppress(Exception):
        if blocked := sum(agent_word(terminal) == "blocked" for terminal in hc_agents(timeout=1)):
            print(f"{blocked} blocked", flush=True)


def move_agents(new_session):
    """Have each agent, by its terminal, belong to the session new_session(terminal) names, where it names one. Those that
    live and could not be moved, by their names; one that ended meanwhile is none."""
    left = []
    for terminal in hc_agents():
        if session := new_session(terminal):
            try:
                hc_call("terminal.label", terminal=terminal["name"], labels={"dev.session": session})
            except (Fail, HcDown):
                left.append(terminal["name"])
    return [terminal["name"] for terminal in hc_agents() if terminal["name"] in left] if left else []


def agent_word(terminal):
    """An agent's state as dev has it everywhere: idle, working, blocked, or running when hc tells none of them, or for an
    agent outside hc, {}. done counts as idle, as hc reports it after every turn."""
    status = terminal.get("status")
    word = status.get("state") if isinstance(status, dict) else status
    return {"done": "idle"}.get(word, word) if word in ("idle", "done", "working", "blocked") else "running"


def kill_agents(agents):
    """End those of agents, as live_agents has them, that run in hc; HcSilent when it does not say that they ended."""
    for agent in agents:
        if agent["ref"]:
            try:
                hc_call("terminal.kill", terminal=agent["ref"])
            except HcSilent:
                raise
            except (Fail, HcDown):
                pass  # It ended meanwhile.


def name_process(name):
    """Show this process as name in ps and dev ls, rather than python3."""
    with contextlib.suppress(Exception):
        import ctypes
        ctypes.CDLL(None).prctl(15, name.encode()[:15], 0, 0, 0)  # PR_SET_NAME


def named():
    """{an agent's id: {its last name, kind and more, as record has it}}, of every agent dev started, those that ended too."""
    return {entry["id"]: entry for entry in recorded() if isinstance(entry.get("id"), str)
            and isinstance(entry.get("name"), str)}


def recorded():
    """The entries of NAMED, none of a file that cannot be read."""
    with contextlib.suppress(OSError):
        return read_lines(NAMED)
    return []


def record(agents):
    """Append the name each agent, {id, name, ref, kind, worktree, title}, has from now on, with its title, to NAMED: every name one had leads
    to its id. Not being able to is no reason for an agent not to start or be listed."""
    with contextlib.suppress(OSError):
        NAMED.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps({"time": time.strftime(TIME), **agent}) + "\n" for agent in agents]
        with open(NAMED, "a+b", opener=lambda path, flags: os.open(path, flags, 0o600)) as file:  # Titles are yours alone.
            fcntl.flock(file, fcntl.LOCK_EX)
            if file.seek(0, os.SEEK_END):
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":  # What a dev that was killed left.
                    lines.insert(0, "\n")
            file.write("".join(lines).encode())


def names_for(kind, session, terminals):
    """(the name in herdr-core, the name shown until there is a title) for a new agent in session, given the terminals
    herdr-core has. The first is dev-<kind>-<n>, n one more than any agent had, by NAMED and by those running; the other
    <repo>-<kind>-<worktree>-<n>, main for the main checkout, n the smallest none of those running there has."""
    refs = [str(entry.get("ref")) for entry in recorded()] + [terminal["name"] for terminal in terminals]
    last = max((int(match[2]) for ref in refs if (match := re.fullmatch(LASTING, ref))), default=0)
    repo_name, _, worktree = session.partition("/")
    taken = {terminal["labels"].get("dev.first") for terminal in terminals}
    first = (f"{repo_name}-{kind}-{worktree or 'main'}-{n}" for n in itertools.count(1))
    return f"dev-{kind}-{last + 1}", next(name for name in first if name not in taken)


def own_process(real, args):
    """What codex is to be started with besides args so that its commands and MCP servers are its own children, and its
    sessions its own. By default all of a user's codex share one background server, which has them all, with the
    environment of the codex that started it."""
    if any(arg.split("=")[0] in ("--no-daemon", "--remote") for arg in args):
        return []
    return ["--no-daemon"] if "--no-daemon" in run(real, "--help", check=False).stdout else []


def memory_limit():
    """The most memory an agent may have with all it starts, in bytes: git config dev.agentMemory, 8g say; 0 for no limit."""
    said = git(os.getcwd(), "config", "--type=int", "--get", "dev.agentMemory", check=False)
    limit = int(said.stdout) if said.returncode == 0 else 0
    if said.returncode > 1 or limit < 0 or 0 < limit < 1 << 26:
        raise Fail(f"git config dev.agentMemory is no amount of memory, such as 8g: {said.stderr.strip() or f'{limit} bytes'}")
    return limit


def cmd_agent(kind, args):
    """dev __agent <kind> [args]: the agent in an hc terminal, this pane on it; as it is outside a dev
    session, off a terminal, for a headless run, or without herdr-core."""
    real = shutil.which(kind)
    if not real:
        raise Fail(f"{kind} is not installed")
    full = client_session()
    wrap = (sys.stdin.isatty() and sys.stdout.isatty() and hc_binary() and full and is_dev_session(full)
            and not headless(kind, args))
    if not wrap:
        os.execv(real, [kind, *args])
    memory = memory_limit()
    hc_start()
    if kind == "codex":
        args = [*own_process(real, args), *args]
    env = {k: v for k, v in unmarked().items() if not k.startswith("HC_")}
    with contextlib.ExitStack() as locked:
        with contextlib.suppress(OSError):  # Better an agent without the lock than none.
            locked.enter_context(held("agents", "another agent to start"))  # Until it runs, so that no other takes its names.
        full = client_session() or full  # dev name can have renamed it while this waited.
        name, first = names_for(kind, full[3:], hc_terminals())
        # The id tells it from any other for good, also should NAMED get lost and its number be given again.
        own = secrets.token_hex(8)
        refused = HC_HOME / f"refused-{own}"
        start = lambda name: hc_call("terminal.run", argv=in_unit(f"agent-{own}", [real, *args], memory, refused), cwd=os.getcwd(), name=name, env=env, no_parent=True,
                                     no_notify=True, rm=True, labels={
                                         "dev.session": full[3:], "dev.kind": kind, "dev.pane": os.environ.get("TMUX_PANE", ""),
                                         "dev.id": own, "dev.first": first})
        try:
            start(name)
        except Fail:  # Its number is taken after all.
            name = f"dev-{kind}-{own}"
            start(name)
        record([{"id": own, "name": first, "ref": name, "kind": kind, "worktree": full[3:]}])
    attach(name, kind)
    if refused.exists():
        said = "; ".join(dict.fromkeys(filter(None, refused.read_text(errors="replace").splitlines())))
        refused.unlink()
        raise Fail(f"{kind} was not started, as systemd did not put it under the limit that git config dev.agentMemory sets: "
                   f"{said or 'its unit was made, but it was not moved there'}")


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
