"""The command line of dev: a few words of its own, the groups wt, repo, agent and web with their commands, and the words dev
itself calls. Each command is a function here that gives a parser its arguments and returns what runs them; its docstring is the
command's help. Help, errors and completion all go by COMMANDS."""

import argparse
import difflib
import inspect
import os
import shlex
import signal
import sys
import textwrap
from pathlib import Path

from common.repositories import dev_worktrees, label, main_checkout, typed
from common.runtime import HERE, Fail, git, run, same, version
from common.sessions import dev_sessions, managed_sessions


def wt_open(parser):
    """Find the branch's worktree, or create it at $XDG_DATA_HOME/dev-cli/worktrees/<repo>/<name>, then switch to its tmux session,
    "<key> <repo>/<name>": the key is d and the first of 0-9, a-z, A-Z that makes one no other session's name starts with, so
    tmux switch -t <key> reaches it. <name> is the branch as a C identifier: feat/my-fix is feat_my_fix.

    A new worktree is locked, gets a .dev/ folder, restored from the archive when there is one, and runs
    $XDG_CONFIG_HOME/dev-cli/hooks/<repo>. Submodules are left to fetch by hand. A new branch starts from --from <ref>, else, on a
    terminal, the base picked with fzf: the default (dev repo base), each remote's default branch, the main checkout's branch,
    then any branch or tag as you type; a remote's branch is fetched first. The base is recorded with the branch, which
    dev wt ls and dev wt rm measure against it.

    When the session had more open as it ended, by a reboot or dev wt close say, dev shows that and asks whether to bring it
    back: windows, panes, and Claude Code, Codex, Antigravity and OpenCode with their conversations. Other programs are only
    shown.

    Outside a repository <branch> is <repo>/<name> or <repo>: an open session first, else a worktree of a named repository."""
    parser.add_argument("branch")
    parser.add_argument("--from", dest="base", metavar="REF", help="start a new branch from REF")

    def run(args):
        from cli.worktrees import cmd_open
        return cmd_open(args.branch, args.base)
    return run


def wt_ls(parser):
    """This repository's worktrees as a table: key, branch, age and state, with what runs in a busy session. Outside a repository,
    the open sessions."""
    parser.add_argument("-l", dest="long", action="store_true",
                        help="also give disk usage, and list what each busy session runs: window.pane and command line")
    parser.add_argument("-a", dest="everything", action="store_true", help="every repository dev has named, this one first")

    def run(args):
        from cli.ls import cmd_ls
        return cmd_ls(args.long, args.everything)
    return run


def wt_close(parser):
    """End the worktree's tmux session and keep the worktree; dev wt open <branch> opens it again and brings back what it had open.
    Refused while something runs there, unless -f. For you, not for an agent."""
    parser.add_argument("branch", nargs="?", help="in a repository the branch, outside it the session name; without it, the session "
                        "dev runs in")
    parser.add_argument("-f", dest="force", action="store_true", help="end it even while something runs there")

    def run(args):
        from cli.remove import cmd_close
        return cmd_close(args.branch, args.force)
    return run


def wt_rename(parser):
    """Rename a worktree's folder, tmux session and local branch together. Uncommitted changes, .dev/ and the archive come along,
    terminals stay attached and the key stays. Idle Claude Code, Codex and OpenCode agents end and start again in their panes with
    their conversations, which dev asks about first. Refused, with nothing changed, for what would not come along. For you, not for
    an agent."""
    parser.usage = "%(prog)s [-h] [--yes] [<old>] <new>"
    parser.add_argument("names", nargs="+", metavar="name", help="the branch as it is, by default that of the session dev runs in, and "
                        "as it is to be called")
    parser.add_argument("--yes", action="store_true", help="end the agents and start them again without asking")

    def run(args):
        if len(args.names) > 2:
            parser.error("takes one name or two")
        from cli.rename import cmd_rename
        return cmd_rename(args.names, args.yes)
    return run


def wt_rm(parser):
    """Archive .dev/ to $XDG_DATA_HOME/dev-cli/archive/<repo>/<name>/<time>/, with a copy of the claude, codex, grok, agy and
    opencode sessions run in the worktree in its sessions/ and the commands that resume them in sessions/index.txt, then remove the
    worktree, its session and, when merged, its branch. For you, not for an agent."""
    parser.add_argument("branch", nargs="?", help="without it, pick one with fzf")
    parser.add_argument("-D", dest="delete", action="store_true", help="delete the branch even if not merged")
    parser.add_argument("--keep-tmp", action="store_true", help="archive .dev/tmp/ too")

    def run(args):
        from cli.remove import cmd_rm
        return cmd_rm(args.branch, args.delete, args.keep_tmp)
    return run


def repo_init(parser):
    """Record the default base of new branches, git config dev.base: <ref>, else origin/HEAD, else the main checkout's branch; with it
    set and no <ref>, print it. Outside a repository, git init one first, on main."""
    parser.add_argument("ref", nargs="?", help="a branch, a remote's branch, a tag or a commit")

    def run(args):
        from cli.branches import cmd_init
        return cmd_init(args.ref)
    return run


def repo_base(parser):
    """Print what new branches of this repository start from by default, or record <ref> as that, git config dev.base. Without <ref>
    nothing is written or fetched."""
    parser.add_argument("ref", nargs="?", help="a branch, a remote's branch, a tag or a commit")

    def run(args):
        from cli.branches import cmd_base
        return cmd_base(args.ref)
    return run


def repo_name(parser):
    """Print this repository's name, or set it, git config dev.name, so that worktrees, archive and sessions of two checkouts with the
    same folder name stay apart. Setting it is refused while this checkout has worktrees dev made; without <name> nothing is written."""
    parser.add_argument("name", nargs="?")

    def run(args):
        from cli.worktrees import cmd_name
        return cmd_name(args.name)
    return run


def agent_ls(parser):
    """The running agents dev started in herdr-core, on this machine: worktree, name, the dev-<kind>-<n> that is always one agent's
    alone, state, and what its session is about. dev agent tell takes each name; Antigravity takes no messages. dev wt ls also shows
    agents that run outside herdr-core."""
    def run(args):
        from cli.ls import cmd_agents
        return cmd_agents()
    return run


def agent_start(parser):
    """Start an agent with the task as its first prompt, in a pane of the branch's session, which is made with its worktree as by
    dev wt open <branch>; no terminal goes there, and dev asks nothing. In a session that is open it gets a window of its own.

    It is your yes to whether the agent is to trust that worktree's folder, and to nothing else it asks.

    An agent can run this too: the new one is told who started it, and answers with dev agent tell. It can have four running, and
    one that an agent started can start none."""
    parser.add_argument("branch")
    parser.add_argument("task", help="its first prompt; after --, one that begins with -")
    parser.add_argument("--agent", required=True, choices=("claude", "codex", "agy", "opencode"))
    parser.add_argument("--from", dest="base", metavar="REF", help="start a new branch from REF")
    parser.add_argument("--file", dest="files", action="append", default=[], type=Path, metavar="PATH",
                        help="a file to copy into the worktree, its path given with the task; repeatable")

    def run(args):
        from cli.start import cmd_start
        return cmd_start(args.branch, args.agent, args.task, args.base, args.files)
    return run


def agent_tell(parser):
    """Send a message to a Claude Code, a Codex or an OpenCode that dev runs, with who sent it: the agent dev runs under, else you.
    When the agent cannot take it, nothing is sent. dev agent ls lists the agents."""
    parser.add_argument("agent", help="a name the agent has or had, or whole words of it that fit a single agent; dev-<kind>-<n> is "
                        "always one agent's alone; a kind alone, codex, is the one in this worktree")
    parser.add_argument("message")
    parser.add_argument("--file", dest="files", action="append", default=[], type=Path, metavar="PATH",
                        help="a file to copy into the agent's worktree, its path given in the message; repeatable")

    def run(args):
        end_by_signals()
        from cli.tell import cmd_tell
        return cmd_tell(args.agent, args.message, args.files)
    return run


def agent_mcp(parser):
    """Serve MCP on standard input and output, for an agent to start: the tools agents, tell, start and share, which also work where a
    sandbox keeps the agent's own commands from the other agents, as Codex's does."""
    def run(args):
        from cli.mcp import cmd_mcp
        return cmd_mcp()
    return run


def web_url(parser):
    """Print the link of the page of the worktree, or of the session you work in, where files go both ways."""
    def run(args):
        from cli.share import cmd_url
        return cmd_url()
    return run


def web_share(parser):
    """Copy a file into this worktree's .dev/share/ as YYYYmmdd-HHMMSS-<name>, add a line to .dev/share/log.jsonl and print the file's
    link on the worktree's page. It is from the agent dev runs under, claude, codex, agy, cursor, opencode or grok, with its
    session id and tmux window.pane, else from you, me in the log; --from and --session say otherwise."""
    parser.usage = "%(prog)s [-h] [-m NOTE] [--from SENDER] [--session ID] <file>\n       %(prog)s --curl"
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("-m", dest="note", default="", help="a note shown with the file")
    parser.add_argument("--from", dest="sender", help="the sender; default: the agent dev runs under, else me")
    parser.add_argument("--session", metavar="ID", help="the sender's session; default: the agent's session id, else its pid")
    parser.add_argument("--curl", action="store_true", help="print a curl command that sends FILE to the page from another machine")

    def run(args):
        if args.curl and args.file:
            parser.error("--curl takes no file: it prints a command that sends one")
        if not args.curl and not args.file:
            parser.error("needs a file; dev web url prints the page's link")
        end_by_signals()
        from cli.share import cmd_curl, cmd_share
        return cmd_curl() if args.curl else cmd_share(args.file, args.note, args.sender, args.session)
    return run


def web_password(parser):
    """Set the password the pages in the browser ask for, typed twice, or read from standard input when that is no terminal. The same
    one again changes nothing; another signs every browser out and forgets the approved devices. Until one is set the pages are
    closed."""
    parser.add_argument("--off", action="store_true",
                        help="open the pages without a password: anyone who can reach the port then reads and sends files and has a "
                             "terminal as you. Also forgets the approved devices")

    def run(args):
        from cli.login import cmd_password
        return cmd_password(args.off)
    return run


def web_devices(parser):
    """List the devices approved when signing in over Tailscale, which are not asked for the password again. forget takes one back, by
    its name or id, and ends its terminals."""
    parser.usage = "%(prog)s [-h] [forget <device>]"
    parser.add_argument("forget", nargs="?", choices=["forget"])
    parser.add_argument("device", nargs="?")

    def run(args):
        if args.forget and args.device is None:
            parser.error("forget needs a device, by its name or id; dev web devices lists them")
        from cli.login import cmd_devices, cmd_forget
        return cmd_forget(args.device) if args.forget else cmd_devices()
    return run


def update(parser):
    """Install dev's latest release, unless one is pinned. What runs goes on: the server of the pages moves to the new release once no
    request is open, and herdr-core's server, with the agents in it, stays as it is."""
    def run(args):  # The dev-install beside this dev does it.
        install = HERE / "dev-install"
        if not install.is_file():
            raise Fail(f"{install} is missing")
        os.execv(sys.executable, [sys.executable, str(install), "--update"])
    return run


# {group: (what it is about, {command: (what follows it, what it does in a line, its function)})}
COMMANDS = {
    "wt": ("Worktrees, each with a branch, a tmux session and a .dev/ folder", {
        "open": ("<branch>", "Open a branch's worktree, made if need be", wt_open),
        "ls": ("[-a] [-l]", "List worktrees and their state, as a table", wt_ls),
        "close": ("[<branch>]", "End the session and keep the worktree", wt_close),
        "rename": ("[<old>] <new>", "Rename folder, session and branch together", wt_rename),
        "rm": ("[<branch>]", "Archive .dev/ and remove the worktree", wt_rm)}),
    "repo": ("This repository's settings", {
        "init": ("[<ref>]", "Record the base, or make a repository", repo_init),
        "base": ("[<ref>]", "Print or set what new branches start from", repo_base),
        "name": ("[<name>]", "Print or set the repository's name in dev", repo_name)}),
    "agent": ("Coding agents", {
        "ls": ("", "List the running agents", agent_ls),
        "start": ("<branch> --agent <kind> <task>", "Start one with a task", agent_start),
        "tell": ("<agent> <message>", "Send one a message", agent_tell),
        "mcp": ("", "Serve MCP, for an agent to start", agent_mcp)}),
    "web": ("The pages in the browser", {
        "url": ("", "Print the link of this worktree's page", web_url),
        "share": ("<file>", "Put a file there and print its link", web_share),
        "password": ("[--off]", "Set the password, or go without one", web_password),
        "devices": ("[forget <device>]", "List or forget the approved devices", web_devices)}),
}
# What to use for a word that is no command: of its own, or by the words after it.
INSTEAD = {
    "open": "dev wt open <branch>", "ls": "dev wt ls", "rm": "dev wt rm", "rename": "dev wt rename", "close": "dev wt close",
    "init": "dev repo init", "base": "dev repo base", "name": "dev repo name",
    "tell": "dev agent tell", "start": "dev agent start", "mcp": "dev agent mcp",
    "url": "dev web url", "password": "dev web password", "devices": "dev web devices",
    "share": lambda rest: "dev web share --curl" if "--curl" in rest else "dev web share <file>" if rest else "dev web url",
    "login": lambda rest: "dev web password --off" if "--off" in rest else "dev web devices" if "--devices" in rest else
    "dev web devices forget <device>" if any(word.startswith("--forget") for word in rest) else "dev web password",
    "--from": "dev wt open <branch> --from <ref>", "worktree": "dev wt", "help": "dev --help", "version": "dev --version"}


def lines_of(group):
    """A line for each command of the group, for its help and dev's, or two where the command leaves no room."""
    said = []
    for name, (after, does, _) in COMMANDS[group][1].items():
        call = f"dev {group} {name} {after}".rstrip()
        said += [f"  {call:<36}{does}"] if len(call) < 36 else [f"  {call}", f"{'':38}{does}"]
    return said


def index():
    """dev --help."""
    return "\n".join([
        "A git worktree, a tmux session and a .dev/ folder per branch, for you and your",
        "coding agents.", "",
        f"  {'dev':<36}Pick one of this repository's worktrees", f"  {'dev -a':<36}Go to any repository's worktree or agent",
        f"  {'dev update':<36}Install dev's latest release",
        f"  {'dev --version':<36}Print the release's tag",
        *(line for group, (about, _) in COMMANDS.items() for line in ("", f"{about}:", *lines_of(group))), "",
        "dev <group> <command> --help says all of a command. Outside a repository dev",
        "picks among the open sessions."])


def wrong(said):
    """End for a command line that says nothing dev can do."""
    print(f"dev: {said}", file=sys.stderr)
    sys.exit(2)


def no_command(word, rest=(), branch=False):
    """End for a first word that is no command, which does nothing but say what to use; branch for one that came after --."""
    says = shlex.quote(word) if word.isprintable() else repr(word)
    if not branch and (use := INSTEAD.get(word)):
        wrong(f"there is no command {says}. Use {use if isinstance(use, str) else use(rest)}")
    near = difflib.get_close_matches(word, [*COMMANDS, "update"], 1, 0.6)
    opens = not run("git", "check-ref-format", f"refs/heads/{word}", check=False).returncode and not word.startswith("-")
    wrong(" ".join([f"there is no command {says}.", *([f"Did you mean dev {near[0]}?"] if near else []),
                    *([f"For a branch's worktree: dev wt open {says}"] if opens else []),
                    *(["dev --help lists the commands"] if not (near or opens) else [])]))


def parser_of(function, *words):
    """(the parser of the command that is words after dev, by its function; what runs its arguments)"""
    parser = argparse.ArgumentParser(prog=" ".join(["dev", *words]), description="\n\n".join(
        textwrap.fill(part, 79) for part in inspect.cleandoc(function.__doc__).split("\n\n")),
                                     formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    return parser, function(parser)


def refs(main):
    """Branches, remote branches and tags, for --from."""
    return (git(main, "for-each-ref", "--format=%(refname:short)", "refs/heads/", "refs/tags/").stdout.split()
            + remotes_refs(main))


def remotes_refs(main):
    return git(main, "for-each-ref", "--format=%(refname:short)", "refs/remotes/").stdout.split()


def cmd_complete(words):
    """Print the candidates for the last of words, the command line so far after dev, for bash, which completes files itself."""
    cur, given = words[-1] if words else "", words[:-1]
    for one in candidates(cur, given):
        print(one)


def candidates(cur, given):
    """The words that can stand where cur does, after given."""
    fits = lambda found: [one for one in sorted(dict.fromkeys(found)) if one.startswith(cur)]
    if not given:
        return fits(["-a", "--help", "--version"] if cur.startswith("-") else [*COMMANDS, "update"])
    if given[0] not in COMMANDS:
        return []
    group, commands = given[0], COMMANDS[given[0]][1]
    if len(given) == 1:
        return fits(["--help"] if cur.startswith("-") else commands)
    if given[1] not in commands:
        return []
    name = given[1]
    takes = {option: action.nargs != 0 for action in parser_of(commands[name][2], group, name)[0]._actions if action.dest != "help" for option in action.option_strings}
    before, waits, ended = [], "", False  # The arguments there are, and the option whose value cur is.
    for word in given[2:]:
        if waits:
            waits = ""
        elif ended or not word.startswith("-"):
            before.append(word)
        elif word == "--":
            ended = True
        else:
            waits = word if takes.get(word) else ""
    if cur.startswith("-") and not waits and not ended:
        return fits(takes)
    try:
        return fits(values(f"{group} {name}", waits, before, cur))
    except Fail:
        return []


def values(command, option, before, cur):
    """What the value of the option, or without one the argument after before, can be."""
    if option == "--agent":
        from common.agents import PROMPTED
        return PROMPTED
    if command == "agent tell" and not option and not before:
        from cli.tell import agents
        return [name for agent in agents(looks=True) for name in (agent["name"], agent["ref"])]
    if command == "web devices" and len(before) < 2:
        from common.login import approved, stored
        return [one["name"] for one in approved(stored()).values()] if before else ["forget"]
    branches = command in ("wt open", "agent start")
    if not (branches and option == "--from" or not option and not before and (branches or command in (
            "repo init", "repo base", "wt close", "wt rename", "wt rm"))):
        return []
    try:
        main = main_checkout(repair=False)  # Completion only looks.
    except Fail:
        main = None
    if option or command.startswith("repo"):
        return refs(main) if main else []
    if not main:
        opens = {"wt open": dev_sessions, "wt close": dev_sessions, "wt rm": managed_sessions}.get(command, list)()
        return [name for _, name, _ in opens]
    if branches:  # Branches only on a remote when no local one matches.
        local = git(main, "for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.split()
        return local if any(one.startswith(cur) for one in local) else [
            one.partition("/")[2] for one in remotes_refs(main) if not one.endswith("/HEAD")]
    entries = dev_worktrees(main)
    if command == "wt close":
        paths = [path for _, _, path in dev_sessions()]
        return [typed(entry) for entry in entries if any(same(entry["worktree"], path) for path in paths)]
    return [typed(entry) for entry in entries[1:]]


def end_by_signals():
    """Have a signal end dev as an exit does, so that a file half written is removed."""
    for ended in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(ended) != signal.SIG_IGN:  # As under nohup.
            signal.signal(ended, lambda number, _: sys.exit(128 + number))


def own_words(argv):
    """What runs argv where that is one of the lines dev itself, its shell functions, its panes and its server call; None for any other."""
    word, rest = argv[0], argv[1:]
    if word == "__complete":
        return lambda: cmd_complete(rest)
    if word == "__serve":
        from web.server import serve
        return lambda: serve(rest)
    if word == "__agent" and rest:
        from common.agents import cmd_agent
        return lambda: cmd_agent(rest[0], rest[1:])
    if word == "__keep" and rest in ([], ["--check"]):
        from common.layouts import cmd_keep
        return lambda: cmd_keep(*rest)
    if word == "__quit" and len(rest) == 1:
        from common.conversations import cmd_quit
        return lambda: cmd_quit(*rest)
    if word == "__uncovered" and not rest:
        from common.conversations import cmd_uncovered
        return cmd_uncovered
    if word == "__told" and len(rest) == 1:
        from cli.restore import cmd_told
        return lambda: cmd_told(*rest)
    if word == "__start" and len(rest) in (1, 2):
        from cli.start import cmd_started
        return lambda: cmd_started(*rest)
    if word == "__back" and len(rest) in (2, 3):
        from cli.restore import cmd_back
        return lambda: cmd_back(*rest[-2:], *rest[:-2])
    if word == "__attach" and len(rest) == 1:
        from common.names import cmd_attach
        return lambda: cmd_attach(*rest)
    return None


def main(argv):
    """Run argv, importing what the command needs once it is known, as a completion or a prompt waits on this."""
    if argv in ([], ["--"]):
        from cli.worktrees import cmd_pick
        return cmd_pick()
    word, rest = argv[0], argv[1:]
    if word.startswith("__") and (does := own_words(argv)):
        return does()
    if word in COMMANDS:
        about, commands = COMMANDS[word]
        if not rest or rest[0] in ("-h", "--help"):
            return print("\n".join([f"{about}:", *lines_of(word), "", f"dev {word} <command> --help says all of a command."]))
        if rest[0] not in commands:
            says = shlex.quote(rest[0]) if rest[0].isprintable() else repr(rest[0])
            wrong(f"dev {word} has no command {says}; it has {', '.join(commands)}")
        parser, does = parser_of(commands[rest[0]][2], word, rest[0])
        return does(parser.parse_args(rest[1:]))
    if word == "update":
        parser, does = parser_of(update, "update")
        return does(parser.parse_args(rest))
    if word in ("-h", "--help"):
        return print(index())
    if word in ("--version", "-a") and rest:
        wrong(f"{word} takes nothing more")
    if word == "--version":
        return print(version())
    if word == "-a":
        from cli.overview import cmd_overview
        return cmd_overview()
    if word == "--":
        no_command(rest[0], branch=True)
    if word.startswith("-") and word not in INSTEAD:
        wrong(f"there is no option {shlex.quote(word)}; dev --help lists what there is")
    no_command(word, rest)


def start():
    """dev, as the command line has it."""
    try:
        main(sys.argv[1:])
    except Fail as error:
        sys.exit(f"dev: {error}")
    except BrokenPipeError:  # What read dev's output has enough, as head.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
    except OSError as error:
        sys.exit(f"dev: {error.filename or 'failed'}: {error.strerror or error}")
    except KeyboardInterrupt:
        sys.exit(130)
