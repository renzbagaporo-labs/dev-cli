"""The agents that run in dev's herdr-core server, and the panes attached to them."""

import contextlib
import fcntl
import itertools
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from common.blocked import agent_word, socket_path
from common.renames import notes_of, read_notes, take_agent
from common.runtime import DATA, HERE, Fail, git, held, read_lines, run, same, signals_as_found, tmux, unmarked
from common.sessions import client_session, dev_sessions, is_dev_session
from common.units import in_unit, without

AGENTS = r"(claude|codex|agy|cursor|opencode|grok)"
LASTING = rf"dev-{AGENTS}-([0-9]{{1,9}})"  # An agent's name in herdr-core.
# Every name each agent dev started had, a line each, the last its latest: {time, id, name, ref, kind,
# worktree, title}, with the title its session has, once another, a minute or more later.
NAMED = DATA / "agents.jsonl"
TIME = "%Y-%m-%dT%H:%M:%S%z"
SOON = 5  # Seconds within which an agent that ends did not start as it should have.

# Agents in hc terminals. In a dev session the shell runs claude, codex, agy and opencode through
# dev __agent, which starts each in a terminal of dev's own herdr-core (hc) server and puts the pane
# on it. The agent reports its state to hc itself (OSC 7501); hc types into it only after a person's
# draft and never into a dialog; and it keeps running if the pane goes, so dev wt ls, close and rm ask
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
    "opencode": "-h --help -v --version acp agent attach auth completion db debug export github import mcp models plug plugin pr "
                "providers run serve session stats uninstall upgrade web help",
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
    "opencode": "-m --model -s --session --prompt --agent --port --hostname --log-level --mdns-domain --replay-limit",
    "grok": "-m --model --cwd",
}.items()}
MANY = {"claude": {"--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools", "--disallowed-tools", "--file",
                   "--mcp-config", "--tools"}, "codex": {"-i", "--image"}, "opencode": {"--cors"}}
MAYBE = {"claude": {"--cloud", "-d", "--debug", "--from-pr", "--prompt-suggestions", "--remote-control", "-r", "--resume",
                    "--teleport", "-w", "--worktree"}, "cursor": {"--resume"}}
# For dev wt rename, which starts an agent again. What it leaves out of what the agent was started with, as it picks a session or
# a folder, or goes with the prompt; what it keeps besides the options with a value above; those of an agent that runs
# elsewhere; and what goes on with a session in a folder.
ONCE = {kind: set(words.split()) for kind, words in {
    "claude": "-c --continue -r --resume --fork-session --session-id --from-pr --teleport -w --worktree -n --name",
    "codex": "-C --cd --last --all --include-non-interactive -i --image",
    "agy": "-c --continue --conversation -r --resume -i --prompt-interactive --new-project",
    "opencode": "-c --continue -s --session --fork --prompt",
}.items()}
PLAIN = {kind: set(words.split()) for kind, words in {
    "claude": "--allow-account-switch --allow-dangerously-skip-permissions --ax-screen-reader --bare --brief --chrome --no-chrome "
              "--dangerously-skip-permissions --disable-slash-commands --exclude-dynamic-system-prompt-sections --ide --restricted "
              "--safe-mode --strict-mcp-config --verbose",
    "codex": "--strict-config --oss --approve-for-me --dangerously-bypass-approvals-and-sandbox --yolo "
             "--dangerously-bypass-hook-trust --search --no-alt-screen --no-daemon",
    "agy": "--dangerously-skip-permissions --disable-slash-commands --no-server --remote-control --sandbox",
    "opencode": "--auto --mdns --mini --no-replay --print-logs --pure",
}.items()}
ELSEWHERE = {"--cloud", "--environment", "--env", "--remote", "--remote-agent", "--server"}
# The options whose value is a prompt, which is nobody else's to read.
PROMPTS = {"agy": {"-i", "--prompt-interactive"}, "opencode": {"--prompt"}}
# What gives an agent its first prompt, whatever that begins with.
PROMPTED = {"claude": lambda text: ["--", text], "codex": lambda text: ["--", text],
            "agy": lambda text: [f"--prompt-interactive={text}"], "opencode": lambda text: [f"--prompt={text}"]}
RESUMED = {"claude": lambda session, folder: ["--resume", session],
           "codex": lambda session, folder: ["resume", "-C", folder, session],
           "agy": lambda session, folder: ["--conversation", session],
           "opencode": lambda session, folder: ["-s", session]}
# What tells dev, in an OpenCode it starts, which session is on the screen and what it does.
OPENCODE_PLUGIN = HERE / "opencode/tui.json"
HC_SOCKET = Path(socket_path())
HC_HOME = HC_SOCKET.parent
# What dev's hc server starts with: enough to run, nothing of the shell that started it, whose
# variables would reach every agent. Each agent gets its own pane's environment on top.
HC_KEEP = ("HOME", "USER", "LOGNAME", "SHELL", "PATH", "LANG", "LC_ALL", "TERM")


class HcDown(Exception):
    """dev's hc server is not running."""

    def __init__(self):
        super().__init__("herdr-core, which the agents run in, is gone")


class HcBarred(Fail):
    """This process may not connect to dev's hc server, as in Codex's sandbox."""

    def __init__(self):
        super().__init__("this process may not connect to herdr-core, as in Codex's sandbox: use the tools of the MCP server "
                         "dev-cli, which dev agent mcp is, instead")


class HcRefused(Fail):
    """dev's hc server says that it does not do what it was asked, and why: kind."""

    def __init__(self, method, error):
        self.kind = (error.get("data") or {}).get("kind", "")
        super().__init__(f"hc {method}: {error.get('message')} ({self.kind})")


class HcSilent(Fail):
    """dev's hc server runs and gives no answer."""

    def __init__(self):
        super().__init__("herdr-core, which the agents run in, gives no answer")


def parts_of(kind, args):
    """What an agent is started with, up to a --, [(the names of an option, its words with those of its value)], and no names
    for an argument that is neither."""
    parts, rest = [], list(args)
    while rest:
        word = rest.pop(0)
        name, value, _ = word.partition("=")
        if name == "--":
            break  # What follows is a prompt, whatever it looks like.
        names, words = {name}, [word]
        parts.append((names, words))
        if not name.startswith("-") or name == "-":
            names.clear()
            continue
        if not name.startswith("--"):  # One letter or several, the last with its value, as in -cp or -mo3.
            names.clear()
            for at, letter in enumerate(name[1:], 2):
                names.add(f"-{letter}")
                if any(f"-{letter}" in takes.get(kind, ()) for takes in (VALUED, MANY, MAYBE)):
                    name, value = f"-{letter}", name[at:] or value
                    break
        if value:
            continue
        if rest and (name in VALUED.get(kind, ()) or name in MANY.get(kind, ())):
            words.append(rest.pop(0))
        while rest and not rest[0].startswith("-") and (name in MANY.get(kind, ()) or name in MAYBE.get(kind, ())):
            words.append(rest.pop(0))
            if name in MAYBE.get(kind, ()):
                break
    return parts


def options_of(kind, args):
    """(the options, the first argument that is none and no option's value, "" without one) of what an agent is started with."""
    parts = parts_of(kind, args)
    return set().union(*(names for names, _ in parts)), next((words[0] for names, words in parts if not names), "")


def given_folder(words):
    """The folder of Codex's -C, given as its words."""
    return re.sub("^(--cd=|-C=?)", "", words[-1])


def in_it(args, root):
    """What a codex is started with, with a folder of -C that is in the one it is started in, or beside that in root, a worktree, by a
    relative path, so that dev wt rename can start it again."""
    found, here = [], os.path.realpath(".")
    for names, words in (parts := parts_of("codex", args)):
        if names and names <= {"-C", "--cd"}:
            at = os.path.realpath(given_folder(words))
            if root and f"{at}/".startswith(f"{os.path.realpath(root)}/"):
                words = ["-C", os.path.relpath(at, here)]
        found += words
    return found + args[sum(len(words) for _, words in parts):]


def again(kind, args, session, folder):
    """(What an agent started with args in folder is started with to go on with its session, "" for a new one, the folder for
    that): the same options without a prompt. Fail for an option dev does not know, of which nothing tells what it does then."""
    options, known = [], PLAIN[kind].union(*(takes.get(kind, ()) for takes in (VALUED, MANY, MAYBE))) - ONCE[kind] - ELSEWHERE
    for names, words in parts_of(kind, args):
        if names & {"-C", "--cd"}:  # Codex then works there, not where it is started.
            folder = os.path.join(folder, given_folder(words))
        if names and (names <= known or not session and names <= {"-n", "--name"}):  # A session has its name already.
            options += words
        elif not names <= ONCE[kind]:
            raise Fail(f"it was started with {words[0].partition('=')[0]}, which dev cannot start it with again")
    return [*(RESUMED[kind](session, folder) if session else []), *options], folder


def returns(terminal):
    """What dev wt rename goes by to end the agent in terminal and have the dev in its pane start it again, {pid: that dev's, args:
    the options the agent was started with, notes: the file dev wt rename notes it in}; {} when it cannot."""
    with contextlib.suppress(ValueError):
        said = json.loads(terminal["labels"].get("dev.again", ""))
        if isinstance(said, dict) and {key: type(value) for key, value in said.items()} == {"pid": int, "args": list, "notes": str}:
            return said
    return {}


def by_of(terminal):
    """Which agent started the one in terminal by dev agent start, {id: that one's, call: what it asked for}, {} for none."""
    with contextlib.suppress(ValueError):
        by = json.loads((terminal.get("labels") or {}).get("dev.by", ""))
        if isinstance(by, dict) and isinstance(by.get("id"), str) and isinstance(by.get("call"), str):
            return by
    return {}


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
                            raise HcRefused(method, message["error"])
                        return message["result"]
    except PermissionError:
        raise HcBarred()
    except (TimeoutError, socket.timeout, BlockingIOError):  # The first two are one from Python 3.10 on.
        raise HcSilent()
    except OSError:
        pass
    raise HcDown()


def hc_events(name, every):
    """What herdr-core says of the terminal name as it happens, {type, data, more}, the first a snapshot whose data is the
    terminal as it is, and {} each time nothing was said for so many seconds; until the terminal or herdr-core is gone."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(5)
        conn.connect(str(HC_SOCKET))
        conn.sendall(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "events.subscribe", "params": {"terminal": name}}).encode() + b"\n")
        rest = b""
        while True:
            *lines, rest = rest.split(b"\n")
            for message in map(json.loads, lines):
                if message.get("id") == 1:
                    if not (terminals := (message.get("result") or {}).get("terminals")):
                        return
                    conn.settimeout(every)
                    yield {"type": "snapshot", "data": terminals[0]}
                elif message.get("method") == "event":
                    yield message["params"]
                    if message["params"].get("type") == "removed":
                        return
            try:
                if not (more := conn.recv(1 << 16)):
                    return
                rest += more
            except (TimeoutError, socket.timeout):  # One from Python 3.10 on.
                yield {}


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


def kill_agents(agents):
    """End those of agents, as live_agents has them, that run in hc, for good, also when dev wt rename noted one to start again;
    HcSilent when hc does not say that they ended."""
    for agent in agents:
        if agent["ref"]:
            if (back := returns(agent["terminal"])) and agent["id"] in read_notes(file := Path(back["notes"])).get("agents", {}):
                with held("agents", "dev wt rename"):
                    take_agent(file, agent["id"])
            try:
                hc_call("terminal.kill", terminal=agent["ref"])
            except HcSilent:
                raise
            except (Fail, HcDown):
                pass  # It ended meanwhile.


def name_process(name):
    """Show this process as name in ps and dev wt ls, rather than python3."""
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
    """Append the name each agent, {id, name, ref, kind, worktree, title, by}, has from now on, with its title, to NAMED: every name one had leads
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


def own_process(kind, real, args):
    """What codex or agy is to be started with besides args so that its commands and MCP servers are its own children, and
    its sessions its own. By default all of a user's codex share one background server, which has them all, with the
    environment of the codex that started it; those of agy do when you set that."""
    alone, others = {"codex": ("--no-daemon", {"--remote"}), "agy": ("--no-server", {"--server", "--remote-agent"})}[kind]
    if {alone, *others} & options_of(kind, args)[0]:
        return []
    said = run(real, "--help", check=False, timeout=20)
    return [alone] if alone in said.stdout + said.stderr else []


def without_prompts(kind, args):
    """The options an agent is started with, without the prompt, which is nobody else's to read; and that it is started with its
    list of conversations, which agy has as a command, or on a session in the background, as claude attach is."""
    given = [words[0] for names, words in parts_of(kind, args) if not names][:2]
    return [*(given if kind == "claude" and given[:1] == ["attach"] else [])] + [word for names, said in parts_of(kind, args) if names and not names & PROMPTS.get(kind, set())
            or kind == "agy" and said == ["agentview"] for word in said]


def memory_limit():
    """The most memory an agent may have with all it starts, in bytes: git config dev.agentMemory, 8g say; 0 for no limit."""
    said = git(os.getcwd(), "config", "--type=int", "--get", "dev.agentMemory", check=False)
    limit = int(said.stdout) if said.returncode == 0 else 0
    if said.returncode > 1 or limit < 0 or 0 < limit < 1 << 26:
        raise Fail(f"git config dev.agentMemory is no amount of memory, such as 8g: {said.stderr.strip() or f'{limit} bytes'}")
    return limit


def cmd_agent(kind, args, back=None, new=None):
    """dev __agent <kind> [args]: the agent in an hc terminal, this pane on it; as it is outside a dev
    session, off a terminal, for a headless run, or without herdr-core. When dev wt rename ends the agent, it starts it again
    where the folder is then, with its session.

    back is the entry of common/conversations.py for an agent that was there before, which it then is again: under its id and
    name, with the session the entry has. One that runs still is only shown; Fail when its conversation is open elsewhere.
    new is {id, by, main} of one that dev agent start starts: the id it is to have, by as by_of has it, and the main checkout."""
    real = shutil.which(kind)
    if not real:
        raise Fail(f"{kind} is not installed")
    full = client_session()
    wrap = (sys.stdin.isatty() and sys.stdout.isatty() and hc_binary() and full and is_dev_session(full)
            and not headless(kind, args))
    if not wrap:
        if new:
            raise Fail("dev agent start needs herdr-core, and a session of dev's own")
        if back:
            raise Fail("dev starts it again only in herdr-core, and in a session of its own, on a terminal")
        signals_as_found()
        os.execv(real, [kind, *args])
    name_process(kind)
    if (memory := memory_limit()) and (why := without()):
        print(f"dev: {kind} runs without the limit of git config dev.agentMemory: {why}", file=sys.stderr)
    hc_start()
    env = {k: v for k, v in unmarked().items() if not k.startswith("HC_")}
    # The id tells it from any other for good, also should NAMED get lost and its number be given again.
    own, name, first, notes = (new or {}).get("id") or secrets.token_hex(8), "", "", None
    by = (new or {}).get("by") or back and named().get(back["id"], {}).get("by") or {}
    if back:
        own, name = back["id"], back["ref"]
        first = next((entry["name"] for entry in recorded() if entry.get("id") == own and entry.get("name")), name)
    besides = []
    if kind == "codex" and not back:
        args = in_it(args, run("git", "rev-parse", "--show-toplevel", check=False).stdout.strip())
    if kind in ("codex", "agy"):
        besides = own_process(kind, real, args)
    if kind == "codex":
        from common.conversations import title_with_id  # Which imports this.
        besides += title_with_id(args)
    if kind == "opencode":  # Beside your own settings; one of yours that is named this way stays.
        env.setdefault("OPENCODE_TUI_CONFIG", str(OPENCODE_PLUGIN))
    options = without_prompts(kind, args)
    if back:  # It is started where it works, so the folder dev gave Codex besides is none of its options, and can be renamed.
        options = [word for names, words in parts_of(kind, options) if not names & {"-C", "--cd"} for word in words]

    def start(words):
        """Start the agent with words, under its name when it has one; the lock is held."""
        nonlocal full, name, first, notes
        full = client_session() or full  # dev repo name or dev wt rename can have renamed it while this waited.
        if not same(env.get("PWD", ""), os.getcwd()):
            env["PWD"] = os.getcwd()  # So it can the folder.
        if not name:
            name, first = names_for(kind, full[3:], hc_terminals())
        if kind in RESUMED and not notes:
            at = next((path for one, _, path in dev_sessions() if one == full), "")
            here = [at] if os.path.isdir(at) else [Path.cwd(), *Path.cwd().parents]  # After a dev wt rename that was stopped.
            notes = next(filter(None, map(notes_of, here)), None)
        # As returns has it: ps would not tell all arguments apart on macOS.
        label = {"dev.again": json.dumps({"pid": os.getpid(), "args": options, "notes": str(notes)})} if notes else {}
        if new:
            from common.trust import trusting  # Which imports this.
            words = [*trusting(kind, real, checkout(), new["main"]), *words]
        unit = secrets.token_hex(8)
        refused = HC_HOME / f"refused-{unit}"

        def run_as(name):
            """Whether the agent runs as name now; False when another has that name."""
            try:
                hc_call("terminal.run", argv=in_unit(f"agent-{unit}", [real, *besides, *words], memory, refused), cwd=os.getcwd(),
                        name=name, env=env, no_parent=True, no_notify=True, rm=True, labels={
                            "dev.session": full[3:], "dev.kind": kind, "dev.pane": os.environ.get("TMUX_PANE", ""),
                            "dev.id": own, "dev.first": first, **label, **({"dev.by": json.dumps(by)} if by else {})})
            except HcRefused as error:
                if error.kind != "name_taken":
                    raise
                return runs()
            except HcSilent as error:
                with contextlib.suppress(Fail, HcDown):
                    if runs():  # It answered too late.
                        return True
                raise Fail(f"{error}. Should {kind} run all the same, this shows it in a terminal:\n\n  dev __attach {name}\n")
            return True

        if not run_as(name):
            name = f"dev-{kind}-{own}"  # Its number is taken after all.
            run_as(name)
        record([{"id": own, "name": first, "ref": name, "kind": kind, "worktree": full[3:], **({"by": by} if by else {})}])
        return refused

    def runs():
        """Whether the agent runs; HcSilent or HcDown when herdr-core does not say."""
        return any(terminal["state"] == "live" and terminal["labels"].get("dev.id") == own for terminal in hc_terminals(timeout=5))

    def checkout():
        """The folder of the session's worktree, wherever the agent works."""
        name = client_session() or full
        return next((path for one, _, path in dev_sessions() if one == name and os.path.isdir(path)), "") or run(
            "git", "rev-parse", "--show-toplevel").stdout.strip()

    def noted():
        """The conversation dev wt rename noted for the agent, None without one."""
        return read_notes(notes).get("agents", {}).get(own) if notes else None

    def stopped():
        """Take along what OpenCode was to go on with here after a dev wt rename and does not yet, as that was stopped on the way, and
        the session it is started with by hand."""
        from common.conversations import read
        from common.layouts import agents_in, pending
        given = [words[-1].partition("=")[2] or words[-1] for names, words in parts_of(kind, args) if names & {"-s", "--session"}]
        waits = (pending(checkout(), True) or {}).get("windows", [])
        for session in dict.fromkeys([*given, *(entry["session"] for entry in map(read, agents_in(waits)) if entry.get("kind") == kind)]):
            behind = False
            with contextlib.suppress(Fail):  # One OpenCode does not have, which it says itself.
                behind = away(session)
            try:
                if behind:
                    along(session)
            except Fail as error:
                if session in given:
                    raise
                print(f"dev: {session} is not taken along: {error}", flush=True)
        if file := notes_of(checkout()):
            for own in [own for own, session in read_notes(file).get("agents", {}).items() if session in given]:
                with held("agents"):
                    take_agent(file, own)  # This goes on with it.

    def away(session):
        """Whether the agent would go on with the session in the folder the worktree had before a dev wt rename."""
        from common.conversations import left_behind
        return bool(session) and kind == "opencode" and bool(left_behind(kind, session, checkout()))

    def along(session):
        """Have the session go on where the worktree is now, which can take minutes: so not under the lock all agents start by,
        but one of its own."""
        from common.conversations import open_in, take_along, transferred
        with held(f"conversation-{session}", "another dev that has the same conversation go on in the worktree's folder"):
            if where := open_in(kind, session, own):
                raise Fail(f"its conversation is open in {where}")
            transferred(session)
            take_along(kind, session, checkout())

    def ended_by_itself():
        """Whether the agent is known to have ended without dev ending it: then what a dev wt rename that was killed noted of it is not
        to start it again."""
        from common.conversations import read
        return (read(own).get("ended") or {}).get("reason") == "exited"

    def started():
        """Start the agent; None for one of before that runs still, and False when its session has to be taken along first."""
        nonlocal args, notes, options
        if not back:
            return start(args)
        from common.conversations import open_in, read, write
        if runs():
            again_ = next((returns(terminal) for terminal in hc_agents() if terminal["name"] == name), {})
            options = again_.get("args", read(own).get("args"))  # What it runs with, and not what it is shown with.
            if again_ and not run("ps", "-o", "pid=", "-p", str(again_["pid"]), check=False).stdout.strip():
                # So that dev wt rename has this pane start it again.
                args, notes = again_["args"], Path(again_["notes"])
                hc_call("terminal.label", terminal=name, labels={"dev.again": json.dumps({**again_, "pid": os.getpid()})})
            return None
        if back["session"] and (where := open_in(kind, back["session"], own)):
            raise Fail(f"its conversation is open in {where}")
        if away(back["session"]):
            return False
        refused = start(args)
        if notes:
            take_agent(notes, own)  # That of a dev wt rename that went down with the agent, and which this start has done.
        args = options  # Of which dev wt rename starts it again.
        write({**back, "ref": name, "worktree": full[3:], "folder": os.getcwd(), "args": options, "ended": None,
               "turn": 0, "why": "list" if back["session"] is None else ""})  # Which holds until it shows itself.
        return refused

    def show(refused):
        """Put the pane on the agent until it ends."""
        try:
            attach(name, kind, options)
        except HcSilent:
            if noted() is None:
                raise
        if refused and refused.exists():
            said = "; ".join(dict.fromkeys(filter(None, refused.read_text(errors="replace").splitlines())))
            refused.unlink()
            raise Fail(f"{kind} was not started, as systemd did not put it under the limit that git config dev.agentMemory sets: "
                       f"{said or 'its unit was made, but it was not moved there'}")

    if kind == "opencode" and not back:
        stopped()
    while True:
        with starting("another agent to start"):  # Until it runs, so that no other takes its names.
            refused = started()
        if refused is not False:
            break
        along(back["session"])
    show(refused)
    from common.conversations import open_in, read, write
    while (session := noted()) is not None:
        if ended_by_itself():
            with starting("dev wt rename"):
                take_agent(notes, own)
            return
        by_hand, ours = shlex.join([kind, *(RESUMED[kind](session, ".") if session else [])]), False
        try:
            with contextlib.suppress(Fail):  # In the pane's folder as it is, which has no name for certain until dev wt rename is done.
                by_hand = shlex.join([kind, *again(kind, args, session, ".")[0]])
            while True:
                with starting("dev wt rename"):
                    ours, folder = True, os.getcwd()  # Where that is by now, whatever it was called.
                    more, _ = again(kind, args, session, folder)
                    by_hand = f"cd {shlex.quote(folder)} && {shlex.join([kind, *more])}"
                    if noted() is None:
                        return  # dev wt close ended it.
                    if runs():  # Only the pane left it.
                        take_agent(notes, own)
                        return print(f"dev: {name} was to end for dev wt rename; once it has, this goes on with it:\n\n  {by_hand}\n", file=sys.stderr)
                    if not away(session):
                        if session:
                            # Another can have had it open beside this one, which its own lock hid; that is free soon after the end.
                            until = time.monotonic() + 3
                            while (where := open_in(kind, session, own)) and time.monotonic() < until:
                                time.sleep(0.2)
                            if where:
                                raise Fail(f"its conversation is open in {where}")
                        take_agent(notes, own)
                        refused, begun = start(more), time.monotonic()
                        if entry := read(own):  # So that no other starts with the conversation before this one shows it.
                            write({**entry, "session": session, "why": "", "ended": None, "turn": 0, "folder": folder, "worktree": full[3:]})
                        break
                along(session)
            show(refused)
        except (Fail, HcDown, OSError, KeyboardInterrupt) as error:
            left = False
            with contextlib.suppress(Fail):
                left = away(session)  # Then dev wt open <branch> offers it.
            if ours and not left:  # The lock was had, so no dev wt rename that goes on waits for it.
                with starting("another agent to start"):
                    take_agent(notes, own)
            why = "you stopped it" if isinstance(error, KeyboardInterrupt) else str(error) or type(error).__name__
            raise Fail(f"{kind} was not started again after dev wt rename: {why}; by hand, unless "
                       f"dev wt ls -l has it running:\n\n  {by_hand}\n")
        if time.monotonic() - begun < SOON:
            print(f"dev: {kind} ended soon after dev wt rename had started it again; by hand:\n\n  {by_hand}\n", file=sys.stderr)


@contextlib.contextmanager
def starting(waiting):
    """The lock on the names agents have, held for the with block; better an agent without the lock than none."""
    with contextlib.ExitStack() as locked:
        with contextlib.suppress(OSError):
            locked.enter_context(held("agents", waiting))
        yield


def attach(name, kind=None, options=None):
    """Put this terminal on the agent name until it ends, and keep the file on its conversation meanwhile; again after hc
    restarts, which ends every attachment but not the agents. options are those it was started with, where they are known."""
    if not hc_binary():
        raise Fail("herdr-core, which shows it, is not found: neither beside dev nor on PATH")
    name_process(kind or (name.split("-")[1] if "-" in name else name))
    tries, shown = 3, kind or (name.split("-")[1] if "-" in name else name)
    with window_named(shown):
        put_on(name, options, tries)


@contextlib.contextmanager
def window_named(kind):
    """Have tmux, where it names the window by what runs there, call it by the agent's kind during the with block, and not by
    this process, python3. It goes on naming the window, so this is no name that you gave it."""
    pane = os.environ.get("TMUX") and os.environ.get("TMUX_PANE")
    if not pane:
        yield
        return
    form = "automatic-rename-format"
    shows = tmux("show-options", "-wqv", "-t", pane, form, check=False).stdout.rstrip("\n") or \
        tmux("show-options", "-gwqv", form, check=False).stdout.rstrip("\n")
    if shows and "@dev_agent" not in shows:  # Only as long as this process is there, which can be killed.
        tmux("set-option", "-w", "-t", pane, form,
             "#{?#{&&:#{!=:#{@dev_agent},},#{m:*ython*,#{pane_current_command}}},#{@dev_agent}," + shows + "}", check=False)
    tmux("set-option", "-p", "-t", pane, "@dev_agent", kind, check=False)
    try:
        yield
    finally:
        tmux("set-option", "-pu", "-t", pane, "@dev_agent", check=False)


def put_on(name, options, tries):
    """What attach does, with so many tries should this terminal not come on the agent at all."""
    from common.conversations import followed
    while True:
        try:
            core = hc_call("server.status")["pid"]
        except HcDown:
            return
        with followed(name, options) as until_written:
            begun = time.monotonic()
            code = subprocess.call([hc_binary(), "attach", name], env=hc_env(os.environ))
            try:
                terminal = hc_call("terminal.get", terminal=name)
            except (Fail, HcDown):
                return until_written()  # It ended, and hc removed it; or hc is gone.
            if terminal.get("state") != "live":
                return until_written()
        try:
            restarted = hc_call("server.status")["pid"] != core
        except HcDown:
            return
        if not restarted and code > 0 and time.monotonic() - begun < SOON and tries:  # It was not shown at all.
            tries -= 1
            time.sleep(1)
        elif not restarted:
            print(f"dev: {name} runs on; dev __attach {name} puts a pane back on it", file=sys.stderr)
            return
