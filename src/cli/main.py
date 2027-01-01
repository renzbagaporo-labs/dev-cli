"""A git worktree, a tmux session and a .dev/ folder per branch.

  dev <branch> [--from <ref>]
      Find the branch's worktree, or create it at
      $XDG_DATA_HOME/dev-cli/worktrees/<repo>/<name>, then switch to its tmux session,
      "<key> <repo>/<name>": the key is d and the first of 0-9, a-z, A-Z
      that makes one no other session's name starts with, so tmux switch -t <key>
      reaches it: d0, d1, ... da, ... dA. <name> is the branch as a C
      identifier: feat/my-fix is feat_my_fix. <repo> is git config dev.name,
      set on first use to the main checkout's folder name, or, when another
      checkout already uses it, to that name @ as much of its path as tells
      the two apart: hello@work, then hello@work+Dev. A new worktree
      is locked, gets a .dev/ folder, restored from the archive when there
      is one, and runs $XDG_CONFIG_HOME/dev-cli/hooks/<repo>. Submodules are left to
      fetch by hand. A new branch starts from --from <ref>, else, on a
      terminal, the base picked with fzf: the default (dev init), each
      remote's default branch, the main checkout's branch, then any branch
      or tag as you type; a remote's branch is fetched first. The base is
      recorded with the branch, which dev ls and dev rm measure against it.
      When the session had more open as it ended, by a reboot or dev close say,
      dev shows that and asks whether to bring it back: windows, panes, and
      Claude Code, Codex, Antigravity and OpenCode with their conversations.
      Other programs are only shown.
  dev init [<ref>]
      Record the default base of new branches, git config dev.base: <ref>,
      else origin/HEAD, else the main checkout's branch; with it set and no
      <ref>, print it. Outside a repository, git init one first, on main.
  dev
      Pick one of this repo's worktrees with fzf. ● marks the session
      dev runs in, also named above the list, and ○ the other open ones.
  dev -a
      List the worktrees of every repository dev has named, with their agents
      and what each does, kept up to date: the blocked first, the closed
      worktrees last. Type to search, choose with the arrows or Tab, and Enter
      goes to the worktree or to the agent's window; Escape leaves. dev __blocked
      prints "2 blocked", say, for tmux's status line.
  dev ls [-l] [-a]
      List worktrees: key, branch, age and state, with what runs in a busy
      session; -l also gives each worktree's disk usage and that of its .dev/,
      and lists, per busy session, each process's window.pane and full
      command line; -a lists every repository dev has named, read
      from $XDG_DATA_HOME/dev-cli/names/, this one first.
  dev rm [<branch>] [-D] [--keep-tmp]
      Archive .dev/ to $XDG_DATA_HOME/dev-cli/archive/<repo>/<name>/<time>/, with a
      copy of the claude, codex, grok, agy and opencode sessions run in the
      worktree in its sessions/ and the commands that resume them in
      sessions/index.txt, then remove the worktree, its session and, when
      merged, its branch.
  dev rename [<old>] <new> [--yes]
      Rename a worktree's folder, tmux session and local branch together, by
      default those of the session dev runs in. Uncommitted changes, .dev/ and
      the archive come along, terminals stay attached and the key stays. Idle
      Claude Code, Codex and OpenCode agents end and start again in their panes with
      their conversations, which dev asks about first, unless --yes. Refused,
      with nothing changed, for what would not come along.
  dev name [<name>]
      Print this repository's <repo>, or set it: git config dev.name, so
      worktrees, archive and sessions of two checkouts with the same folder
      name stay apart. Refused while this checkout has worktrees dev made.
  dev close [<branch>] [-f]
      End the worktree's tmux session and keep the worktree; without a
      branch, the session dev runs in. Refused while something runs there,
      unless -f. dev <branch> opens the session again.
  dev share [<file>] [-m <note>] [--from <name>] [--session <id>] [--curl]
      Copy a file into this worktree's .dev/share/ as YYYYmmdd-HHMMSS-<name>,
      add a line to .dev/share/log.jsonl and print the file's link on the
      session's share page. It is from the agent dev runs under, claude,
      codex, agy, cursor, opencode or grok, with its session id and
      tmux window.pane, else from you, me in the log; --from and --session say otherwise.
      Without a file, print the page's link. With --curl, print a curl
      command that sends FILE to the page from another machine.
  dev tell <agent> <message> [--file <path>]...
      Send a message to a Claude Code, a Codex or an OpenCode that dev runs, with
      who sent it: the agent dev runs under, else you. <agent> is a name the agent has
      or had, as dev ls -l and the page show it, or whole words of it that fit
      a single agent; dev-<kind>-<n> is always one agent's alone. A kind alone,
      codex, is the one in this worktree. --file, as often as needed,
      copies a file into the agent's .dev/share/ and names its path in the
      message. When the agent cannot take it, nothing is sent.
  dev start <branch> --agent claude|codex|agy|opencode <task> [--from <ref>]
            [--file <path>]...
      Start an agent with the task as its first prompt, in a pane of the
      branch's session, which is made with its worktree as by dev <branch>; no
      terminal goes there, and dev asks nothing. In a session that is open it
      gets a window of its own. It is your yes to whether the agent is to trust
      that worktree's folder, and to nothing else it asks. --file copies a file
      into the worktree's .dev/share/ and names its path in the prompt. An agent
      can run this too: the new one is told who started it, and answers with
      dev tell. It can have four running, and one that an agent started can
      start none.
  dev mcp
      Serve MCP on standard input and output, for an agent to start: the tools
      agents, tell, start and share, which also work where a sandbox keeps the
      agent's own commands from the other agents, as Codex's does.
  dev login [--off | --devices | --forget <device>]
      Set the password the pages in the browser ask for, typed twice, or read
      from standard input when that is no terminal. The same one again changes
      nothing; another signs every browser out. Until one is set the pages are
      closed. --off opens them without a password, to anyone who can reach the
      port, who then has a terminal as you. On a visit over Tailscale
      the sign-in page can approve the device, which is then not asked again:
      --devices lists those, and --forget takes one back and ends its
      terminals. Another password, and --off, forget them all.
  dev update
      Install dev's latest release, unless one is pinned. What runs goes on:
      the share server moves to the new release once no request is open, and
      herdr-core's server, with the agents in it, stays as it is.
  dev --version
      Print the release's tag.

<base>/ is dev in the browser: every named repository's worktrees with their
agents, and at <base>/<repo>/<name>/ each one's files, shared both ways: what
you paste, drop or attach there lands in .dev/share/, and tmux names it in the
session. A worktree whose session is closed can be viewed, not sent to. One
server per machine serves the pages:
dev starts it on opening a session, and it ends once no dev session is open and
no agent runs on without one.
It listens on 0.0.0.0, on the port in $XDG_CONFIG_HOME/dev-cli/share.json,
8765 by default; <base> is the url there, else http://<address>:<port>,
the address your terminal reached this machine at. Anyone who can reach
the port, and has the password dev login set, can list the
worktrees, read shared files, upload as you and type in the terminals of open
sessions.

Outside a repository dev knows the sessions it made that are open, and with
-a every named repository's worktrees: dev picks one, dev ls lists them,
dev <repo>/<name> or dev <repo> opens one, an open session first, else a
worktree of a named repository, dev close ends a session, dev rm removes the
worktree of one. Anything new, and dev name, needs a repository.
Bash completes every argument: dev __complete <words> prints the candidates.

In a repository, its main checkout or any of its worktrees, dev works on that
repository. In the main checkout it first runs git worktree repair, which
reconnects the worktrees after the main checkout moved.
A branch named ls, rm, rename, name, close, share, tell, start, mcp, login, init
or update needs dev -- <branch>.
"""

import argparse
import os
import signal
import sys
from pathlib import Path

from common.repositories import dev_worktrees, label, main_checkout
from common.runtime import HERE, Fail, git, same, version
from common.sessions import dev_sessions, managed_sessions

SUBCOMMANDS = ("ls", "rm", "rename", "close", "name", "share", "tell", "start", "mcp", "login", "init", "update")
FLAGS = {"ls": ["-l", "-a"], "rm": ["-D", "--keep-tmp"], "rename": ["--yes"], "close": ["-f"], "name": [], "init": [], "update": [], "login": ["--off", "--devices", "--forget"],
         "share": ["-m", "--from", "--session", "--curl"], "tell": ["--file"], "start": ["--agent", "--from", "--file"], "mcp": [], None: ["--from", "--", "-a", "--version"]}


def cmd_complete(words):
    """Print the candidates for the last of words, the command line so far after dev, for bash."""
    cur = words[-1] if words else ""
    given = words[:-1]
    sub = given[0] if given[:1] and given[0] in SUBCOMMANDS else None
    positional, skip = [], False  # The arguments already given that take the slot being completed.
    for word in given[1 if sub else 0:]:
        if skip or word.startswith("-"):
            skip = word in ("--from", "--file", "--agent") and not skip
            continue
        positional.append(word)

    def out(candidates):
        print("\n".join(c for c in sorted(dict.fromkeys(candidates)) if c.startswith(cur)))

    if sub == "tell":  # Bash completes the files itself.
        if positional or given[-1:] == ["--file"]:
            return
        if not cur.startswith("-"):
            from cli.tell import agents
            return out(name for agent in agents() for name in (agent["name"], agent["ref"]))
    if sub == "start":
        if given[-1] == "--agent":
            from common.agents import PROMPTED
            return out(PROMPTED)
        if given[-1] == "--file":
            return
    if sub == "login" and given[-1] == "--forget":
        from common.login import approved, stored
        try:
            return out(one["name"] for one in approved(stored()).values())
        except Fail:
            return
    try:
        main = main_checkout(repair=False)  # Completion only looks.
    except Fail:
        main = None
    if given[-1:] == ["--from"] and sub in (None, "start"):
        return out(refs(main)) if main else None
    if cur.startswith("-") and "--" not in given:
        return out(FLAGS[sub])
    if sub == "init" and not positional:
        return out(refs(main)) if main else None
    if sub in ("ls", "name", "share", "mcp", "login", "init", "update") or positional or sub == "start" and not main:  # Bash completes dev share's file itself.
        return
    if not main:
        return out(n for _, n, _ in (managed_sessions() if sub == "rm" else [] if sub == "rename" else dev_sessions()))
    entries = dev_worktrees(main) if sub else []
    if sub in ("rm", "rename"):
        return out(label(e) if "branch" in e else Path(e["worktree"]).name for e in entries[1:])
    if sub == "close":
        paths = [p for _, _, p in dev_sessions()]
        return out(label(e) if "branch" in e else Path(e["worktree"]).name for e in entries if any(same(e["worktree"], p) for p in paths))
    # dev <branch>: the subcommands and local branches; branches only on a remote when none of those match.
    local = git(main, "for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.split()
    candidates = list(SUBCOMMANDS) + local if not given else local
    if any(c.startswith(cur) for c in candidates):
        return out(candidates)
    out(candidates + [r.partition("/")[2] for r in remotes_refs(main) if not r.endswith("/HEAD")])


def remotes_refs(main):
    return git(main, "for-each-ref", "--format=%(refname:short)", "refs/remotes/").stdout.split()


def refs(main):
    """Branches, remote branches and tags, for --from."""
    return (git(main, "for-each-ref", "--format=%(refname:short)", "refs/heads/", "refs/tags/").stdout.split()
            + remotes_refs(main))


def cmd_update():
    """The dev-install beside this dev does it."""
    install = HERE / "dev-install"
    if not install.is_file():
        raise Fail(f"{install} is missing")
    os.execv(sys.executable, [sys.executable, str(install), "--update"])


def main(argv):
    """Run argv, importing what the command needs once it is known, as a completion or a prompt waits on this."""
    if argv[:1] == ["__complete"]:
        return cmd_complete(argv[1:])
    if argv[:1] == ["__serve"]:
        from web.server import serve
        return serve(argv[1:])
    if argv[:1] == ["__agent"] and len(argv) > 1:
        from common.agents import cmd_agent
        return cmd_agent(argv[1], argv[2:])
    if argv in (["__keep"], ["__keep", "--check"]):
        from common.layouts import cmd_keep
        return cmd_keep(*argv[1:])
    if argv[:1] == ["__quit"] and len(argv) == 2:
        from common.conversations import cmd_quit
        return cmd_quit(argv[1])
    if argv == ["__uncovered"]:
        from common.conversations import cmd_uncovered
        return cmd_uncovered()
    if argv[:1] == ["__told"] and len(argv) == 2:
        from cli.restore import cmd_told
        return cmd_told(argv[1])
    if argv[:1] == ["__start"] and len(argv) in (2, 3):
        from cli.start import cmd_started
        return cmd_started(*argv[1:])
    if argv[:1] == ["__back"] and len(argv) in (3, 4):
        from cli.restore import cmd_back
        return cmd_back(*argv[-2:], *argv[1:-2])
    if argv[:1] == ["__attach"] and len(argv) == 2:
        from common.names import cmd_attach
        return cmd_attach(argv[1])
    if argv[:1] in (["share"], ["tell"]):
        for ended in (signal.SIGTERM, signal.SIGHUP):  # So that a file half written is removed.
            if signal.getsignal(ended) != signal.SIG_IGN:  # As under nohup.
                signal.signal(ended, lambda number, _: sys.exit(128 + number))
    if argv[:1] == ["share"]:
        parser = argparse.ArgumentParser(prog="dev share", description="Copy a file into this worktree's "
                                         ".dev/share/, log it and print its link on the session's share page.")
        parser.add_argument("file", nargs="?", type=Path, help="without it, print the page's link")
        parser.add_argument("-m", dest="note", default="", help="a note shown with the file")
        parser.add_argument("--from", dest="sender", help="the sender; default: the agent dev runs under, else me")
        parser.add_argument("--session", help="the sender's session; default: the agent's session id, else its pid")
        parser.add_argument("--curl", action="store_true",
                            help="print a curl command that sends FILE to the page from another machine")
        args = parser.parse_args(argv[1:])
        from cli.share import cmd_share
        return cmd_share(args.file, args.note, args.sender, args.session, args.curl)
    if argv[:1] == ["tell"]:
        parser = argparse.ArgumentParser(prog="dev tell", description="Send a message to a Claude Code, Codex or OpenCode dev "
                                         "runs, with who sent it; dev ls -l lists the agents.")
        parser.add_argument("agent", help="a name of the agent, whole words of it, or the kind of the one in this worktree")
        parser.add_argument("message")
        parser.add_argument("--file", dest="files", action="append", default=[], type=Path, metavar="PATH",
                            help="a file to copy into the agent's worktree, its path given in the message; repeatable")
        args = parser.parse_args(argv[1:])
        from cli.tell import cmd_tell
        return cmd_tell(args.agent, args.message, args.files)
    if argv[:1] == ["start"]:
        parser = argparse.ArgumentParser(prog="dev start", description="Start an agent with a task in the worktree of a branch, which is "
                                         "made when there is none, without going there.")
        parser.add_argument("branch")
        parser.add_argument("task", help="its first prompt; after --, one that begins with -")
        parser.add_argument("--agent", required=True, choices=("claude", "codex", "agy", "opencode"))
        parser.add_argument("--from", dest="base", metavar="REF", help="start a new branch from REF")
        parser.add_argument("--file", dest="files", action="append", default=[], type=Path, metavar="PATH",
                            help="a file to copy into the worktree, its path given with the task; repeatable")
        args = parser.parse_args(argv[1:])
        from cli.start import cmd_start
        return cmd_start(args.branch, args.agent, args.task, args.base, args.files)
    if argv[:1] == ["mcp"]:
        argparse.ArgumentParser(prog="dev mcp", description="Serve MCP on standard input and output, with the tools "
                                                            "agents, tell, start and share, for an agent to start.").parse_args(argv[1:])
        from cli.mcp import cmd_mcp
        return cmd_mcp()
    if argv[:1] == ["login"]:
        parser = argparse.ArgumentParser(prog="dev login", description="Set the password the pages in the browser "
                                         "ask for: typed twice, or read from standard input when that is no terminal.")
        only = parser.add_mutually_exclusive_group()
        only.add_argument("--off", action="store_true", help="open the pages without a password, to anyone who can reach the port, and forget the approved devices")
        only.add_argument("--devices", action="store_true", help="list the devices approved when signing in, which it is not asked on")
        only.add_argument("--forget", metavar="DEVICE", help="ask on this device again, by its name or id, and end its terminals")
        args = parser.parse_args(argv[1:])
        from cli.login import cmd_login
        return cmd_login(args.off, args.devices, args.forget)
    if argv[:1] == ["ls"]:
        parser = argparse.ArgumentParser(prog="dev ls", description="This repository's worktrees, as a table; "
                                         "outside a repository, the open sessions.")
        parser.add_argument("-l", dest="long", action="store_true",
                            help="also give disk usage, and list what each busy session runs: window.pane and command line")
        parser.add_argument("-a", dest="everything", action="store_true",
                            help="every repository dev has named, this one first")
        args = parser.parse_args(argv[1:])
        from cli.ls import cmd_ls
        return cmd_ls(args.long, args.everything)
    if argv[:1] == ["rm"]:
        parser = argparse.ArgumentParser(prog="dev rm", description="Archive .dev/, remove the worktree, "
                                         "its session and, when merged, its branch.")
        parser.add_argument("branch", nargs="?", help="without it, pick one with fzf")
        parser.add_argument("-D", dest="delete", action="store_true", help="delete the branch even if not merged")
        parser.add_argument("--keep-tmp", action="store_true", help="archive .dev/tmp/ too")
        args = parser.parse_args(argv[1:])
        from cli.remove import cmd_rm
        return cmd_rm(args.branch, args.delete, args.keep_tmp)
    if argv[:1] == ["rename"]:
        parser = argparse.ArgumentParser(prog="dev rename", description="Rename a worktree's folder, session and branch, with "
                                         "its .dev/, its archive and its agents.", usage="dev rename [-h] [--yes] [<old>] <new>")
        parser.add_argument("names", nargs="+", metavar="name", help="the branch as it is, by default that of the session dev runs "
                            "in, and as it is to be called")
        parser.add_argument("--yes", action="store_true", help="end the agents and start them again without asking")
        args = parser.parse_args(argv[1:])
        if len(args.names) > 2:
            parser.error("takes one name or two")
        from cli.rename import cmd_rename
        return cmd_rename(args.names, args.yes)
    if argv[:1] == ["close"]:
        parser = argparse.ArgumentParser(prog="dev close", description="End a worktree's tmux session and "
                                         "keep the worktree; dev <branch> brings back what it had open.")
        parser.add_argument("branch", nargs="?", help="in a repository the branch, outside it the session "
                            "name; without it, the session dev runs in")
        parser.add_argument("-f", dest="force", action="store_true", help="end it even while something runs there")
        args = parser.parse_args(argv[1:])
        from cli.remove import cmd_close
        return cmd_close(args.branch, args.force)
    if argv[:1] == ["init"]:
        parser = argparse.ArgumentParser(prog="dev init", description="Record where new branches start by "
                                         "default, git config dev.base; outside a repository, git init one first.")
        parser.add_argument("ref", nargs="?", help="a branch, a remote's branch, a tag or a commit; without it, "
                            "print the one recorded, else record origin/HEAD, else the main checkout's branch")
        from cli.branches import cmd_init
        return cmd_init(parser.parse_args(argv[1:]).ref)
    if argv[:1] == ["name"]:
        parser = argparse.ArgumentParser(prog="dev name", description="Print or set this repository's name, "
                                         "git config dev.name, which names its worktree and archive folders "
                                         "and its sessions.")
        parser.add_argument("name", nargs="?", help="without it, print the current name")
        from cli.worktrees import cmd_name
        return cmd_name(parser.parse_args(argv[1:]).name)
    if argv[:1] == ["update"]:
        argparse.ArgumentParser(prog="dev update", description="Install dev's latest release, unless one is "
                                "pinned, without stopping what runs.").parse_args(argv[1:])
        return cmd_update()
    parser = argparse.ArgumentParser(prog="dev", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("branch", nargs="?")
    parser.add_argument("--from", dest="base", metavar="REF", help="start a new branch from REF")
    parser.add_argument("-a", dest="everything", action="store_true",
                        help="choose among the worktrees and agents of every repository dev has named")
    parser.add_argument("--version", action="store_true", help="print the release's tag")
    args = parser.parse_args(argv)
    if args.version:
        return print(version())
    if args.base is not None and not args.branch:
        parser.error("--from needs a branch")
    if args.everything and args.branch:
        parser.error("-a picks; it takes no branch")
    if args.everything:
        from cli.overview import cmd_overview
        return cmd_overview()
    from cli.worktrees import cmd_open, cmd_pick
    return cmd_open(args.branch, args.base) if args.branch else cmd_pick()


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
