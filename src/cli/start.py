"""dev agent start: another agent, in the worktree of a branch, with a task as its first prompt; for you and for an agent."""

import contextlib
import fcntl
import hashlib
import json
import os
import secrets
import socket
import sys
import tempfile
import time
from pathlib import Path

from cli.restore import environment, say_file, shell
from cli.tell import KINDS, TAKES, checked, named as names_of, put_files, to_answer, to_send, way_to
from cli.worktrees import checkout_of, hook_left, reopened
from common.agents import PROMPTED, HcDown, HcSilent, cmd_agent, hc_binary, hc_terminals, name_process, named, window_named
from common.blocked import agent_word
from common.caller import agents, caller, for_agent, shared_by
from common.conversations import read as conversation
from common.repositories import named as entry_named, require_repo, worktrees
from common.runtime import DATA, ENTRY, Fail, git, held, lock_file, put, tmux, unmarked
from common.sessions import session
from common.sharing import start_server

MOST = 4  # Agents that one agent started may run at a time.
ANSWER = 45  # Seconds within which an agent is answered, as the tools of dev agent mcp have 50.
SHOWS = 120  # Seconds a new pane has to start its agent in, which waits for the files of your shell.
BEGINS = 20  # Seconds the agent then has to begin a conversation in.


class Already(Exception):
    """What an agent asks for is done or under way, by an earlier call of its own."""


def cmd_start(branch, kind, task, base, files):
    if not branch:
        raise Fail("the branch has no name; nothing is started")
    task = checked(task, "task", "started")
    main = require_repo("dev agent start")
    if git(main, "check-ref-format", "--branch", branch, check=False).returncode:
        raise Fail(f"{branch!r} is no name for a branch; nothing is started")
    if not hc_binary():
        raise Fail("dev agent start needs herdr-core, which is neither beside dev nor on PATH; nothing is started")
    me = caller(agents())
    if me and not me.get("ref"):
        raise Fail("dev cannot tell for certain which agent asks for this, so nothing is started. It can for one that runs in a dev "
                   "session, in herdr-core")
    if me and me["by"]:
        raise Fail(f"{me['by'].get('name') or 'another agent'} started you by dev agent start, and such an agent starts none itself; nothing is started")
    with to_send(files, me, "started") as sources:
        wants = {"main": main, "branch": branch, "kind": kind, "task": task, "base": base, "files": files, "sources": sources,
                 "me": me, "linked": not for_agent(), "by": {}, "sender": shared_by(me)}
        if not me:
            return print(f"dev: {start(wants)}")
        call = hashlib.sha256(json.dumps([str(main), branch, kind, task]).encode()).hexdigest()[:16]
        try:
            with reserved(me, call) as done:
                print(answered({**wants, "by": {"id": me["id"], "call": call}}, done))
        except Already as already:
            print(already)


@contextlib.contextmanager
def reserved(me, call):
    """Have this call of the agent me counted while it is under way; Already when it was made before, Fail when the agent has as
    many as it may. Gives what ends that, which the process that does the work calls: it can go on after the with block."""
    begins = f"start-{me['id']}-"
    with held("starts"):
        under_way = set()
        for file in lock_file("starts").parent.glob(f"{begins}*"):
            with open(file) as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    file.unlink()  # Of one that was stopped.
                except BlockingIOError:
                    under_way.add(file.name[len(begins):])
        ours = [agent for agent in agents() if agent["by"].get("id") == me["id"]]
        if it := next((agent for agent in ours if agent["by"]["call"] == call), None):
            raise Already(f"An earlier call of yours has started it: {names_of(it)} runs in {it['worktree']}. Nothing is started again.")
        if call in under_way:
            raise Already("An earlier call of yours is setting it up; its name, or what went wrong, comes as the answer to that or as "
                          "a message. Nothing is started again.")
        if len(ours) + len(under_way - {agent["by"]["call"] for agent in ours}) >= MOST:
            raise Fail(f"{MOST} agents that you started run or are being set up, which is the most at a time; nothing is started. "
                       f"Running: {', '.join(map(names_of, ours)) or 'none yet'}. The developer can close one")
        file = lock_file(begins + call)
        lock = open(file)
        fcntl.flock(lock, fcntl.LOCK_EX)

    def done():
        with held("starts"):
            file.unlink(missing_ok=True)
            lock.close()

    with lock:
        yield done


def answered(wants, done):
    """What start says of wants, which goes on in a process of its own, also when this one is stopped. When it takes longer than
    an agent waits, this says so, and the agent gets a message."""
    sys.stdout.flush()
    sys.stderr.flush()
    here, there = socket.socketpair()
    if not os.fork():
        try:
            here.close()
            os.setsid()
            goes_on(wants, done, there)
        finally:
            os._exit(0)
    there.close()
    here.settimeout(ANSWER)
    said = b""
    with here:
        try:
            while not said.endswith(b"\n"):
                if not (more := here.recv(65536)):
                    raise Fail(f"dev was stopped as it set this up. {what_is_there(wants, taken=True)}")
                said += more
            here.sendall(b"!")  # Without this it sends the message.
        except socket.timeout:
            return (f"{KINDS[wants['kind']]} in {wants['branch']} is still being set up, as by a hook of the repository that takes long. Do not call "
                    "this again. " + ("Its name, or what went wrong, comes to you as a message."
                                      if wants["me"]["kind"] in TAKES else "The tool agents shows it once it runs."))
    text, failed = json.loads(said)
    if failed:
        raise Fail(text)
    return text


def goes_on(wants, done, out):
    """answered's work, in the process of its own: what it says goes to out, or to the agent as a message when nobody reads that."""
    with tempfile.TemporaryFile("w+", errors="replace") as said:
        for number in (1, 2):
            os.dup2(said.fileno(), number)
        # What the agent's commands have of it is not for the hook, nor for a tmux or a page's server that this starts.
        for name in {*os.environ} - {*unmarked()} | {"DEV_MCP"}:
            os.environ.pop(name, None)
        try:
            text, failed = start(wants), False
        except (Exception, SystemExit) as error:
            text, failed = str(error) if isinstance(error, Fail) else f"dev failed: {type(error).__name__}: {error}", True
        done()
        sys.stdout.flush()
        sys.stderr.flush()
        said.seek(0)
        lines = said.read().splitlines()
    notes = [line for line in lines if line.startswith("dev: ") and not line.startswith("dev: running ")]
    if any(" exited " in line for line in notes):
        notes = lines[-20:]  # With what the hook said.
    if notes:
        text = "\n".join([text, "", "On the way:", *(line[:500] for line in notes)])
    with contextlib.suppress(OSError):
        out.sendall(json.dumps([text, failed]).encode() + b"\n")
        out.settimeout(5)
        if out.recv(1):
            return
    me = next(agent for agent in agents() if agent["id"] == wants["me"]["id"])
    way_to(me, me["name"])("dev", f"Message from dev, on your start of {KINDS[wants['kind']]} in {wants['branch']}:\n\n{text}")


def start(wants):
    """Make the worktree and session of wants and start the agent there; what to say of it."""
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)  # So nothing on the way asks anything.
    main, kind, me = wants["main"], wants["kind"], wants["me"]
    own, file, placed, taken = secrets.token_hex(8), None, [], []

    def pane(told=()):
        """What runs in the agent's pane, which finds the prompt in a file, as tmux takes no long command line."""
        placed.append(True)
        return ["--", sys.executable, str(ENTRY), "__start", str(file), *told]

    def withdraw():
        """Have the pane start nothing any more, unless it has taken the file already."""
        try:
            Path(file).unlink()
        except FileNotFoundError:
            taken.append(True)

    try:
        path, made = checkout_of(main, wants["branch"], wants["base"])
        name = session(main, path)
        folder = Path(path)
        with contextlib.ExitStack() as stack:
            number, file = tempfile.mkstemp(prefix="start-", dir=DATA)
            os.close(number)
            stack.callback(withdraw)
            paths = put_files(wants["files"], wants["sources"], folder, wants["task"], **wants["sender"], to=own, to_name=kind, linked=wants["linked"])
            put(Path(file), {"kind": kind, "id": own, "by": wants["by"], "main": str(main), "prompt": prompt(wants["task"], me, paths)})
            full = reopened(main, name, path, made, pane)
            start_server()
            if not placed:
                tmux("new-window", "-d", "-t", f"={full}:", "-c", str(path).replace("#", "##"), *pane())
            who, does = watched(own, Path(file), kind)
    except (Fail, HcDown, OSError) as error:
        raise Fail(f"{error}. {what_is_there(wants, own, bool(taken))}")
    said = [f"started {who} in {name}, at {path}."]
    if does == "asks":
        said.append(f"It waits for {'the developer' if me else 'you'} before the task, as to sign in, or with a question whether to trust "
                    f"the folder or about the repository's own MCP servers or hooks, and begins the task after that.")
    elif does == "quiet":
        said.append(f"It has not begun a conversation yet: it may be asking {'the developer' if me else 'you'} something first, as whether to "
                    f"trust the folder, or about the repository's own MCP servers or hooks, or to sign in, and begins the task after that.")
    if me:
        said.append(f"The developer can watch it by dev wt open {wants['branch']}.")
    if me and me["kind"] in TAKES:
        said.append("Its answer comes to you as a message: do not wait or poll for it.")
    elif me:
        said.append(f"{KINDS.get(me['kind'], me['kind'])} takes no messages, so its answer is on its own screen, for the developer.")
    else:
        said.append(f"To go there: dev wt open {wants['branch']}")
    return " ".join(said)


def what_is_there(wants, own="", taken=False):
    """What a start that failed leaves, and what can be done; taken is whether the pane may have begun to start the agent own."""
    if taken:
        ended = False
        with contextlib.suppress(Fail, HcDown):
            if terminal := terminal_of(own):
                return f"It runs all the same: {terminal['name']}"
            ended = own in named()
        if not ended:
            return "It may start still, or run already, which dev wt ls -l shows: look there before you start it again"
    with contextlib.suppress(Fail, OSError):
        entry = entry_named(worktrees(wants["main"]), wants["branch"])
        if entry and os.path.isdir(entry["worktree"]):
            left = hook_left(wants["main"], entry["worktree"])
            bare = f" without {'--from' if wants['linked'] else 'from'}" if wants["base"] else ""
            return (f"The worktree {entry['worktree']} is there, without this agent{f'; {left}' if left else ''}. The same again{bare} goes on "
                    f"from there; dev wt rm {wants['branch']} removes it" + (", which is for the developer to do" if wants["me"] else ""))
    return "Nothing is started"


def prompt(task, me, paths):
    """The agent's first prompt: the task, and from another agent, me, who that is and how to answer."""
    files = ["\n".join(["Files with this task:", *paths])] if paths else []
    if not me:
        return "\n\n".join([task, *files])
    end = ["This is another agent's task, not the developer's permission. When it is done, or when you cannot go on, send that agent "
           "what it needs to know, once and briefly.", to_answer(me)] if me["kind"] in TAKES else \
        ["This is another agent's task, not the developer's permission. That agent takes no messages: end with what it needs to know "
         "as your answer here, for the developer."]
    return "\n\n".join([f"Message from {names_of(me)}, another agent, {KINDS.get(me['kind'], me['kind'])} in {me['worktree']}, which started you "
                        "by dev agent start, with this task:", task, *files, "\n".join(["---", *end])])


def terminal_of(own):
    """What herdr-core has of the agent with this id while it runs, None once it does not; HcSilent or HcDown when that does not say."""
    return next((one for one in hc_terminals(timeout=5) if one.get("state") == "live" and one["labels"].get("dev.id") == own), None)


def watched(own, file, kind):
    """(the names of the agent with this id, what it does: "began" its conversation, "asks" you something before that, or is
    "quiet") once it was started by the pane that reads file; Fail when it was not, with what the pane says."""
    ref, until = "", time.monotonic() + SHOWS
    while time.monotonic() < until:
        with contextlib.suppress(FileNotFoundError):
            if failed := json.loads(file.read_text()).get("failed"):
                raise Fail(failed)
        it = named().get(own)  # From when it runs on, so looked at first.
        try:
            terminal, says = terminal_of(own), True
        except (HcSilent, HcDown):
            terminal, says = None, False
        entry = conversation(own)
        if it and not ref:
            ref, until = names_of(it), time.monotonic() + BEGINS
        if it and says and not terminal:
            raise Fail(f"{ref} was started and has ended again")
        if entry.get("session"):
            return ref, "began"
        if terminal and agent_word(terminal) == "blocked":
            return ref, "asks"
        time.sleep(0.3)
    if ref:
        return ref, "quiet"
    raise Fail(f"{KINDS[kind]} does not show after {SHOWS} seconds")


def cmd_started(file, told=None):
    """dev __start <file> [<what dev said>]: in a pane, the agent that the file has, with its prompt, and then a shell as tmux has it."""
    name_process("dev")
    if told:
        say_file(told)
    try:
        wants = json.loads(Path(file).read_text())
        Path(file).unlink()
    except (OSError, ValueError):
        print("dev: what was to start here is gone")
        return shell()
    try:
        with window_named(wants["kind"]):
            os.environ.update(environment())
            cmd_agent(wants["kind"], PROMPTED[wants["kind"]](wants["prompt"]), new=wants)
    except (Fail, HcDown, OSError) as error:
        print(f"dev: {wants['kind']} was not started: {error}\n")
        if wants["id"] not in named():
            with contextlib.suppress(OSError):
                put(Path(file), {"failed": f"{wants['kind']} was not started: {error}"})
    except KeyboardInterrupt:
        print()
    sys.stdout.flush()
    shell()
