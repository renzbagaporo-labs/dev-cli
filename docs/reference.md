# `dev` Reference

Rules, configuration, and edge cases for `dev`. See [README.md](../README.md) for an overview and `dev --help` for command syntax.

## Contents

- [Opening worktrees and creating branches](#opening-worktrees-and-creating-branches)
- [Worktree setup, hooks, and `.dev/`](#worktree-setup-hooks-and-dev)
- [Listing worktrees and sessions (`dev wt ls`)](#listing-worktrees-and-sessions-dev-wt-ls)
- [Closing and switching tmux sessions](#closing-and-switching-tmux-sessions)
- [Bringing a session back](#bringing-a-session-back)
- [Renaming worktrees (`dev wt rename`)](#renaming-worktrees-dev-wt-rename)
- [Removing worktrees (`dev wt rm`)](#removing-worktrees-dev-wt-rm)
- [Archiving and resuming agent sessions](#archiving-and-resuming-agent-sessions)
- [Working across repositories and outside one](#working-across-repositories-and-outside-one)
- [The list of worktrees and agents (`dev -a`)](#the-list-of-worktrees-and-agents-dev--a)
- [Where a new branch starts](#where-a-new-branch-starts)
- [Repository names, moves, and copies](#repository-names-moves-and-copies)
- [Which agents there are (`dev agent ls`)](#which-agents-there-are-dev-agent-ls)
- [Memory](#memory)
- [Agent names](#agent-names)
- [Starting an agent with a task (`dev agent start`)](#starting-an-agent-with-a-task-dev-agent-start)
- [Messages to agents (`dev agent tell`)](#messages-to-agents-dev-agent-tell)
- [Tools for agents (`dev agent mcp`)](#tools-for-agents-dev-agent-mcp)
- [The browser page](#the-browser-page)
- [Sharing files between the browser and a worktree](#sharing-files-between-the-browser-and-a-worktree)
- [The browser terminal](#the-browser-terminal)
- [A password for the pages (`dev web password`)](#a-password-for-the-pages-dev-web-password)
- [Share server, access, and `share.json`](#share-server-access-and-sharejson)
- [Putting the page behind HTTPS (Caddy and nginx)](#putting-the-page-behind-https-caddy-and-nginx)
- [Shell integration, completion, and the `dev-share` skill](#shell-integration-completion-and-the-dev-share-skill)
- [Installing, updating, pinning, and rolling back](#installing-updating-pinning-and-rolling-back)
- [Reference tables](#reference-tables)
  - [Git config keys](#git-config-keys)
  - [Environment variables](#environment-variables)
  - [Files and folders](#files-and-folders)

## Opening worktrees and creating branches

Run `dev wt open <branch>` inside a repository's main checkout or any of its worktrees to open that branch's worktree and switch to its tmux session.

```bash
dev wt open feat/my-fix
dev wt open feat/my-fix --from origin/main
```

New worktrees are created at `$XDG_DATA_HOME/dev-cli/worktrees/<repo>/<name>` (default `~/.local/share/dev-cli/worktrees/<repo>/<name>`), outside the main checkout so tools that walk the main checkout do not reach them.

- `<name>` is the branch converted to a C identifier: every character outside `[A-Za-z0-9_]` becomes `_`, and a leading digit gets a `_` prefix (for example, `feat/my-fix` becomes `feat_my_fix`).
- The git branch keeps its own name.
- A branch may have any name git allows, that of a command too: `dev wt open web` opens the branch `web`.
- `dev` opens branches by `dev wt open` alone. A first word that is no command, such as a branch's name, makes `dev` say what to use and exit 2, with nothing made, opened or written.
- If `<branch>` is currently checked out in the main checkout and `--from` is not given, `dev wt open <branch>` opens the main checkout's session.
- Existing worktrees are found through `git worktree list`, matching first by checked-out branch and then by folder basename equal to `<name>`, so a managed worktree located outside `worktrees/` is still found. The folder's own name (`feat_x` for `feat/x`) opens its worktree too, whatever branch is checked out there, unless a branch or tag has that very name.
- If a worktree managed by `dev` was deleted from disk outside `dev`, `dev wt open <branch>` removes the stale git entry, creates the worktree again and asks whether to [bring back](#bringing-a-session-back) what was open in it.
- When `dev wt rename` gave `<branch>` another name and nothing has the old one now, `dev wt open <branch>` on a terminal asks whether to open the one of now; `n` makes a new worktree. Without a terminal it says so and makes the new one. `dev wt rm` and `dev agent tell` name the one of now when they find none of the old name.
- What `dev` says as it makes a worktree, such as where the branch starts and which archive it restored, stands in the first pane of its session too.
- `dev wt open <branch>` refuses if an existing worktree is not managed by `dev`, is broken, belongs to another checkout in a copy, has a different branch checked out in a folder that `<branch>` shares the name of, or already exists when `--from` is passed.
- If an idle leftover tmux session exists for `<branch>` without a worktree, `dev wt open <branch>` replaces it; if that session is busy or an agent of it runs on, `dev wt open <branch>` refuses and lists what runs there.
- Only one `dev` command creates or removes a given worktree at a time (including picker, fetches, hook, and archiving); a second command for the same worktree waits and re-checks state, while commands for other worktrees proceed.

How `dev wt open <branch>` resolves `<branch>` when no worktree exists yet and `--from` is not passed:

- A local branch or tag is checked out as it is, without fetching.
- A name not present locally as a branch or tag is looked up on every remote with `git ls-remote` for that ref alone and fetched if found.
- A branch known on a remote is fetched first and checked out; if multiple remotes have it, `origin` is chosen.
- A branch that exists only on a non-`origin` remote (such as `upstream` in a fork) tracks that remote and gets `branch.<branch>.pushRemote origin` when `origin` exists, so `git push` sends commits to your fork.
- A name found nowhere locally or on any remote becomes a new branch with no upstream (`--no-track`), starting from its base; nothing else is fetched.

## Worktree setup, hooks, and `.dev/`

Every new worktree is locked (`git worktree add --lock`) so plain `git worktree remove` refuses it, runs the repository's hook if present, and gets a `.dev/` directory excluded from git.

```bash
mkdir -p ~/.config/dev-cli/hooks
cat <<'EOF' > ~/.config/dev-cli/hooks/my-repo
#!/bin/sh
cp "$DEV_MAIN/.env" .env
EOF
chmod +x ~/.config/dev-cli/hooks/my-repo
```

- `dev` adds `.dev` to the repository's `<git-common-dir>/info/exclude` if not already listed.
- If `$XDG_CONFIG_HOME/dev-cli/hooks/<repo>` exists and is executable, `dev` runs it in the new worktree with the main checkout's path in `DEV_MAIN` (useful for untracked files such as `.env` or keys).
- A hook may run `dev` for another worktree; if a hook exits non-zero, `dev` prints a message and continues. Then, or when the hook was stopped on the way, the next `dev wt open <branch>` on a terminal says so and asks whether to run it again; `dev` runs it a second time only if you say yes, and does not ask again after a no.
- After the hook runs, if `.dev/` does not exist, `dev` moves the newest archive of the branch from `$XDG_DATA_HOME/dev-cli/archive/<repo>/<name>/` into `.dev/`, or creates `.dev/` if none exists. An archive has its branch in `.branch`, or in `.branch-of-dev` when your `.dev/` had a `.branch` of its own; one of another branch with the same `<name>`, as `ui/nav` and `ui_nav` have, stays, and `dev` says where it is. One that does not say of which branch it is goes to the first that has the name, when the branch has none of its own.
- `dev` creates `notes/`, `resources/`, `outputs/`, and `tmp/` inside `.dev/` when missing, and creates `.dev/.gitignore` listing `outputs/`, `tmp/`, `share/`, and `sessions/` (and adds `sessions/` to an existing non-symlink `.dev/.gitignore` if missing).
- If `.dev` is a broken symlink, `dev` warns and leaves it untouched.
- Submodules are not initialized or fetched; run `git submodule update --init --recursive` in the worktree when needed.

## Listing worktrees and sessions (`dev wt ls`)

In a repository, `dev wt ls` prints one row per worktree, main checkout first, with columns `KEY`, `WORKTREE`, `BRANCH`, `AGE` (age of the checked-out commit), and `STATE`.

```bash
dev wt ls
dev wt ls -l
dev wt ls -a
dev wt ls -la
```

- `dev wt ls -l` adds `SIZE` (worktree disk usage, excluding `.git` so shared git objects are not counted) and `.DEV` (disk usage of `.dev/`).
- `dev wt ls -l` also prints a section below the table for each open session listed: its browser page link, each busy pane's `window.pane` (matching tmux's status bar and `prefix q`) with its full command line, and each agent (`<window.pane>  <name>  <state>`, `no pane` for one whose pane was closed; see [Agent names](#agent-names)).
- `dev wt ls -a` lists every named repository from `names/` (the current repository first), plus open sessions of unregistered repositories.
- Outside a repository without `-a`, `dev wt ls` lists open dev sessions with columns `KEY`, `SESSION`, `PATH`, and `STATE` (`-l` adds the detail sections below without `SIZE` or `.DEV`).
- `dev wt ls` uses colour only when standard output is a terminal, `NO_COLOR` is unset or empty, and `TERM` is not `dumb`.

| State | Meaning |
| --- | --- |
| `changed` | Uncommitted changes or untracked files (dirty submodules are ignored by `dev wt ls`) |
| `+<ahead> -<behind>` | Commits ahead or behind the branch's upstream, else its base (`devBase` or default), when non-zero |
| `merged` | Non-main worktree whose commits are all in its base and whose base has moved past it (based on last fetch) |
| `no submodules` | Non-main worktree with `.gitmodules` that has uninitialized top-level submodules |
| `busy: <names>` | Open session running more than idle shells and agents; shows up to two process names, then `+N` |
| `<kind>: <state>` | [Agent](#which-agents-there-are-dev-agent-ls) in the session (`idle`, `working`, `blocked`, [`not begun`](#which-agents-there-are-dev-agent-ls), or `unknown` when nothing tells) |
| `missing` | Worktree directory (or session path outside a repository) does not exist on disk |
| `broken` | `git status` failed in the worktree |
| `not managed by dev` | Non-main worktree not locked by `dev`, or in a copy of a main checkout one of the original's |
| `no worktree` | Open session of the repository whose worktree is gone (or any session named like `d<k> <repo>/<x>`) |
| `no session` | Agents run on in a worktree whose session is closed, which `KEY` leaves empty |
| `not registered` | With `-a`, an open dev session whose repository is not recorded in `names/` |

## Closing and switching tmux sessions

Every dev tmux session is named `<key> <repo>` for the main checkout and `<key> <repo>/<name>` for a worktree.

```bash
dev
dev wt close
dev wt close feat/my-fix
dev wt close -f feat/my-fix
```

- `<key>` is `d` plus the first character of `0`–`9`, `a`–`z`, `A`–`Z` that no existing tmux session name starts with (`d0`, `d1`, …, `da`, …, `dA`), so `tmux switch -t <key>` reaches it without colliding with tmux's numeric session names.
- `dev` without arguments opens an `fzf` picker for the current repository's main checkout and the worktrees `dev` made, marking the current session with `●` (also named in the header) and other open sessions with `○`.
- Inside tmux, `dev` determines its session from `TMUX_PANE` and moves only the clients attached to that session; from a session with no attached clients (such as an agent's detached session), `dev` prints the `tmux attach` command instead of moving other clients.
- So `dev` and `dev -a` typed at a prompt move every terminal that is on that session, as it is one screen that they share. From the popup of `prefix S`, `dev -a` moves only the terminal you opened it in.
- Outside tmux on a terminal, `dev` attaches to the session; without a terminal, it prints the `tmux attach` command.
- Branch names and file names passed to tmux messages are escaped so `#` is displayed as literal text.
- `dev wt close [<branch>]` ends the worktree's tmux session and its `herdr-core` agents while keeping the worktree and `.dev/`; `dev wt open <branch>` opens the session again.
- `dev wt close <branch>` takes the worktree's folder name too, by the same rule as [`dev wt rm`](#removing-worktrees-dev-wt-rm).
- Without `<branch>`, `dev wt close` closes the dev session it runs in, or opens a picker on a terminal when run outside a dev session.
- `dev wt close` refuses while anything runs in the session's panes or while an agent runs in it, with a pane or without, unless `-f` is passed.
- Before ending a session, `dev wt close` moves every client attached to it to the main checkout's session (or, outside a repository, to another open dev session if one exists). Each then shows for ten seconds what was closed and which session it is on now; tmux 3.2 cannot show such a message on a terminal of your choice, and says nothing.
- What was open in a session that ended, by a reboot, a crash, `tmux kill-server` or `dev wt close`, [comes back](#bringing-a-session-back) when you open it again.

## Bringing a session back

When you open a worktree or the main checkout whose session ended with more in it than shells in its folder (an agent, a program, another folder, a window you named, or one with several panes), `dev` shows what that was and asks once:

```text
proj/feat was cut off, with this open by its last change of 2026-12-31 14:02:

  0  a shell
  1  api: proj-claude-fix-the-login: goes on with its conversation
  2  proj-codex-add-tests: not certain which conversation it was in, so its own
       list opens; likely "Add tests", 01a2cb69-…
  3  2 panes:
     1  a shell in web, with what ran there, which is not started:
          npm run dev
     2  a shell in web

Bring it back? [Y/n]
```

- A session that you ended yourself, by `dev wt close` or in a tmux that runs on, is said to be `closed by you`, with the time; anything else, such as a reboot, a crash or `tmux kill-server`, has `cut off` it. `dev wt ls` and `dev -a` say which as well, and have those cut off first; when it was and how much there is, `dev wt ls -l` says.
- An agent that was at work or waiting for your answer as it ended is said to have been, where that is known. `dev wt ls -l` says so too, and `dev -a` in its foot.
- `tmux kill-session` on the only session of a tmux ends that tmux too, so it counts as `cut off`.
- The windows have the numbers they had, where those are free, and the one that was in front is in front. When an agent waited for your answer, `dev` says in which window.
- `dev` says above its list when something is to be restored in other repositories, which `dev -a` and `dev wt ls -a` show.
- Where tmux names a window by what runs in it, one with an agent has the agent's kind, such as `claude`. A name you give stays.
- A pane where `dev` asks which conversation to go on with is `busy: codex asks`, say, in `dev wt ls`, and `busy: dev` on macOS, where a program cannot name itself.
- What ran in a shell stays with its pane until something else runs there or you close it, however often the session is brought back.
- Enter brings it back: the windows in their order, with the names you gave them, their layout, folders, active panes and zoom. A folder that is gone becomes the worktree's.
- `n` opens a plain session and lets the rest go. All of what was shown is printed once more, with the commands that go on with the agents by hand and those of the programs whole, and stands in the first pane of the new session: `dev` keeps it nowhere else. Ctrl-C opens nothing and loses nothing.
- Without a terminal to ask on, as from a script, `dev` opens a plain session and says that the rest waits. The next `dev wt open <branch>` on a terminal asks, and then adds it to the open session. `dev wt ls` (`to restore`, with `-l` what it is) and `dev -a` show where something waits.
- A restore that was stopped on the way asks again and brings back what is missing.
- When another `dev` renamed or removed the worktree while you were asked, nothing is opened, and `dev` says so. When another one was told `n` meanwhile, a later Enter opens the session and says that nothing is left to bring back.
- With several tmux servers, a worktree can have a session in each. What is open in one is not offered in another until that session has ended.
- A worktree whose folder you deleted is made again by `dev wt open <branch>`, and what was open in it waits as before. Another branch that would have the same folder is refused until then, or until `dev wt rm` has removed what is left. When the folder it was in is missing too, as with a disk that is not mounted, `dev wt open <branch>` and `dev wt rm` change nothing and say so.

What becomes of each agent:

| The agent | What `dev` does |
| --- | --- |
| Runs still, as after `tmux kill-session` | Shows it in its pane again |
| Claude Code, Codex, Antigravity or OpenCode that ended, by `dev wt close -f`, a crash or a reboot | Starts it again with its conversation, name and options, as [`dev wt rename`](#renaming-worktrees-dev-wt-rename) does. The model or mode you chose in it goes back to the one it was started with |
| One in which nothing was said yet | Starts it anew with its options |
| A Claude Code moved to the background with the left arrow that runs on there | Does not start it, and shows the `claude attach <id>` that gets it back. Claude Code keeps such a session running by itself, also when `dev wt close -f` ends the agent, which says so, and so does `dev wt ls`. `dev wt rename` and `dev wt rm` refuse while one runs in the worktree |
| One whose conversation is not certain: a Claude Code moved to the background that runs there no more, for which `dev` offers the conversation it went on with there, a copy (`--fork-session`) without a prompt, one that still showed its list of conversations, one whose list you opened and picked nothing in, a Codex or Antigravity on a conversation another one had open, one that worked while `dev` saw no conversation of it, an OpenCode without `dev`'s plugin | Opens its own list once you press Enter in the pane, or the likely conversation, which `dev` names, with `y`. OpenCode has its list only inside, as `/sessions` |
| One whose conversation is open in another agent, also one you started outside `dev` | Does not start it, and says where the conversation is open. An OpenCode outside `dev` is found only by the id on its command line |
| An Antigravity whose conversation began before `dev wt rename` moved the worktree | Does not start it, and shows the command: it would tell its model that commands run in the old folder |
| Any other kind, or one started with an option `dev` does not know | Opens a shell with a line that says what ran, and how to resume it where `dev` knows |
| One you quit yourself (`/exit`, Ctrl-C, Ctrl-D) | Nothing: it is a shell. An agent that ends without an error counts as quit when `herdr-core` goes on for five seconds more, as Antigravity and OpenCode end that way too when the machine goes down; so does one of those two that you end with `kill` |
| One that crashed or was killed while the session went on | As one that ended, until you run something else in its pane |
| One `dev` has no record of, as one that has run since before `dev` kept their conversations, or that runs outside `herdr-core`, as an OpenCode does in a shell you opened before `dev` had it run there | Nothing: it is a shell. The question and the pane say which agent was there, and the command for its own list. Quit such a one and start it again in a new window, and it is covered. `dev wt ls -l`, `dev wt close` and `dev update` say which these are |

- One that was at work as it ended, or waited for your answer, is said to have been, in the question and in its pane. It goes on with the conversation and waits there: tell it to go on.
- An agent is started with the variables a new login shell of yours has. What you set by hand in the old shell, or a virtualenv that was active there, is not among them. When you quit it, you are in a shell.
- Other programs are never started. Their command line is shown above the prompt of a shell in their folder.
- An agent that ran without a pane comes back in a window of its own.
- Several `dev` at once, or one that was killed on the way, start no conversation twice.

How it is kept:

- One background process per tmux server, `dev __keep`, looks at tmux every two seconds while a `dev` session is open, and writes only what changed. `dev` starts it when it opens a session, and it ends with the last one; when it was killed, the next `dev` command that lists sessions, such as `dev wt ls`, starts it again. It sets no tmux hooks or options, and leaves other sessions alone.
- A window or pane you close is forgotten once the rest of the session has been there for five seconds more. What goes within the last seconds before the session ends comes back, as `dev` cannot tell that from a machine that shuts down.
- It is in the file `dev-session` in git's folder for the worktree (`.git/worktrees/<id>/`, or `.git/` for the main checkout), so it goes along with `dev wt rename` and `dev repo name` and goes with `dev wt rm`. Only you can read it. It has the command lines of the programs that ran, which can hold secrets, but not the prompt you gave an agent there. They are shown only in your terminal: neither on the page nor in a log.
- It needs tmux 3.2 or later. An older tmux does not tell the folder of a session, so nothing is saved.

## Renaming worktrees (`dev wt rename`)

`dev wt rename` gives a worktree's folder, its tmux session, and its local branch a new name together. Uncommitted changes, `.dev/`, and the [archive](#archiving-and-resuming-agent-sessions) of the old name come along.

```bash
dev wt rename feat/login
dev wt rename feat/my-fix feat/login
dev wt rename --yes feat/my-fix feat/login
```

- With one name, `dev wt rename` renames the worktree of the session it runs in; with two, the one `<old>` says, by the same rule as [`dev wt rm`](#removing-worktrees-dev-wt-rm). The session may be closed.
- Terminals stay attached and the session keeps its key. New windows open in the new folder, and bash with `dev-shell.bash` corrects `$PWD` at its next prompt; another shell needs `cd -P .` once. Browser terminals on the session end, as the page has another address.
- When the new name gives the same folder, as `feat-x` for `feat/x`, only the branch is renamed. Nothing moves then, and what runs goes on.
- `branch.<branch>.devBase` and `dev.base` that name the old branch follow. The branch on the remote stays: `dev wt rename` prints the commands that rename it, when git knows of one with the name before, or of one that this branch still tracks from an earlier rename.
- What has the old folder's full path in it, such as a virtualenv, has to be made again. What was started with that virtualenv active, an agent or a shell, keeps the old folder in `PATH` and `VIRTUAL_ENV`, also an agent that `dev wt rename` started again.
- An archive the new name has already stays, and the old name's join it. Those of another branch with the same folder name stay where they are.

Agents:

- Idle Claude Code, Codex and OpenCode agents end, and the `dev` in their panes starts them again, in the new folder or the same folder in it, with the environment and the options they were first started with, without the prompt, and with their conversation. A model or mode you chose later in the agent is not among those options. The agent keeps the name `dev` shows, so [`dev agent tell`](#messages-to-agents-dev-agent-tell) finds it as before.
- `dev wt rename` first shows each agent, what it will be started with, and the end of its screen, and asks once. `--yes` skips the question; without a terminal and without `--yes`, it refuses. What is typed in an agent and not sent is lost, and so are the commands it runs in the background; in Claude Code also what arrow up offers and `/rewind` for the edits up to then. While it asks, other `dev` commands go on; everything is checked again after the answer.
- The pane says how far OpenCode's sessions are: which of how many is read or written.
- `dev` writes nothing to the agents' own stores, but for OpenCode, which works in the folder it has for a session: `dev` has `opencode export` and `opencode import` give that session, and those of its subagents, the new one. It checks that all else is as before, but for the time of the last change, and keeps the export where it is not. Stopped on the way, by Ctrl-C or a kill, `dev` finishes it as soon as an OpenCode is started in the worktree, after up to 10 seconds for an `opencode export` or `import` that the kill left running, and `dev wt open <branch>` offers to bring the agent back; until then `dev wt ls` has it as `to restore`. `claude --continue` and the list of `claude --resume` leave out conversations from before the rename in the new folder; `claude --resume <id>` goes on with one. `dev wt rename` prints that command for the latest.
- When an agent does not start again, its pane has the command to run by hand. When one does not end within 20 seconds or `herdr-core` gives no answer, nothing is renamed, and the agent starts again in its pane once it has ended. Ctrl-C in a pane that waits for `dev wt rename` leaves the agent ended, with the command, its options included.
- The conversations up to the rename stay the worktree's: `dev wt rm` archives them with it, with commands that work in the new folder, and leaves them out of the archive of a new worktree with the old name. Three kinds do not go on fully there: Grok and Antigravity answer but have their commands run in the old folder, and OpenCode needs the `opencode import` in the command. A conversation that Claude Code branches off one from before the rename counts as run in the old folder.

Reasons `dev wt rename` refuses, all before anything changes:

| Condition | Details |
| --- | --- |
| Not a worktree to rename | The main checkout, a worktree `dev` did not make, one of another repository in a copy, or one whose folder is gone |
| No branch, or git at work | A detached `HEAD`, or a rebase, merge, cherry-pick, revert, or bisect under way |
| Something inside it | Submodules fetched there, which git cannot move, or another git worktree in the folder |
| The name | None git takes for a branch, in the way of another branch (`feat` and `feat/x`), or taken by a branch, folder, worktree, or session, or by an agent that runs on; where the file system does not tell case apart, also in another case |
| A program in a pane | Anything but an idle shell and the agents |
| A Claude Code that runs on in its background | It would go on in the old folder. `claude attach <id>` shows it, and `claude stop <id>` ends it and keeps its conversation |
| An agent that cannot come back | Any other than Claude Code, Codex and OpenCode. Antigravity would go on with its conversation, and tell its model that commands run in the old folder; one that is not idle, or whose conversation is not certain, as of a Claude Code that was moved to the background with the left arrow, or, on macOS, of a Codex whose terminal title you set yourself; one whose pane was closed or shows it by `dev __attach`; one from before the main checkout was moved; one started with an option `dev` does not know, or that names the old folder, also as `../<old>`. Each is listed with the way on |
| Run by an agent | `dev wt rename` is for you to run in a shell |

When `dev wt rename` is stopped on the way, whatever opens, closes, or removes the worktree refuses for both names (`dev wt open <branch>`, the picker, `dev -a`, `dev wt open <repo>/<name>` outside a repository, `dev wt close`, `dev wt rm`), and the same command again does the rest. A session that is open already can still be entered. Stopped before the folder moved, it leaves everything as it was, and the agents it ended start again there. Both names need to be free of branches made in between, and the worktree on its own branch; else the command says how to go on.

## Removing worktrees (`dev wt rm`)

`dev wt rm [<branch>]` checks that no work will be lost, archives `.dev/` and agent sessions, removes the worktree and its tmux session, and deletes the branch if it is merged into its base.

```bash
dev wt rm feat/my-fix
dev wt rm -D feat/my-fix
dev wt rm --keep-tmp feat/my-fix
dev wt rm
```

- Without `<branch>`, `dev wt rm` opens an `fzf` picker of worktrees managed by `dev`.
- A worktree's folder name (`feat_x` for `feat/x`) addresses that worktree unless a local branch of that exact name exists; this also lets you remove a worktree where you switched to another branch.
- If `dev wt rm` runs from the session it removes (or any client is attached to that session), it moves every client on that session to the main checkout's session first, and shows there for ten seconds what was removed and which session the terminal is on now.
- `.dev/` is moved to `$XDG_DATA_HOME/dev-cli/archive/<repo>/<name>/<YYYYmmdd-HHMMSS>/` (with `-2`, `-3`, … if another archive was made in the same second), deleting `.dev/tmp/` unless `--keep-tmp` is passed.
- If `.dev` is a symlink to a directory, its contents (excluding `tmp/` unless `--keep-tmp`) are copied into the archive, the target directory is left intact with its `tmp/`, and only the symlink is removed.
- Before deleting the branch, `dev wt rm` fetches the branch's base if the base is a remote-tracking branch (being offline is not an error).
- The branch is deleted when its base contains it; a branch without `branch.<branch>.devBase` is checked against the default base, and a branch whose base is a raw commit ID (not a branch or tag) is deleted only if another branch, tag, or remote branch also contains its commits.
- `-D` deletes the branch even if it is not merged; a branch with no commits yet has nothing to delete.
- For a leftover session whose worktree is gone (`no worktree`, including a session you manually named `d<k> <repo>/<x>`), `dev wt rm <branch>` ends the session unless it is busy or an agent runs in it.

Reasons `dev wt rm` refuses:

| Condition | Details |
| --- | --- |
| Uncommitted changes | Any modified, staged, or untracked file (ignoring `status.showUntrackedFiles`) or dirty/untracked submodule |
| Git at work | A rebase, merge, cherry-pick, revert, or bisect under way |
| Agents of other sessions | An agent of another session that was started in the worktree or a folder in it |
| Nested worktrees | Another git worktree existing inside the worktree (such as under `.dev/tmp/<task>/`) |
| Unpushed submodule commits | Recursive submodule commits not reachable from any remote branch or tag |
| Unreachable `HEAD` commits | Commits on `HEAD` not reachable from any branch, remote branch, or tag |
| Busy session | Any pane running more than an idle shell or `dev` itself (commands, scripts, background jobs; in `dev wt rm`'s own pane, anything besides `dev` and its ancestors) or any [agent](#which-agents-there-are-dev-agent-ls), also while the session is closed; each is listed by `window.pane` and command line, or name and state |
| A Claude Code that runs on in its background | Any in the worktree, listed with `claude attach <id>`, which shows it, and `claude stop <id>`, which ends it and keeps its conversation. No option of `dev wt rm` skips this |
| Not managed by `dev` | Main checkout or a worktree not locked with `dev`'s lock reason |
| Foreign worktree | In a copy of a main checkout, a worktree whose `.git` points to the original repository |
| Branch mismatch | Worktree matched by folder name has a different branch checked out (unless addressed by folder name that is not a local branch) |
| Missing worktree | No worktree and no leftover session found for `<branch>` (or outside a repository, no open managed session) |
| Symlink `sessions/` copy error | `.dev` is a symlink with a `sessions/` directory that fails to copy into the archive |

All safety checks run before agent session archiving and run again after archiving completes, so changes or processes started during export still stop removal.

## Archiving and resuming agent sessions

During `dev wt rm`, `dev` copies coding-agent sessions that ran in the worktree (or in any subdirectory inside it) into `<archive>/sessions/<cli>/` (mode `0700`) and writes resume commands to `sessions/index.txt`.

| CLI | Source store | Archived files | Resume command in `index.txt` |
| --- | --- | --- | --- |
| Claude Code | `$CLAUDE_CONFIG_DIR/projects/<path>/` (default `~/.claude`, non-alphanumeric chars replaced by `-`) | `<id>.jsonl` and `<id>/` (subagent logs) | `claude --resume <id>` (with `cd <folder> &&` for subdirectories) |
| Codex | `$CODEX_HOME/sessions/` and `archived_sessions/` (default `~/.codex`) | `rollout-*.jsonl` whose first line names the worktree | `codex resume <id>`, with `-C <folder>` for one from before [`dev wt rename`](#renaming-worktrees-dev-wt-rename) |
| Grok | `$GROK_HOME/sessions/<URL-encoded path>/` (default `~/.grok`) | Session folders (including subagents inside) | `grok --resume <id>` (with `cd <folder> &&` for subdirectories) |
| Antigravity (`agy`) | `~/.gemini/antigravity-cli/` (matched via `conversation_summaries.db`) | `conversations/<id>.db`, `annotations/<id>.pbtxt`, `brain/<id>/` | `agy --conversation <id>` |
| OpenCode | `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share`) | `<id>.json` from `opencode export --pure <id>` | `opencode -s <id>` |

- The commands have the options the agent was started with, without its prompt, where `dev` knows them; `dev` notes those of an agent that ended in `dev-options`.
- `sessions/index.txt` lists top-level sessions oldest first; `dev wt rm` prints the latest five and how many more there are, and the archive's path last; subagent sessions, and those Codex has for itself, are copied but not listed.
- Because the worktree path depends only on `<repo>` and `<branch>`, `dev wt open <branch>` recreates the worktree at the same path so the resume commands work there.
- Each CLI resumes from its own store, which `dev wt rm` leaves untouched; the archive preserves sessions the CLI later deletes.
- To restore a deleted session from the archive, copy Claude Code, Codex, or Grok files back into their store, or run `opencode import opencode/<id>.json` for OpenCode; an Antigravity conversation copied back also requires its row in `conversation_summaries.db`, which the archive does not store.
- `dev wt rm` reads SQLite store databases from temporary copies under `$XDG_DATA_HOME/dev-cli/` (so SQLite never writes beside a store database), copies `.db` files as they are (with `-wal` when present), and runs `opencode export --pure` against that copy.
- All OpenCode exports together have a 5-minute budget (capped at 2 minutes per export); if an export times out or `opencode` is not installed, the remaining exports are skipped with a warning.
- Archiving runs into `.dev/sessions/` before anything else changes; if `dev wt rm` is interrupted midway, the partial `sessions/` stays and the next `dev wt rm` completes it.
- Restoring `.dev/` from an archive brings `sessions/` along, so subsequent `dev wt rm` runs keep those entries listed in `index.txt`.
- If a worktree has no `.dev/` directory, its sessions go into the newest existing archive of its branch, or into `<YYYYmmdd-HHMMSS>-sessions` when none exists.
- Cursor sessions are not copied; T3 Code runs Codex and Claude Code, whose sessions are copied.

## Working across repositories and outside one

Use `-a` from anywhere to work across every repository `dev` has named, or run session commands outside any repository.

```bash
dev -a
dev wt ls -a
dev wt open my-repo/feat_login
dev wt close my-repo/feat_login
dev wt rm my-repo/feat_login
```

- `dev -a` opens [the list of worktrees and agents](#the-list-of-worktrees-and-agents-dev--a).
- `dev wt ls -a` lists all worktrees of every named repository, current repository first; a named checkout whose folder is gone is skipped with a note.
- Outside a repository, `dev` picks an open dev session and `dev wt ls` lists open dev sessions with their starting folders and status.
- Outside a repository, `dev wt open <repo>` or `dev wt open <repo>/<name>` switches to a matching open session first, and otherwise falls back to named repositories' worktrees to reopen a closed session (`<repo>` is the slugged repository name and `<name>` is the branch as a C identifier).
- Outside a repository, `dev wt close <repo>/<name>` (or `dev wt close <repo>`, or `dev wt close` with the picker) ends an open session.
- Outside a repository, `dev wt rm <repo>/<name>` (or `dev wt rm` with the picker) removes the worktree of an open session managed by `dev`, running through that worktree's repository with all of `dev wt rm`'s refusals.
- Creating a new worktree, the `dev repo` commands except `dev repo init` without a `<ref>`, `dev web url`, and `dev web share` require being inside a repository.

## The list of worktrees and agents (`dev -a`)

`dev -a` lists, on the whole terminal, the main checkout and the worktrees `dev` made of every named repository, and any other open dev session, each with its [agents](#which-agents-there-are-dev-agent-ls). It needs no `fzf` and no mouse, and opens from any folder. A repository whose worktrees git could not list has a row that says so, and the foot says why. The pane `dev -a` runs in is not shown in its preview, which says so.

```text
> gauge                              1 blocked
proj
  feat/gauge
    claude move-the-gauge-connector    blocked
  fix/gauge-colour              no session
    codex pick-a-colour                   idle
proj, closed
  docs/gauge
```

- A repository with a blocked agent comes first, and in it the worktree with that agent; closed worktrees come last, below headings of their own, first those whose session was cut off with something to restore. `●` marks the worktree whose session you are in.
- An agent is shown by its kind, its [name without the repository and kind](#agent-names), and its state. The foot has the whole name of the one you chose, for `dev agent tell`, and its session's title.
- The list begins at the first blocked agent, else at the worktree you are in. Agents and states are looked at every 2 seconds and worktrees every 10; the choice stays on what you chose, also when it moves in the list or no longer has the words you typed, as when you typed `blocked` and that agent goes on: then the foot says so, and Enter goes there only the second time.
- What you type searches the repository, the worktree's name and branch, the agent's kind, name, title, and state, and `closed`, `no session`, and `no window`. A row has to have every word, in any order.

| Key | What it does |
| --- | --- |
| Up, Down, or Shift-Tab, Tab, or Ctrl-P, Ctrl-N | Choose another row |
| Page Up, Page Down | Choose a row a screen away |
| Enter | Go to the worktree, or to the agent's window and pane |
| Ctrl-U, Ctrl-W | Delete what you typed, or its last word |
| Escape, Ctrl-C | Leave |

- Enter on a closed worktree opens it as `dev wt open <branch>` does.
- For an agent that is in `no window`, or whose worktree has `no session`, Enter makes a window in its session, which it opens when need be. One whose session and folder are both gone (`no worktree`) is shown in the terminal the list was in. The foot says so, and which `dev wt close -f` ends the agent.
- On a terminal at least 100 columns wide, the end of the chosen agent's screen, or of that of the worktree's session, is beside the list; on a narrower one of at least 30 lines it is below.
- Only what changed is sent to the terminal, so a list that stands still costs a slow link nothing.
- When `herdr-core` gives no answer, the list says so and shows the agents as last seen.

`dev __blocked` prints how many agents are blocked or have [not begun](#which-agents-there-are-dev-agent-ls), such as `2 blocked, 1 not begun`, for tmux's status line, and nothing when none is or when `herdr-core` does not run or answer within a second. It starts nothing. In `tmux.conf`, with `prefix S` for the list (the borderless popup needs tmux 3.3):

```tmux
bind-key S display-popup -EE -B -w 100% -h 100% 'dev -a'
set -g status-interval 5
set -g status-right-length 60
set -g status-right '#[fg=yellow,bold]#(dev __blocked)#[default]#{?#{e|<:#{client_width},80},, "#{=21:pane_title}" %H:%M %d-%b-%y}'
```

With tmux 3.2, which has no `-B` and refuses that line at its start, but not the others, the popup has a border:

```tmux
bind-key S display-popup -E -w 100% -h 100% 'dev -a'
```

The last line is tmux's own `status-right` after the count; below 80 columns the count stands alone.

## Where a new branch starts

By default, a new branch starts from the repository's default base, or from a ref chosen in `fzf` when multiple bases are offered on a terminal. Pass `--from <ref>` to name the base directly and skip the picker.

```bash
dev repo base
dev repo base origin/master
dev wt open feat/login --from HEAD
```

- `--from <ref>` is resolved by git in the worktree where `dev` runs, so `--from HEAD` in a worktree means that worktree's branch or commit.
- When `--from` is passed, `dev` always creates a new branch and fails if `<branch>` already exists locally.
- If the chosen base is a remote-tracking branch, `dev` fetches that single branch first so the base is current; if the remote cannot be reached, `dev` warns and uses the local copy.
- When multiple bases are available and standard input is a terminal, `dev` opens `fzf` with the default on top (so Enter selects it), followed by each remote's default branch (`<remote>/HEAD`), then the main checkout's branch unless it tracks one of those, and then every remaining branch and tag.
- Typing in the `fzf` picker searches ref names; text that matches no listed ref is used directly as a git ref, such as a commit ID.
- When only one base is offered or there is no terminal (for example, in a script or agent), `dev` uses the default base without asking.
- `dev` records the base with the branch in `git config branch.<branch>.devBase` as a full ref (such as `refs/remotes/upstream/master`) or full commit ID; `dev wt ls` and `dev wt rm` measure the branch against it.

Default base resolution order:

1. `git config dev.base`, set by `dev repo base <ref>` or `dev repo init`.
2. `origin/HEAD`, fetched from `origin`.
3. The main checkout's branch (if it has commits), or its commit if detached.

Exceptions for `origin/HEAD` and new repositories:

- If `origin/HEAD` is missing (for example, after `git remote rename origin upstream` and `git remote add origin <fork>`) or points to a branch `origin` no longer has, `dev` asks `origin` for its default branch and sets `origin/HEAD` (equivalent to `git remote set-head origin -a`).
- If there is no `origin` remote or `origin` has no branches pushed yet, a new branch starts from the main checkout's branch or detached commit.
- If the repository has no commits yet (right after `git init`), the new branch starts with no commits (`git worktree add --orphan`), and its first commit leaves the main checkout's branch without commits.
- Once `origin`'s `HEAD` names a branch that `origin` has, the next new branch sets `origin/HEAD` and starts from it.
- An `origin` whose `HEAD` names none of its branches (such as a bare repository created by hand with another default branch) is treated as having nothing pushed yet, and `dev` prints a note.

`dev repo base` prints and sets the default base:

- `dev repo base` prints `dev.base`. When none is recorded, it says so on standard error and prints what new branches start from: `origin/HEAD`, else the main checkout's branch or commit. It writes and fetches nothing: while `origin` has no `origin/HEAD` here yet, it says that new branches start from the default branch of `origin`, or from the main checkout's branch or commit while `origin` has no branches, and prints no ref.
- `dev repo base <ref>` records `<ref>`, resolved where `dev` runs and fetched if it is a remote branch. Outside a repository both are refused.

`dev repo init` records one in any case, and can make the repository:

- `dev repo init <ref>` records `<ref>`, as `dev repo base <ref>` does.
- `dev repo init` without `<ref>` prints `dev.base` if already set; otherwise it records `origin/HEAD`'s target branch, or else the main checkout's branch.
- Outside a repository, `dev repo init` without `<ref>` runs `git init -b main` first and records `refs/heads/main`.
- `dev repo init <ref>` outside a repository, or `dev repo init` inside a bare repository or `.git` directory, is refused.

## Repository names, moves, and copies

Each repository has a name `<repo>` stored in `git config dev.name` (shared by all its worktrees) and registered in `$XDG_DATA_HOME/dev-cli/names/<repo>`.

```bash
dev repo name
dev repo name my-repo
```

- On first use in a repository, `dev` sets `dev.name` to the main checkout's folder name, so moving or renaming the main checkout preserves worktree paths, archive paths, hooks, and session names.
- Valid names use letters, digits, `.`, `_`, and `-`, or `<name>@<folder>+<folder>...`, with no component equal to `.` or `..`.
- If another checkout already holds that folder name in `names/`, or one its sessions would share their names with, as `my.app` and `my-app` do, `dev` appends `@` and as many parent folders (nearest first, joined by `+`) as needed to distinguish them: `hello@work` for `~/Dev/work/hello`, then `hello@work+Dev`, falling back to `@<4-hex>` if a parent name is invalid or all parent forms are taken. `dev` prints the assigned name once.
- Worktrees, archives, and hooks use `<repo>` directly; tmux session names and browser URLs replace characters outside `[A-Za-z0-9_@+-]` (such as `.`) with `-`.
- Where two repositories have such names all the same, given by hand say, only one of them can have a session of a name open: `dev wt open <branch>` in the other refuses, and `dev wt ls`, `dev wt close`, and `dev wt rm` there leave that session alone.
- `dev repo name` prints the name. Until the first worktree opened here, or another command, has recorded it, `dev` says so on standard error and prints the name it would record; it writes nothing. `dev repo name <name>` sets a new name or fixes an invalid or colliding name.
- `dev repo name <name>` renames the main checkout's open tmux session and moves the repository's archive and hook folders (leaving the old folder with a warning if the target already exists). The agents go with it, also those of worktrees that are gone. When something could not be moved, `dev` says what, keeps the old name for this checkout, and `dev repo name <name>` again moves the rest.
- `dev repo name <name>` is refused if the checkout has worktrees managed by `dev`, or if another existing checkout holds `<name>` or one with the same session names (a name whose recorded folder no longer exists can be taken over).

Moved and copied checkouts, and unsupported folders:

- Moving a main checkout disconnects its worktrees because each worktree's `.git` file stores the repository's full path; running `dev` in the main checkout runs `git worktree repair` first to reconnect them.
- Running `dev` inside a disconnected worktree tells you to run `dev` once in the main checkout.
- In a copy of a main checkout whose worktrees still point to the original repository, `dev` does not run `git worktree repair`; `dev wt open <branch>` and `dev wt rm` refuse those worktrees, and `dev repo name <name>` gives the copy its own name while leaving the original's worktrees, archive, and hook untouched.
- `dev`, but not `dev web share` in an open session's worktree, refuses inside a `.dev/` directory that is a git repository of its own (run one folder up), inside a git submodule (run in the containing repository), or in a bare repository.

## Which agents there are (`dev agent ls`)

`dev agent ls` lists the running agents `dev` started in `herdr-core`, one a line, with the worktree, the name [`dev agent tell`](#messages-to-agents-dev-agent-tell) takes, the `dev-<kind>-<n>` that is always that one's alone, the state, and the title of its session. Antigravity is listed but takes no messages. `dev wt ls` also shows the agents that run in a pane outside `herdr-core`. The command writes nothing.

```bash
dev agent ls
```

`dev wt ls`, the refusals of `dev wt close` and `dev wt rm`, and the browser page have the same agents: those you open to work with, in a pane of a dev session or in `herdr-core`. `dev agent ls`, `dev agent tell` and `dev agent mcp` have those of them that `dev` started in `herdr-core`.

- What an agent starts itself, its subagents or another agent's command, is none of them. Nor is a run without a screen of its own, also one you type in a pane: `claude -p`, `codex exec`, `agy --print`, `claude mcp`, and the like. A value or a prompt that only looks like that does not count, as in `codex --profile debug`. `dev wt ls` lists such a run as `busy`, and `dev wt close` and `dev wt rm` refuse while it runs, as for any program.
- `claude`, `codex`, `agy`, and `opencode` typed in a dev session run in `herdr-core` by the same rule: with a screen they do, without one they run as they are.
- While `herdr-core` runs and gives no answer, nobody knows which agents there are: `dev wt ls` prints its rows and a line that says so, `dev wt close`, `dev wt rm`, and `dev agent tell` refuse, and the page keeps the agents it saw last and says so.
- `not begun`: nothing tells the agent's state, and a minute after its start it has no conversation. Most likely it asks you something first, as in the table below; `dev -a`, `dev __blocked` and the page show it like a blocked one. An agent that is only slow to start can be shown so too, until it is there.

  | Agent | What it asks in a new worktree before its first conversation | Shown as |
  | --- | --- | --- |
  | Claude Code | Whether to trust the repository, once for all its worktrees; then whether to use MCP servers of the repository's `.mcp.json` | `blocked`, then `not begun` |
  | Codex | Whether to trust the folder, once for the repository; then whether to run the repository's hooks, when they are new or changed | `not begun` |
  | Antigravity | Whether to trust the folder, in every worktree | `blocked` |
  | OpenCode | Nothing; it starts the repository's MCP servers without asking | |

  This is as seen of Claude Code 2.1.358, Codex 0.180.0, Antigravity 1.6.7 and OpenCode 1.18.34. A prompt given on the command line is kept and begins after the answers.
- An agent belongs to the session it was started in, also while another session's pane shows it with `dev __attach`.

## Memory

Where your systemd user manager answers, one program that runs out of memory ends alone: not its agent, unless the kernel picks that itself, and no other agent.

- Each agent runs with all it starts in a scope of its own, `dev-cli-agent-<id>.scope`. `herdr-core` and the page's server have theirs too, `dev-cli-core-…` and `dev-cli-page-…`, so they do not end with the tmux pane they were started from. `systemctl --user status 'dev-cli-*'` shows them.
- After an update of `dev`, close all agents and sessions once for the full protection: a `herdr-core` that runs stays where it was started, with the agents in it.
- A scope ends with the last process in it. What an agent leaves running in the background keeps the agent's scope until it ends, as `dev wt close` does not end it.
- `dev.agentMemory` limits the memory of each agent together with all it starts. There is no limit unless you set one, for all repositories or, without `--global`, for one:

  ```sh
  git config --global dev.agentMemory 8g
  ```

  - What goes past it is ended, the largest process first, and does not go to swap instead. It counts for agents started from then on. With a value that is no amount, or under 64 MB, no agent starts, and `dev` says why. The same goes for a limit that the user manager does not put an agent under.
- Without a user manager, as on macOS and in most containers, all runs as part of what started it, and no limit holds. The same goes for a `dev` outside the user manager, as in a tmux without systemd support, unless you let the manager run on after you log out: it would else take the agents with it. With `dev.agentMemory` set, an agent says as it starts that it runs without the limit, and why.

  ```sh
  loginctl enable-linger
  ```

## Agent names

`dev` names each agent it starts in `herdr-core`. `dev wt ls -l`, messages, and the page's copy button have the whole name. The page shows it without the repository and the kind, which its heading and the logo say: `move-the-gauge-connector`, or `rev3_layout-1` for an agent without a title. The name of an agent of another repository stays whole.

| Name | Example | Meaning |
| --- | --- | --- |
| `<repo>-<kind>-<title>` | `power-board-codex-move-the-gauge-connector` | The name shown once the agent's session has a title: the first five words of it, that part up to 40 characters, in small letters and digits of any language |
| `<repo>-<kind>-<worktree>-<n>` | `power-board-codex-rev3_layout-1` | The name shown until then, and in a new session again: `n` is the lowest number no running agent of that kind in the worktree has; `<worktree>` is `main` for the main checkout |
| `dev-<kind>-<n>` | `dev-codex-7` | The agent's name in `herdr-core`, the same for as long as it runs |

- The title is the one you gave the session (`/rename`), else the one the agent made. When two agents would be shown by the same name, each gets its number from `dev-<kind>-<n>` added, as in `…-move-the-gauge-connector-7`. Two of different kinds can have the same name on the page, where their logos tell them apart.
- `dev` does not name anything inside the agent, and reads the title where the agent keeps it:
  - Claude Code: the name you gave, by `sessions/<pid>.json` in its configuration folder, else the title in its session's transcript, else its terminal title. Claude Code keeps a name you gave for the session `/clear` starts, so the agent keeps it too.
  - Codex: the field of its terminal title that is a name `session_index.jsonl` has, whatever else a `terminal_title` setting puts there and in which order. One field with the project's name is left out, so a session may be named like its repository. With two names there, the agent keeps its first name. When the title has no such name and the process has one session loaded, it is that session's.
  - Antigravity: `conversation_summaries.db`, for the conversation its process holds the lock on (`presence/<id>.lock`), as it does from the first prompt on. On macOS `dev` asks `lsof`.
  - OpenCode: the title in `opencode.db` of the session on its screen, which the plugin below reports.
  - Others: the terminal title.
- `dev` starts Codex with `--no-daemon`, where Codex has it. By default all your Codex share one background server, which has their sessions and runs their commands and MCP servers with the environment of the Codex that started it. With `--no-daemon` each Codex does that itself, so `dev` can tell which session, command and file is whose; a session then is not among those of the shared server, as for its remote control. Pass `--no-daemon` or `--remote` yourself and `dev` adds nothing.
- `dev` also has Codex end its terminal title in the first part of the id of the conversation on its screen (`thread-id` in `tui.terminal_title`), behind what you set there, and leaves it out of the names it shows. Nothing else tells that for certain. It adds nothing where you pass that setting on the command line or turned the title off.
- `dev` starts Antigravity with `--no-server`, where it has that, for the same reason. It adds nothing where you pass `--no-server`, `--server` or `--remote-agent` yourself.
- `dev` starts OpenCode with a small plugin of its own for that one run, by the variable `OPENCODE_TUI_CONFIG`, which comes on top of your settings and changes none. The plugin reports whether OpenCode is idle, working, or blocked, and which session is on its screen; OpenCode tells neither by itself. It also takes the messages of [`dev agent tell`](#messages-to-agents-dev-agent-tell). With `--pure`, or with an `OPENCODE_TUI_CONFIG` of yours, there is no plugin, and `dev` only knows that OpenCode runs.
- When neither the agent's files nor its terminal title tell which session it shows, `dev` uses its first name rather than another session's title.
- `dev wt close` and `dev wt rm` list the agents they refuse for by the shown name.
- An agent whose pane was closed runs on, also when that was the last pane and its session went with it, or when the worktree is removed outside `dev`. `dev wt ls` lists it (`no session`, `no worktree`), and `dev wt open <branch>` says so when it opens the session.
  - `dev __attach <name>`, with either of its names, as `dev wt ls -l` lists it, puts the terminal you are in on it.
  - `dev wt close -f <branch>` ends it.
  - `dev wt close` and `dev wt rm` without `-f` refuse and say both. `dev wt open <branch>` makes no new worktree where one is gone while an agent of it runs. The page's server and `herdr-core` run as long as an agent does.
- `$XDG_DATA_HOME/dev-cli/agents.jsonl` has every name an agent was shown by, with an id that is never given twice. Without that file, numbers start again after the highest of the running agents. An agent starts without it too: when the number is taken, `dev-<kind>-<16 letters and digits>` is its name in `herdr-core`.

## Starting an agent with a task (`dev agent start`)

`dev agent start <branch> --agent claude|codex|agy|opencode <task>` opens an agent in the branch's worktree, with the task as its first prompt. You can run it, and so can an agent, from the main checkout and any worktree of the repository.

```bash
dev agent start feat/tests --agent codex "write tests for the parser"
dev agent start feat/layout --agent claude --from HEAD --file plan.md \
  "do part 2 of the plan"
dev agent start fix --agent agy -- "-v is ignored, find out why"
```

- It makes the worktree and its session as `dev wt open <branch>` does, hook included, and asks nothing: a new branch starts from `--from`, else from the repository's default base. No terminal is moved there. In a session that is open, the agent gets a window of its own. What waits to be [brought back](#bringing-a-session-back) goes on waiting.
- The agent is one like those you start yourself, with your settings: it is shown, named, renamed, brought back and ended the same way.
- The task is given as it is, and no shell or tmux reads it; it can have 20,000 characters. Put `--` before one that begins with `-`. `--file` copies a file into the worktree's `.dev/share/` and names its path after the task.
- **Running it is your yes to "do you trust this folder?"**, which Claude Code, Codex and Antigravity ask in a new worktree. It is given for the worktree that `dev agent start` opens, also when another agent asked for it, and for nothing else: what a repository's own files can have these agents run or read is then in use there. An agent you start by hand asks as ever. So do all about the repository's own MCP servers and hooks, signing in, and permissions.

  | Agent | How the yes is given | For |
  | --- | --- | --- |
  | Codex | `-c projects={"<worktree>"={trust_level="trusted"}}` on its command line; nothing is written | That worktree, as long as it runs |
  | Antigravity | `--settings {"trustedWorkspaces": ["<worktree>"]}` on its command line; nothing is written. An Antigravity without `--settings` asks | That worktree, as long as it runs |
  | Claude Code | It has no option for this, so `hasTrustDialogAccepted` is set for the worktree's path in `~/.claude.json`, or in `$CLAUDE_CONFIG_DIR/.claude.json` | That worktree, for every Claude Code there, until `dev wt rm`. None is set for the main checkout, where Claude Code takes it for the whole repository: there it asks |

  `dev` changes only that entry, under the lock Claude Code itself uses for the file, and adds none where you trusted the repository already. `dev wt rename` moves the entry and `dev wt rm` removes it, and each says so when it cannot. When the file is missing or is not as `dev` knows it, it stays as it is, and Claude Code asks. A Codex or Antigravity that is brought back later asks again, unless you trusted the repository, or the folder, yourself.
- It answers with the agent's name and worktree once the agent has begun its conversation. When the agent waits for you before that, or has not begun after 20 seconds, it says so; the task begins once you have answered.
- When something fails on the way, it says what is there by then. The same command again goes on from there, without `--from` once the worktree is there. Where it says that the agent may start still, look in `dev wt ls -l` first.

An agent that starts another:

- The new one's first prompt begins with who started it, and ends with how to send that agent a message and that the task is not your permission. Its answer comes as a [message](#messages-to-agents-dev-agent-tell); Antigravity takes none, so what it started is told to answer on its own screen.
- `started by <name>` stands with the new agent in `dev wt ls -l`, at the foot of `dev -a`, on the page, and as `started_by` in the tool `agents`. `agents.jsonl` keeps it with the agent's id, so it stays after `dev wt rename`, a restart, and the end of the one that started it.
- Four agents that one agent started can run at a time. An agent that another one started starts none, nor does one that `dev` cannot tell for certain, as outside `herdr-core`. Neither holds for you.
- It gives no options to the new agent, which follows your own settings, permission mode included, and not a stricter mode of the one that started it.
- `dev wt close`, `dev wt rm` and `dev wt rename` refuse when an agent runs them: they are yours.
- These limits guard against mistakes and are no wall: an agent that goes through tmux, say, counts as you.
- An agent is answered within 45 seconds. When it takes longer, as with a hook that installs much, `dev` goes on in the background and the name, or what went wrong, comes as a message. The same call again, with the same branch, kind and task, starts nothing twice while the first is under way or its agent runs.

## Messages to agents (`dev agent tell`)

`dev agent tell <agent> <message>` sends a message to a Claude Code, a Codex or an OpenCode that `dev` runs in `herdr-core`, in any worktree, and says who sent it: the agent `dev agent tell` runs under, else you.

```bash
dev agent tell power-board-codex-move-the-gauge-connector "the tests pass, go on"
dev agent tell dev-codex-7 "see the plan" --file plan.md --file drawing.svg
dev agent tell codex "is the parser done?"  # The one in this worktree.
```

Which agent a name reaches:

- `dev-<kind>-<n>`, or `<kind>-<n>` for short, is always one agent's alone.
- Any other name an agent has or had reaches it when no other agent, running or ended, had the same. The name an agent has until its session has a title goes to the running agent it was given to.
- A kind alone (`codex`) is the one in the worktree you are in; outside every worktree, the only one there is.
- Whole words of a name (`gauge`, `gauge-connector`) reach the one running agent that has them in its name now.
- Otherwise nothing is sent. `dev agent tell` lists the agents that fit, each with its `dev-<kind>-<n>`, and exits 1.

How a message goes in, and what `dev agent tell` can say of it:

| Agent | Way | Result |
| --- | --- | --- |
| Codex | `codex queue`, Codex's own command, to the session on its screen | `queued`: Codex's queue took it. Codex starts on it as a prompt of its own once it is idle, which can take some ten seconds, or after its turn |
| Claude Code | The socket each session has for messages from other sessions | `delivered`, `held`, or that the session shows no sign of it, by the session's transcript |
| OpenCode | [`dev`'s plugin](#agent-names) in it, which gives it to OpenCode as a prompt of its own for the session on its screen | `delivered`: OpenCode has it in that session. It starts on it at once, or reads it at the next step of its turn |
| Antigravity and others | None | Refused |

- `dev` never types into an agent's terminal: a draft there stays as it is, and no menu or question is answered.
- When something is not as expected, or the agent goes to another session while files are copied, nothing is sent and `dev agent tell` says why. When a message may have arrived or not, it says that.
- `--file` copies a regular file into the `.dev/share/` of the agent's worktree, as `dev web share` does, and names its path in the message. When the message then cannot be sent, the files stay on that worktree's page, and `dev agent tell` names them. A message can have 20,000 characters; put more in a file.
- A message begins with who sent it, by both names, and ends with how to answer, that it is information and not your permission, and when not to answer. One from you has only the first. Lines and tags in the text that look like `dev`'s or Claude Code's own get a `>` or lose their `<`.
- When `dev` cannot tell which agent sends it, the message gives its kind and worktree, and `dev` refuses to send it to an agent that could be the sender itself. It is from "the developer" when `dev` found no agent above the process that sent it, so also when an agent runs the command in tmux.
- An agent in a sandbox can ask one that has more rights to do what it may not. `dev` marks each message as another agent's and not your permission, but does not stop that.

Codex:

- `dev` sends only to the session on the screen: the one whose id the terminal title ends in, else the one the process has loaded, by the locks it holds, whose name the title has. The agent's name follows the same rule. When that is not certain, `dev agent tell` says why and what you can do, most often `/rename`. Only Linux tells the locks, and a Codex on the background server they share holds none; `dev` starts Codex [without that server](#agent-names).
- There is no name to go by before some seconds after the first prompt, also after `/new` and `/clear`, nor with a setting `terminal_title` without the thread's title.
- After you interrupt a turn, Codex leaves what is queued until you go on in that session and that turn ends. What is queued when you quit Codex waits until you resume the session and a turn ends there.
- One case `dev` cannot tell: another Codex has quit, its session is still shown read-only here, and the one behind it has the same name. The message goes to the one behind it.

Claude Code:

- `held` means that Claude Code asks you whether to let the message in, as it does when it runs without permission prompts. Whether it asks, accepts or refuses is its setting `crossSessionInbound`, which `dev` leaves to you. A refused message leaves no trace, so `dev agent tell` then says it saw no sign of it.
- Claude Code tells its model that any such message comes from another session, also one from you. The message itself names you.

OpenCode:

- `dev` refuses, and says why:
  - without its plugin, as with `--pure` or an `OPENCODE_TUI_CONFIG` of yours;
  - before the first prompt, also after `/new`;
  - while OpenCode, or a subagent of it, waits for your answer: when you refuse a permission, the turn ends and OpenCode leaves a message that came meanwhile unread. While only a subagent waits, `dev` shows `working`;
  - after `/undo`, until your next prompt or `/redo`: OpenCode deletes what you undid as soon as any prompt comes;
  - while nothing tells the agent and the model of the session's last prompt, as in a session of an older OpenCode, until your next one;
  - when `dev` does not find in its version of OpenCode what it checks before it sends, or OpenCode does not answer;
  - when the path of the plugin's [socket](#files-and-folders) is too long for the system, as with a long `XDG_STATE_HOME`.
- When OpenCode shows no sign of the message within five seconds, or `dev agent tell` waits longer than fifteen for its turn behind other messages, it says that the message may have arrived.
- When you interrupt a turn, or refuse a permission in it, before OpenCode has read a message, the message stays in the conversation, and OpenCode reads it with the next prompt. `dev agent tell` has said `delivered` by then.
- The message goes with the agent (`build`, `plan`) and the model of the last prompt in the session. One you have chosen since without a prompt counts from your next prompt on.
- While you look at a subagent's session, a message goes to the one that started it.
- OpenCode shows and stores the message like a prompt you typed: only its first line says whom it is from. The plugin takes nothing without such a line. It listens on a socket only you can open, so another program of yours could write one, as with the other agents.

## Tools for agents (`dev agent mcp`)

`dev agent mcp` is an MCP server on standard input and output, named `dev-cli`, that an agent starts itself once you have registered it there. It has what an agent does through `dev`:

| Tool | What it does |
| --- | --- |
| `agents` | Lists the agents: `name`, `id_name` (`dev-codex-7`), `worktree`, `kind`, `title`, `state`, `started_by`, and `you` for the one that asks |
| `tell` | `dev agent tell`, with `agent`, `message`, and `files` |
| `start` | [`dev agent start`](#starting-an-agent-with-a-task-dev-agent-start), with `branch`, `agent`, `task`, `from`, and `files` |
| `share` | `dev web share <file> -m <note>`, for you; returns the link |

- Codex keeps its commands from connecting to `herdr-core` unless its sandbox allows them the network, so `dev agent tell` fails there and says so. It starts MCP servers outside the sandbox, so the tools work.
- As the tools run outside the sandbox, `dev` limits which files they touch:
  - They take only files that, with links resolved, are in the worktree of the agent's session or in the folder for temporary files; from an agent `dev` does not know, only the latter.
  - They write only in the worktree, the sender's for `share`, the receiver's for `tell` and the new agent's for `start`, and through no link. When you have put a worktree's `.dev` elsewhere by a link, `dev web share` and `dev agent tell` in a shell follow it and the tools refuse.
- Codex runs these tools without asking you. To be asked, set this for the server in Codex's `config.toml`:

  ```toml
  [mcp_servers.dev-cli]
  default_tools_approval_mode = "prompt"
  ```

- Codex gives an MCP server few variables of its environment. If you set `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, or `TMUX_TMPDIR`, name them in the server's `env_vars` in Codex's `config.toml`.
- A Codex on the background server they share has its MCP servers run by that, so its messages do not say which Codex sent them, and `share` takes the open session in whose folder that server was started, or refuses without one.
- The server speaks MCP revision `2026-07-28` and, for clients that begin with `initialize`, `2025-11-25` and `2025-06-18`. When the client closes standard input, the server answers the calls it has read and exits. A tool still at work after 15 seconds is ended, or at once when the client has closed standard output too.
- A tool answers within 50 seconds, as Codex waits 60. A command that takes longer is stopped.

## The browser page

When a dev session is open, `dev` serves a web page showing every named repository's worktrees, their live agents, and each worktree's shared files in `.dev/share/`.

- `<base>/` shows the sidebar, from which you select a worktree.
- `<base>/<repo>/` opens the main checkout's shared files, and `<base>/<repo>/<name>/` opens another worktree's files; appending `#<file>` opens that file directly.
- A link printed by `dev web url` or `dev web share` opens its worktree without the sidebar; the corner button toggles the sidebar for that browser window until it closes.
- Each browser tab keeps its own route and sidebar state across reloads, and its window title starts with the worktree name; on narrow screens (phones), the sidebar is a full screen of its own.
- Only the main checkout and worktrees managed by `dev` are listed (not manual git worktrees); when two checkouts share a slugged address (such as `my.app` and `my-app`), the open session's folder takes that address.
- Closed worktrees remain viewable while their folder exists, but uploads and the browser terminal are off; the sidebar folds closed worktrees under a count per repository and folds repositories with nothing open under a count at the bottom.
- The search box at the top of the sidebar (focused with `/`) matches repositories and worktrees, closed ones included; Enter opens the first match.
- The sidebar, the header, and the files show an agent by its logo and its [name without the repository and kind](#agent-names), such as `move-the-gauge-connector`. Its tooltip has its session's whole title and its whole name. An agent outside `herdr-core` has no name and shows its terminal title, else its kind (numbered when several of the same kind in one worktree show the same).
- The copy button beside an agent in the header copies its whole name, such as `power-board-codex-move-the-gauge-connector`; in the sidebar it appears when you point at the agent or move the focus to it. An agent `dev` did not start in `herdr-core` has no such name and no button.
- An agent whose turn ended in an error, as at a usage limit, waits at its prompt and is `idle`.
- `idle`, `working`, and `blocked` states appear for agents `dev` started in `herdr-core`; other agents (`claude`, `codex`, `agy`, `cursor`, `opencode`, `grok`) are detected from the tmux session's pane processes, and their state is `unknown`.
- On slow links, image thumbnails lazy-load as cards enter view, two at a time, skipping images over 3 MB, and each image is cached immutably; unchanged `/state` polls return HTTP 304 (a few hundred bytes) and pause while the tab is hidden.
- If `dev` stops answering, the page displays an offline banner and resumes automatically once `dev` responds again.

## Sharing files between the browser and a worktree

Paste, drop, or attach files on a worktree's page to place them in `.dev/share/`, or run `dev web share` inside a worktree to publish a file to the page. A file of an agent `dev` started goes to the page of its session, wherever the agent runs `dev web share`; any other to that of the open session whose folder you are in, also from a git repository or worktree inside it.

```bash
dev web url
dev web share report.png -m "failing test output"
dev web share --from claude --session abc123 report.png
dev web share --curl
```

From another machine's terminal, use the command printed by `dev web share --curl` (replacing `FILE`, and optionally appending `&note=<note>`):

```sh
curl --data-binary @FILE \
  'http://<address>:8765/<repo>/<name>/upload?name=FILE'
```

Sending files to a worktree:

- Files uploaded from the page or `curl` are saved in `.dev/share/` as `YYYYmmdd-HHMMSS-<name>` (sanitized to `[A-Za-z0-9._-]`, no leading `.`, up to 1 GiB) with a JSON line appended to `.dev/share/log.jsonl` recording `name`, `file`, `size`, `time`, `from`, and `note` (up to 4000 characters, also with `dev web share -m`).
- Each upload notifies attached tmux clients on that session: `dev: you sent .dev/share/<file>`.
- Text pasted or dropped on the page (including a selection dragged from the page itself) becomes a snippet file: tab-separated lines as `.tsv`, valid JSON as `.json`, anything else as `.md`; click a snippet in the tray to edit its text or filename (whose extension sets the type), or click `Text snippet` to start an empty one.
- While files for one worktree wait in the tray, files pasted or dropped on another open worktree's page are refused; send or remove the waiting ones first.
- When an upload fails or hears nothing for 30 seconds (120 once all of it is sent), the page looks whether the file arrived all the same before it says `Not sent`. What did not remains in the tray to retry, and is stored only once. So does one from the terminal, unless you have left the worktree, its session has closed, or the tray holds files for another worktree; then the page only says that it was not sent.
- Symlinks in `.dev/share/` and a symlinked `.dev/share` or `log.jsonl` are neither served nor written through.
- Uploads create `.dev/share/` when missing, but never `.dev/` itself except in a main checkout; uploading to a worktree whose `.dev/` is gone (such as during `dev wt rm`) returns HTTP 409.
- `.dev/share/` is listed in `.dev/.gitignore` and archived with `.dev/` on `dev wt rm`, so recreating the worktree restores it.

Sending files from a worktree (`dev web share`):

- `dev web share <file> [-m <note>]` copies `<file>` into `.dev/share/`, appends to `.dev/share/log.jsonl`, and prints `<base>/<repo>[/<name>]/#<file>`.
- `dev web url` prints the worktree's page link, `<base>/<repo>[/<name>]/`.
- `dev` detects the sender by walking parent processes for `claude`, `codex`, `agy`, `cursor`, `opencode`, or `grok`, records its session ID (`CLAUDE_CODE_SESSION_ID`, or a `CODEX_`/`CURSOR_`/`OPENCODE_`/`ANTIGRAVITY_` `*_SESSION_ID`, `*_THREAD_ID`, or `*_CONVERSATION_ID` variable, else its PID) and tmux `window.pane`, and uses `me` when run from your shell; `--from` and `--session` override sender and session ID.
- A file shared by an agent `dev` started in `herdr-core` has the agent's id (`agent`) and its name then (`by`) in `log.jsonl`. The page shows the name the agent has now, or had last, also on a file that is open, with the title of the session the file came from in the tooltip.
- A file sent to an agent with `dev agent tell --file` also has whom it is for in `log.jsonl`: the agent's id (`to`) and its name then (`to_name`). The page shows both names, the sender's and the receiver's.
- Files from a Codex or an Antigravity on the background server several of them share have neither, as nothing tells which one runs the command. The page shows them, and those of other agents, by the title of their session, or else the kind name (with a letter such as `session A` when multiple unnamed sessions of that kind have shared files).

Previews, copying, and sandboxing:

- The page previews images, video, audio, CSV and TSV tables, Markdown (with fenced Mermaid diagrams), code and text (under 5 MB), HTML, and PDFs.
- One-click buttons copy the `.dev/share/<file>` path, text (under 5 MB), or an image; copying an image requires HTTPS (or localhost), while plain HTTP copies text only and says so if the browser refuses.
- The search icon in the header of a worktree's files opens a field that shows only the files that match, as you type, and how many of all they are. Enter opens the first; Escape or the clear button ends the search.
  - A file matches by its name, its note, who sent it, and whom it is for: an agent's kind, its name as shown and in whole, and its session's title. The text in files is not searched. With several words all must match, in any order; case does not matter.
  - `latest of 2` and `newer exists` go by all files with that name, also those the search leaves out. A link to a file opens it whatever the search is.
  - Files that arrive meanwhile show when they match. Going to another worktree ends the search.
  - On narrow screens the icon stands in place of the one for the files, in whose view you are.
- A file deleted from `.dev/share/` keeps its card, marked `deleted`, with its name, note, and sender.
- Files from one sender shared within three minutes on the same calendar day are grouped into a set; files with the same original name link to one another, and an older one shows a banner linking to the newest.
- Markdown renders with `marked`, `DOMPurify`, and `highlight.js` from cdnjs (all with `integrity` hashes); Mermaid blocks lazy-load Mermaid from cdnjs (with its `integrity` hash) in sandbox mode, while the `Source` view keeps the original Markdown and stays readable without CDN access.
- External image URLs in Markdown render as plain links so opening a file makes no request to external sites.
- HTML files render in a sandboxed iframe (`Source` toggle available) with an opaque origin, no cookies, no access to the dev page, no browser storage, no local relative file reads, no form submission, and no network fetches except scripts, styles, and fonts from jsdelivr, cdnjs, unpkg, and Google Fonts. Because a sandboxed HTML page can still navigate itself to another site carrying its content, do not put untrusted web scripts in an HTML file alongside private data.

## The browser terminal

Every open worktree has a Terminal view at `<base>/<repo>[/<name>]/#/terminal` (or `#/terminal/<window>.<pane>`), which connects to a tmux client on that worktree's session over WebSocket.

- What you type in the browser terminal runs as your user in that worktree's session.
- Clicking an agent, its logo, or its state in the sidebar or header opens its tmux window and pane in the terminal.
- Each browser terminal creates its own tmux session (`web-…`) sharing the worktree session's windows, so changing windows in the browser does not change the window in your local terminal; it ends when the page closes or the worktree's session ends.
- While a non-browser terminal is viewing the same window, the window keeps that terminal's size; the `Fit` button takes the window size for the browser (and toggles it back).
- Pasting text types it into the terminal; pasting or dropping a file uploads it to `.dev/share/` and types its path into the terminal.
- Text copied by tmux goes directly to your clipboard over HTTPS (or localhost); over plain HTTP, a green copy button appears in the header, and a click copies it.
- Touch devices (phones) show a row of keys (`esc`, `tab`, shift-tab, `ctrl`, and arrow keys) and support touch scrolling.
- The terminal loads xterm.js and its Unicode 11 addon from jsdelivr (with `integrity` hashes); any reverse proxy in front of `dev` must forward WebSocket upgrades.
- Set `"terminal": false` in `$XDG_CONFIG_HOME/dev-cli/share.json` to disable the browser terminal.

## A password for the pages (`dev web password`)

The pages are closed until you set a password: no page, file, upload or terminal is served, and `dev web url`, `dev web share` and `dev wt ls -l` say so beside the address. The rest of `dev` works as ever. `dev web password` asks for the password twice:

```bash
dev web password
```

A setup program gives it on standard input instead:

```bash
printf %s "$PASSWORD" | dev web password
```

- It then prints `password set`, or `that is the password already` when it is the same as before, which changes nothing and signs nobody out.
- A password has at least 8 characters. `dev` keeps only a salted hash of it, in `$XDG_CONFIG_HOME/dev-cli/password`, readable by you alone.
- Every address then answers with the sign-in page, which goes on to the page or file asked for, whether or not there is something at that address.
- A browser stays signed in for a year, at the address it signed in at: the machine's IP address, its name and a proxy's URL each ask once. A link followed from another site arrives signed in.
- Another password signs every browser out, ends the terminals open in them, and forgets the [approved devices](#approved-devices).
- `dev web share --curl` prints a command with a key in it that can upload files and do nothing else. Another password makes that key useless too.
- The pages open as soon as the password is set; no session has to be restarted.
- `dev web password --off` removes the password and the approved devices, and opens the pages without one, until `dev web password` sets one again: anyone who can reach the port then gets a terminal as you. It is the one way to go without: when the file with the hash is deleted, the pages are closed.
- If the file with the hash cannot be read, nobody gets in until `dev web password` sets the password again.
- Passwords are looked at one after another, and a wrong one takes half a second more. Only a few can wait for that, three of them from one address: to any other the sign-in page says `Too many are signing in. Try again shortly.` Behind a proxy on this machine, the last address in `X-Forwarded-For` counts, which Caddy adds by itself and nginx as [below](#putting-the-page-behind-https-caddy-and-nginx); without it, or behind a proxy elsewhere, all count as one address. So somebody at your own address, or at many addresses at once, can still have the page say that to you as long as they go on. Browsers that are signed in and approved devices are not held up.
- Over plain HTTP the browser also sends its sign-in to other servers on other ports of the same host name, as cookies know no ports; [HTTPS](#putting-the-page-behind-https-caddy-and-nginx) at a host name of the pages' own avoids that.
- Over plain HTTP the password crosses the network as it is typed, so use a network that encrypts, such as Tailscale, or [HTTPS](#putting-the-page-behind-https-caddy-and-nginx).

### Approved devices

When you open the page over Tailscale, at an address such as `http://100.x.y.z:8765`, the sign-in page has a tick, "Don't ask again on this device (laptop)". Signing in with it approves the device: from then on no browser on it is asked for the password at that address, nor at another Tailscale IPv4 address of this machine, where it has one. The server does not listen on its Tailscale IPv6 address.

```bash
dev web devices
dev web devices forget laptop
```

- **Approving a device gives whoever can use it your terminals**, in any browser and for any program or user on it. Do not approve one that others use, or one that runs a proxy to this machine: everyone who comes through one that does not mark what it passes on counts as that device.
- If you lose a device, run `dev web devices forget` for it, or remove it from your Tailscale network. If a browser on it had signed in without the tick, set another password as well: that browser holds a sign-in of its own, which only another password ends.
- `dev web devices` lists the approved devices, each with the time it was approved and its id. `dev web devices forget <device>` takes the name or the id, ends the device's open terminals within a few seconds, and signs out every browser on it that got in as that device, the one that gave the password with the tick included.
- Another password and `dev web password --off` forget every device. The same password again changes nothing.
- `dev` runs `tailscale whois` and `tailscale status` on this machine to learn which device a visit comes from, and keeps the device's id, not its name or address. A device removed from your network and added again is another one, and so is one that now belongs to another user.
- While an approved device is let in, `dev` asks Tailscale about its address again, about once a minute. When Tailscale tells that another device or nobody has the address now, or that the device may not be approved any more (tagged, shared, expired, and the like, as below), its cookie is refused and its open terminals end. While Tailscale is off or gives no answer, what it told last counts for up to 15 minutes. Then, and where it has told nothing since the server started, the password is asked for and the device's open terminals end.
- The tick is there only when Tailscale tells for certain. There is none, and the password is asked for:
  - on any other network;
  - through a proxy on this machine, `tailscale serve` included, and through one elsewhere that marks what it passes on, with a header such as `X-Forwarded-For`, `Forwarded`, or `Via`. A proxy elsewhere that adds no such header cannot be told from the device it runs on;
  - when you open the page by a name rather than by the address, as somebody else's network can have a name lead anywhere;
  - from this machine itself and its containers. With `net.ipv4.ip_nonlocal_bind=1` set, every address counts as this machine's;
  - for a subnet router or an exit node, which stand for other devices, a tagged device, one shared in from another network, and one whose key has expired;
  - when `tailscale` is not on the server's `PATH`, gives no answer within 1.5 seconds, or says something `dev` does not know.
- An approved device gets in by opening a page in a browser. That gives the browser a cookie that holds for a year, from that device's address and while the device is approved; files, uploads, and terminals need the cookie. A link straight to a file asks for the password in a browser that has not opened a page yet.
- The list is in `$XDG_CONFIG_HOME/dev-cli/devices`, readable by you alone. When it cannot be read, no device is approved.

## Share server, access, and `share.json`

One background HTTP server per machine serves all worktrees. `dev` starts it detached outside tmux whenever a session opens (or `dev web url` or `dev web share` runs while a session is open) and no server is running, and the server exits a few seconds after the last dev session closes and no agent runs on without one.

The server listens on `0.0.0.0` (every IPv4 interface), on port `8765` unless `share.json` names another. Anyone who can reach that port, and has the [password](#a-password-for-the-pages-dev-web-password), without which the pages are closed, can:

- list your named repositories, their worktrees, and live agents;
- read all files in each worktree's `.dev/share/`;
- upload files to open sessions as you;
- open a terminal on any open session and run commands as you (unless `"terminal": false` is set in `share.json`).

Server behavior and URL resolution:

- The server holds a file lock on `$XDG_DATA_HOME/dev-cli/share/server.json` (recording its PID and port), so a file left after a crash or reboot does not block the next server; its log is `server.log` beside it.
- If the server cannot start (for example, because its port is in use), `dev` reports the error and still opens the tmux session.
- `<base>` is `url` from `share.json` when set; otherwise `http://<address>:<port>`, where `<address>` is the third field of `SSH_CONNECTION` or else the machine's hostname.
- Inside tmux, `SSH_CONNECTION` is read from the current pane's session environment (which each attach updates, and clears on a local attach) rather than the shell's initial environment.
- An IPv6 address in `SSH_CONNECTION` falls back to the hostname because the listener is IPv4-only; set `url` in `share.json` to override.
- To block DNS rebinding, the server answers only requests whose `Host` (and every `X-Forwarded-Host`, if sent) is an IP address, a single-label name, a name ending in `.local`, `.localhost`, `.internal`, `.lan`, `.home.arpa`, or `.ts.net`, the machine's hostname, the hostname of `url`, or a name listed in `hosts` in `share.json`; other hostnames get HTTP 421.
- Uploads and WebSocket connections are accepted only from the page itself or non-browser tools such as `curl`, never from another web page, and the page sends `frame-ancestors 'none'` so no other page can frame it.

Configuration in `$XDG_CONFIG_HOME/dev-cli/share.json` (default `~/.config/dev-cli/share.json`):

```json
{
  "url": "https://dev.example.com",
  "port": 8765,
  "hosts": ["dev.internal.example"],
  "terminal": true
}
```

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `url` | string | unset | Base `http://` or `https://` URL printed by `dev web url`, `dev web share` and `dev wt ls -l`, and allowed in `Host` and `Origin` checks |
| `port` | integer (`1`–`65535`) | `8765` | TCP port the share server binds on `0.0.0.0` |
| `hosts` | array of strings | `[]` | Additional hostnames accepted in `Host` and `X-Forwarded-Host` headers |
| `terminal` | boolean | `true` | Set to `false` to disable the browser terminal (`#/terminal` and its WebSocket endpoint return HTTP 403); unreadable or invalid `share.json` also disables the terminal |

## Putting the page behind HTTPS (Caddy and nginx)

To use HTTPS (needed for one-click image copying and automatic terminal clipboard copy), place a reverse proxy in front of the share server and set `url` in `~/.config/dev-cli/share.json`:

```json
{
  "url": "https://dev.example.com"
}
```

Caddy (`Caddyfile`, which forwards `Host` and WebSockets automatically):

```caddyfile
dev.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

nginx:

```nginx
server {
    listen 443 ssl;
    server_name dev.example.com;
    client_max_body_size 1g;

    ssl_certificate /path/to/fullchain.pem;
    ssl_certificate_key /path/to/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
```

- `dev` accepts requests from the page at `url` whether the proxy forwards the original `Host` header (as Caddy does) or replaces `Host` with `dev`'s address (as nginx does without `proxy_set_header Host $host`).
- Prefer forwarding `Host` (or adding `X-Forwarded-Host`, which `dev` also checks); a proxy that sends neither must itself answer only for its own hostname.
- The reverse proxy must forward WebSocket upgrades if the browser terminal is enabled.
- Direct access at `http://<address>:<port>` continues to work alongside the proxy.

## Shell integration, completion, and the `dev-share` skill

Add `~/.local/bin` to `PATH` and source `dev-shell.bash` afterwards in `~/.bashrc`:

```bash
export PATH="$HOME/.local/bin:$PATH"
. "${XDG_DATA_HOME:-$HOME/.local/share}/dev-cli/dev-shell.bash"
```

- `dev-shell.bash` wraps `claude`, `codex`, `agy`, and `opencode` as shell functions so that interactive runs inside a dev tmux session launch in `dev`'s `herdr-core` terminals (reporting `idle`, `working`, and `blocked` status and surviving closed panes); headless invocations (such as `-p`, `--print`, `--help`, `--version`, `codex exec`, `opencode run`, `opencode serve`, `mcp`), non-terminal runs, runs outside a dev session, and runs without `herdr-core` execute the real binary directly.
- Before each prompt, `dev-shell.bash` sets `DEV_PROMPT_TAG` (`dev:` inside a dev worktree, empty elsewhere) and `DEV_PROMPT_PWD` (the path inside `worktrees/` shortened to `<repo>/<name>/...`, or `~` for `$HOME` elsewhere) for `PS1`, preserving `$?`.
- `dev-install` installs bash completion to `$XDG_DATA_HOME/bash-completion/completions/dev`, where `bash-completion` loads it automatically; without `bash-completion`, source it in `~/.bashrc`:

```bash
. "${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions/dev"
```

- Completion covers the groups and `update` after `dev`, and the commands after a group; local branches after `dev wt open` and `dev agent start` (remote-only ones when no local one matches); refs after `--from`, `dev repo base` and `dev repo init`; managed worktrees after `dev wt rm` and `dev wt rename`; branches with open sessions after `dev wt close`; open session names outside a repository; flags after `-`; the kinds after `--agent`; the names of running agents after `dev agent tell`; approved devices after `dev web devices forget`; and filenames after `dev web share` and `--file`. After a first word that is no group there is nothing to complete.
- `dev-install` installs the `dev-share` skill (`src/install/dev-share.SKILL.md`) to `~/.agents/skills/dev-share/SKILL.md` and `~/.claude/commands/dev-share.md`, instructing agents to read `.dev/share/log.jsonl` when you send a file and run `dev web share <file> -m <note>` when sharing a file with you.

## Installing, updating, pinning, and rolling back

`dev` installs for a single user on Linux or macOS from GitHub Releases of `renzbagaporo-labs/dev-cli` using the standalone Python script `dev-install`.

```bash
curl -fsSL \
  https://github.com/renzbagaporo-labs/dev-cli/releases/latest/download/dev-install \
  | python3 -I -
```

Updating, pinning, and rolling back (see [below](#a-private-repository) for a private repository):

```bash
dev update
~/.local/share/dev-cli/releases/<tag>/dev-install --tag <tag>
~/.local/share/dev-cli/releases/<tag>/dev-install
```

- `dev update` installs the latest release and reports which release it replaced, or reports that the latest release is already installed; `dev` never checks for updates on its own.
- `dev-install --tag <tag>` installs that release (older or newer) and pins it in `$XDG_CONFIG_HOME/dev-cli/pin.json`, causing `dev update` to refuse.
- Running `dev-install` without `--tag` clears `pin.json`, keeps the currently installed release (repairing any missing or modified files), and installs the latest release only when none is installed.
- `dev-install --update` is what `dev update` runs: it installs the latest release over the installed one, or as the first, and refuses while one is pinned.
- To roll back a broken release, run `dev-install --tag <previous-tag>` from the previous release's folder still kept in `releases/`.
- `dev --version` prints the installed release tag (or `no release: run from a checkout` when run from a source checkout).

How releases are laid out and verified:

- Each release lives in `$XDG_DATA_HOME/dev-cli/releases/<tag>/` containing `dev`, `dev-install`, `src/` contents, `herdr-core.json`, `LICENSE`, `version`, and the `herdr-core` binary pinned by `herdr-core.json` (downloaded from its own release host).
- Both `dev-cli.tar.gz` and `herdr-core` are verified against their SHA-256 checksums before unpacking.
- The release directory is prepared beside existing releases and renamed once complete, and `~/.local/bin/dev` is switched to it in one atomic replace, so an interrupted install leaves the previous `dev` working; run it again to finish.
- Concurrent `dev-install` runs take turns via a lock file; a release with missing or changed files is downloaded again and repaired in place.
- On platforms without a prebuilt `herdr-core` binary (prebuilt targets are `linux-x86_64`, `linux-aarch64`, `macos-x86_64`, and `macos-aarch64`), `dev-install` prints a note and installs `dev` without it; agents then run in their panes and end with them unless `herdr-core` is on `PATH`.
- Every `dev-install` run updates bash completion, `dev-shell.bash`, and the two `dev-share` skill files as plain copies when their contents differ, touching no other user files; if any copy fails, the rest still run and `dev-install` names the failed path and exits 1.
- Switching releases removes older release folders, keeping the new release, the release it replaced, and any release still referenced by a running process.
- If `~/.local/bin/dev` already exists and is not a symlink into the current `$XDG_DATA_HOME/dev-cli/releases/`, `dev-install` leaves it untouched and refuses.

Behavior of running services across updates:

- Within a few seconds of `~/.local/bin/dev` changing, the share server hands over in place to the new release once no HTTP request or upload is active (keeping its process, port, and lock while new connections wait); silent connections time out after two minutes, and open browser terminals close and reconnect automatically to the new server.
- If the new release's share server fails its startup check, the current server logs the error to `server.log`, continues serving, and retries every minute.
- The `herdr-core` server and its running agents continue uninterrupted; `dev` talks to it with the new release's `herdr-core` binary, and the server itself starts from the new release after the last dev session closes, no agent runs on, and another opens.
- `dev` and a share server started from a source checkout stay on that checkout.

Building release files locally without publishing:

```bash
scripts/build_release.py v1.0.0 /tmp/dev-release
```

- `scripts/build_release.py <tag> <outdir>` writes `dev-cli.tar.gz`, `dev-install`, and `SHA256SUMS` from the checkout as it stands, with deterministic bytes for identical inputs.

### A private repository

While the repository is private, GitHub gives its releases only for a token with read access to its contents. The README has [the commands for a first install](../README.md#requirements-and-install) with one.

`dev-install`, and `dev update`, which runs it, take the first token there is:

1. the file `$XDG_CONFIG_HOME/dev-cli/github-token`, without the space around it;
2. `GH_TOKEN`;
3. what `gh auth token --hostname github.com` prints, where `gh` is installed and answers within 30 seconds.

An empty one counts as none. A fine-grained token needs read access to **Contents** of the repository, a classic one the scope `repo`.

- With a token they ask GitHub's API; without one, the public release pages, which works while the repository is public. When those are not there, they say that the repository may be private.
- When GitHub refuses a token, they say where it came from and stop. They try no other, and not the public pages. A token in the file goes before the others.
- The token goes only to `https://api.github.com`, also when that leads on to itself, as for a renamed repository: not to the host GitHub redirects a download to, not to `herdr-core`'s, and not to `DEV_RELEASES_URL`, with which none is looked for. They do not print it, hand it to a program, or write it anywhere.
- Of `dev`, only `dev update` contacts GitHub's releases and `herdr-core`'s host, and only it and `dev-install` look for the token or need it. Everything else works without one; `git` fetches with its own credentials.

## Reference tables

### Git config keys

`dev` stores its keys in the repository's local git config (`--local`), which worktrees share.

| Key | Set by | Meaning |
| --- | --- | --- |
| `dev.name` | First `dev` run or `dev repo name <name>` | Repository name `<repo>` used for worktree, archive, and hook folders and session names |
| `dev.base` | `dev repo base <ref>`, `dev repo init [<ref>]` | Default base ref for new branches |
| `dev.agentMemory` | you, also with `--global` | [Memory limit](#memory) of each agent, such as `8g`; none when unset |
| `branch.<branch>.devBase` | `dev wt open <branch>` (when creating a new branch) | Full ref or commit ID the branch started from; used by `dev wt ls` and `dev wt rm` |
| `branch.<branch>.pushRemote` | `dev wt open <branch>` (remote branch only on non-`origin` remote) | Set to `origin` when checking out a branch from another remote such as `upstream` |

### Environment variables

| Variable | Role | Default |
| --- | --- | --- |
| `XDG_DATA_HOME` | Base directory for `dev-cli/` data (`worktrees/`, `archive/`, `names/`, `releases/`, `share/`, `locks/`, `dev-shell.bash`), bash completion, and OpenCode's DB | `~/.local/share` |
| `XDG_CONFIG_HOME` | Base directory for `dev-cli/` config (`share.json`, `password`, `devices`, `pin.json`, `github-token`, `hooks/`) | `~/.config` |
| `XDG_STATE_HOME` | Base directory for `dev-cli/hc/` (`herdr-core` socket and runtime directory) | `~/.local/state` |
| `DEV_MAIN` | Passed to executable worktree hooks (`hooks/<repo>`) with the main checkout's path | set by `dev` |
| `DEV_PROMPT_TAG` | Set before each bash prompt by `dev-shell.bash` (`dev:` in a dev worktree, empty elsewhere) | set by `dev-shell.bash` |
| `DEV_PROMPT_PWD` | Set before each bash prompt by `dev-shell.bash` (shortened working directory for `PS1`) | set by `dev-shell.bash` |
| `DEV_RELEASES_URL` | Overrides the base release URL used by `dev-install` and `dev update`, which then look for no GitHub token | `https://github.com/renzbagaporo-labs/dev-cli/releases` |
| `GH_TOKEN` | GitHub token for `dev-install` and `dev update`, when there is no `github-token` file ([a private repository](#a-private-repository)) | unset |
| `NO_COLOR` | Disables ANSI colour in `dev wt ls` when set to any non-empty value | unset |
| `TERM` | Disables ANSI colour in `dev wt ls` when set to `dumb` | environment |
| `SSH_CONNECTION` | Third field provides the default `<address>` for share URLs (read from tmux session env inside tmux) | environment |
| `TMUX`, `TMUX_PANE` | Used to detect tmux, identify the current session, switch only its clients, skip `dev`'s own pane in busy checks, and record pane in `dev web share` | set by tmux |
| `CLAUDE_CODE_SESSION_ID` | Session ID recorded by `dev web share` when run under Claude Code | environment |
| `CODEX_*`, `CURSOR_*`, `OPENCODE_*`, `ANTIGRAVITY_*` (`_SESSION_ID`, `_THREAD_ID`, `_CONVERSATION_ID`) | Session ID recorded by `dev web share` when run under Codex, Cursor, OpenCode, or Antigravity | environment |
| `CLAUDE_CONFIG_DIR` | Claude Code config directory read when archiving sessions, resolving titles, and sending messages | `~/.claude` |
| `CODEX_HOME` | Codex home directory read when archiving sessions and resolving browser titles | `~/.codex` |
| `GROK_HOME` | Grok home directory read when archiving sessions | `~/.grok` |

### Files and folders

| Path | Purpose |
| --- | --- |
| `~/.local/bin/dev` | Symlink to the installed release's `dev` entry point |
| `$XDG_DATA_HOME/dev-cli/worktrees/<repo>/<name>/` | Worktrees created by `dev` |
| `$XDG_DATA_HOME/dev-cli/archive/<repo>/<name>/<time>/` | Archived `.dev/` folders and `sessions/` from `dev wt rm`, with the branch in `.branch` |
| `<git-common-dir>/worktrees/<id>/dev-options` | The options of the agents that ended in the worktree, by conversation, for the commands in the archive's `index.txt` |
| `<git-common-dir>/worktrees/<id>/dev-rename` | What `dev wt rename` noted of a worktree: the conversations that are its own, the folders and branch names it had, and what is still to do. `dev wt rm` keeps it in the archive's `sessions/`, and `dev wt open <branch>` restores it |
| `<git-common-dir>/worktrees/<id>/dev-session`, `<git-common-dir>/dev-session` | What the session of the worktree, or of the main checkout, [had open](#bringing-a-session-back), readable by you alone |
| `<git-common-dir>/dev-kept-<name>/` | Those two files of a worktree whose folder you deleted, from when `dev wt open <branch>` starts to make it again until it has; for that branch alone, and not for a new one of its name; readable by you alone |
| `$XDG_DATA_HOME/dev-cli/names/<repo>` | Main checkout path that holds the repository name `<repo>` |
| `$XDG_DATA_HOME/dev-cli/releases/<tag>/` | Installed release files (including `dev`, `dev-install`, and `herdr-core`) |
| `$XDG_DATA_HOME/dev-cli/share/server.json` | Share server lock file holding its PID and port |
| `$XDG_DATA_HOME/dev-cli/share/server.log` | Share server log file |
| `$XDG_DATA_HOME/dev-cli/agents.jsonl` | Every name each agent had: `time`, `id`, `name`, `ref`, `kind`, `worktree`, and the `title` of its session. An agent whose title changes gets another line, a minute after its last at the soonest |
| `$XDG_DATA_HOME/dev-cli/conversations/<id>.json` | Which conversation the agent of this id is in, for after a crash or a reboot: `session` is its id, `""` while nothing was said in it, and `null` when that is not certain, with `why`, and in `last` the one to offer. The `dev` in the agent's pane writes it at each change. It goes when you quit the agent, and stays, with `ended`, when something else ended it, until the agent is brought back or declined, or `dev wt rm` removes the worktree |
| `$XDG_DATA_HOME/dev-cli/locks/` | Exclusive lock files for `dev-install`, sessions, agents, repositories, and worktrees |
| `$XDG_DATA_HOME/dev-cli/dev-shell.bash` | Bash prompt variables and `herdr-core` agent wrappers |
| `$XDG_DATA_HOME/bash-completion/completions/dev` | Bash tab completion script |
| `$XDG_CONFIG_HOME/dev-cli/share.json` | Browser server settings (`url`, `port`, `hosts`, `terminal`) |
| `$XDG_CONFIG_HOME/dev-cli/password` | Hash of the password `dev web password` set, or `off` after `dev web password --off` |
| `$XDG_CONFIG_HOME/dev-cli/devices` | [Devices](#approved-devices) that are not asked for it |
| `$XDG_CONFIG_HOME/dev-cli/pin.json` | Pinned release tag written by `dev-install --tag` |
| `$XDG_CONFIG_HOME/dev-cli/github-token` | A GitHub token you put there for `dev-install` and `dev update` ([a private repository](#a-private-repository)); keep it readable by you alone (`chmod 600`) |
| `$XDG_CONFIG_HOME/dev-cli/hooks/<repo>` | Optional executable hook run in each new worktree |
| `$XDG_STATE_HOME/dev-cli/hc/core.sock` | Unix socket of `dev`'s `herdr-core` server |
| `$XDG_STATE_HOME/dev-cli/hc/run/opencode-<pid>.sock` | Unix socket on which `dev`'s plugin in the OpenCode of that process takes messages, for you alone |
| `~/.agents/skills/dev-share/SKILL.md` | `dev-share` skill installed by `dev-install` |
| `~/.claude.json` | Claude Code's own file, in which `dev agent start` has it [trust the worktree](#starting-an-agent-with-a-task-dev-agent-start) it opens |
| `~/.claude/commands/dev-share.md` | Claude Code command copy of the `dev-share` skill |
| `<worktree>/.dev/` | Per-branch scratch folder (`notes/`, `resources/`, `outputs/`, `tmp/`, `.gitignore`) |
| `<worktree>/.dev/share/` | Files shared with the browser and their `log.jsonl` |
| `<worktree>/.dev/sessions/` | Archived agent transcripts and `index.txt` (preserved when `.dev/` is restored) |
