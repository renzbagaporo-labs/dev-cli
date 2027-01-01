# dev-cli

dev-cli is one command, `dev`, that gives each git branch its own worktree, tmux session, and `.dev/` scratch directory, and removes them without losing notes or agent transcripts.

Running coding agents such as Claude Code or Codex on several branches at once does not work in one checkout: switching branches pulls the files out from under them. With `dev` each branch has a folder and a tmux session of its own, so agents work side by side.

It also helps when those agents run on another machine, over ssh. A terminal cannot take a pasted screenshot or show you a plot, so `dev` serves a page in the browser where you and the agents pass files both ways, and where you can open each session's terminal.

## A typical workflow

[Install `dev`](#requirements-and-install) and set a password for its pages with `dev web password`. Then start inside a git repository and open a worktree and tmux session for a branch:

```bash
dev wt open feat/login
```

`dev` creates the worktree outside your main checkout, sets up a `.dev/` directory, starts a tmux session named `<key> <repo>/feat_login`, and switches to it. A new branch starts from the repository's default branch; when there are other likely ones, `dev` asks with `fzf`, and `--from <ref>` names one beforehand. Run your editor or coding agent there (`claude`, `codex`, `agy`, `opencode`).

Switch to another worktree in the repository later:

```bash
dev
```

Or see the worktrees of every repository `dev` has named, with their agents and what each does, those that wait for you first. Type to search, and Enter goes to the worktree or to the agent's window:

```bash
dev -a
```

Check which worktrees are open, modified, ahead or behind, merged, or busy:

```bash
dev wt ls
```

To send the agent a screenshot or a file, print the link of the worktree's page and open it in your browser:

```bash
dev web url
```

What you paste or drop there lands in the worktree's `.dev/share/`, and tmux names it in the session. The other way, you or an agent put a file on the page, and `dev` prints its link:

```bash
dev web share report.png -m "failing login screen"
```

Send a message to the Codex in the same worktree, or to any agent by its name, as `dev agent ls` has it, or let one agent send it to another:

```bash
dev agent tell codex "the gauge connector moved, see the new drawing" --file drawing.svg
```

Give another agent a task in a worktree of its own, without going there:

```bash
dev agent start feat/tests --agent codex "write tests for the parser"
```

An agent can do the same, from any worktree: ask your Claude to have a Codex do a part of its work on a branch. Each knows the other's name and they send each other messages, while you look at either in its session and type there when you like. See [Starting an agent with a task](docs/reference.md#starting-an-agent-with-a-task-dev-agent-start).

After a reboot, a crash, or `dev wt close`, `dev wt open <branch>` asks whether to bring back what the session had open: its windows and panes, and Claude Code, Codex, Antigravity and OpenCode with their conversations. Other programs are shown, not started. See [Bringing a session back](docs/reference.md#bringing-a-session-back).

When the branch is finished, remove its worktree and session:

```bash
dev wt rm feat/login
```

`dev wt rm` archives `.dev/` and agent transcripts, removes the worktree and tmux session, and deletes the branch if it is merged into its base.

## Requirements and install

`dev` runs on Linux and macOS. It requires `git`, `tmux`, and Python 3.9 or later (standard library only), plus `fzf` for interactive pickers (`dev`, base selection, and `dev wt rm` without a branch name). Shell integration and tab completion are for `bash`.

Install for the current user from GitHub Releases:

```bash
curl -fsSL \
  https://github.com/renzbagaporo-labs/dev-cli/releases/latest/download/dev-install \
  | python3 -I -
```

While the repository is private, GitHub gives its releases only for a token with read access to the contents of `renzbagaporo-labs/dev-cli`. With [`gh`](https://cli.github.com) signed in (`gh auth login`), install with:

```bash
gh release download \
  --repo renzbagaporo-labs/dev-cli \
  --pattern dev-install --output - \
  | python3 -I -
```

Without `gh`, put a token in `~/.config/dev-cli/github-token`: run this, paste the token, and press Enter and Ctrl-D:

```bash
mkdir -p ~/.config/dev-cli
touch ~/.config/dev-cli/github-token
chmod 600 ~/.config/dev-cli/github-token
cat > ~/.config/dev-cli/github-token
```

Then this fetches `dev-install` from the repository's default branch and runs it. `curl` gets the token on its standard input, as others on the machine can see its arguments:

```bash
awk 'NF {print "Authorization: Bearer " $1; exit}' \
  ~/.config/dev-cli/github-token \
  | curl -fsSL -H @- \
  -H 'Accept: application/vnd.github.raw+json' \
  https://api.github.com/repos/renzbagaporo-labs/dev-cli/contents/src/dev-install \
  | python3 -I -
```

Only `dev-install`, and `dev update`, which runs it, look for the token; everything else `dev` does works without one. [docs/reference.md](docs/reference.md#a-private-repository) says where they look.

Where a release is installed already, each of these commands leaves it as it is and removes a pin. To go to the latest release with one, as when the installed `dev update` cannot, end it with `python3 -I - --update` in place of `python3 -I -`. That refuses while a release is pinned; the command as it stands removes the pin first.

`dev-install` installs the release under `~/.local/share/dev-cli/releases/<tag>/`, symlinks `~/.local/bin/dev`, downloads the pinned `herdr-core` binary (prebuilt for `linux-x86_64`, `linux-aarch64`, `macos-x86_64`, and `macos-aarch64`; on other platforms `dev` works without it), and writes bash completion and the `dev-share` agent skill.

Add `~/.local/bin` to `PATH` and then source `dev-shell.bash` in `~/.bashrc`:

```bash
export PATH="$HOME/.local/bin:$PATH"
. "${XDG_DATA_HOME:-$HOME/.local/share}/dev-cli/dev-shell.bash"
```

`dev-shell.bash` runs `claude`, `codex`, `agy`, and `opencode` in `dev`'s `herdr-core` terminals when inside a dev session (so they report idle, working, or blocked status and outlive closed panes), and sets `DEV_PROMPT_TAG` and `DEV_PROMPT_PWD` for `PS1`.

Before you open the first session, set a password:

```bash
dev web password
```

Until then `dev` works, but its pages in the browser are closed: see [In the browser](#in-the-browser).

Update to the latest release when you want:

```bash
dev update
```

`dev` never checks for updates on its own. Running agents stay up, and the browser server hands over to the new release once idle. For pinning a release and rolling back, see [docs/reference.md](docs/reference.md).

## Commands

`dev` alone and `dev -a` let you pick where to go. Everything else is in four groups, and `dev update`; `dev --help` lists them, and `--help` after a command says all of it.

| Command | Purpose |
| --- | --- |
| `dev` | Pick one of the repository's worktrees with `fzf` |
| `dev -a` | Go to a worktree or an agent of any named repository, from a list kept up to date |
| `dev update` | Install the latest release unless pinned |
| `dev --version` | Print the installed release tag |
| **Worktrees** | |
| `dev wt open <branch> [--from <ref>]` | Open or create a branch's worktree and switch to its tmux session |
| `dev wt ls [-a] [-l]` | Print worktrees, status, and busy sessions as a table (`-a` for every named repository, `-l` adds disk usage, links, and commands) |
| `dev wt close [<branch>] [-f]` | End the tmux session and keep the worktree (`-f` ends busy sessions) |
| `dev wt rename [<old>] <new> [--yes]` | Rename a worktree's folder, session, and branch together; idle Claude Code, Codex and OpenCode agents start again with their conversations |
| `dev wt rm [<branch>] [-D] [--keep-tmp]` | Archive `.dev/` and agent sessions, remove worktree, session, and merged branch |
| **The repository** | |
| `dev repo init [<ref>]` | Record the default base of new branches, in a new repository if there is none |
| `dev repo base [<ref>]` | Print or set that base (`git config dev.base`) |
| `dev repo name [<name>]` | Print or set the repository's name (`git config dev.name`) |
| **Agents** | |
| `dev agent ls` | List the running agents, with the names `dev agent tell` takes |
| `dev agent start <branch> --agent <kind> <task> [--from <ref>] [--file <path>]...` | Start Claude Code, Codex, Antigravity or OpenCode with a task in the branch's worktree, made if need be, without going there |
| `dev agent tell <agent> <message> [--file <path>]...` | Send a message, with copies of files, to a running Claude Code, Codex or OpenCode |
| `dev agent mcp` | Serve MCP for an agent: tools to list the agents, send one a message, start one with a task, and share a file with you |
| **The browser** | |
| `dev web url` | Print the link of the worktree's page |
| `dev web share <file> [-m <note>] [--from <sender>] [--session <id>]` | Copy a file to `.dev/share/` and print its link |
| `dev web share --curl` | Print a `curl` command that uploads a file from another machine |
| `dev web password [--off]` | Set the password the pages ask for, or open them without one |
| `dev web devices [forget <device>]` | List the devices that are not asked for it, or have one asked again |

Outside a repository, the worktree commands and `dev` work on open dev sessions; `dev -a`, `dev wt ls -a` and `dev wt open <repo>/<name>` also reach the closed worktrees of named repositories. See [docs/reference.md](docs/reference.md) for all flags, branch resolution, hooks, and completion details.

## In the browser

When `dev` opens a session, it starts one background HTTP server per machine; the server exits a few seconds after the last dev session closes and no agent runs on.

- `/` shows a sidebar of all named repositories, their worktrees, and live agents (`claude`, `codex`, `agy`, `cursor`, `opencode`, `grok`).
- `/<repo>/` (main checkout) and `/<repo>/<name>/` (worktree) show shared files in `.dev/share/` and a browser terminal (`#/terminal`, a tmux client over WebSocket).
- Pasting, dropping, or uploading files saves them in `.dev/share/`, logs them in `.dev/share/log.jsonl`, and notifies attached tmux clients. The page previews images, video, audio, CSV and TSV tables, Markdown (with Mermaid diagrams), code, sandboxed HTML, and PDFs.
- A search in a worktree's files finds them by name, note, sender, and receiver.

The server listens on every IPv4 interface, on port 8765 unless `~/.config/dev-cli/share.json` names another. Nobody gets in until you set a password:

```bash
dev web password
```

Anyone who can reach that port and has the password can:

- see your named repositories, worktrees and agents;
- read the files in each worktree's `.dev/share/`;
- send files to open sessions as you;
- open the terminal of an open session and run commands there as you. `"terminal": false` in `share.json` turns the terminal off.

`dev web password --off` opens the pages without a password: anyone who can reach the port then has all of that, a terminal as you included.

Each browser signs in once and stays signed in for a year. Over Tailscale, a tick on the sign-in page [approves the device](docs/reference.md#approved-devices), and no browser on it is asked again.

For reverse-proxy HTTPS setup, `curl` uploads, and `share.json` options, see [docs/reference.md](docs/reference.md).

## Files and safety

`dev` keeps its files in folders of its own, which follow the XDG variables when you set them:

- `~/.local/share/dev-cli/worktrees/<repo>/<name>/`: the worktrees, each with its `.dev/`
- `~/.local/share/dev-cli/archive/<repo>/<name>/<time>/`: what `dev wt rm` archived
- `~/.local/share/dev-cli/agents.jsonl`: the names each agent had
- `~/.local/share/dev-cli/releases/<tag>/`: the installed releases
- `~/.config/dev-cli/`: your settings, the GitHub token for `dev update` if you put one there, and a script per repository in `hooks/` that runs in each new worktree
- `dev-session` in git's own folder for each worktree: what its session had open, with the command lines that ran there, readable by you alone
- `~/.local/state/dev-cli/`: the socket of the server the agents run in

`.dev/` is for notes and scratch files. `dev` keeps it out of git through the repository's `info/exclude`.

`dev wt rm` removes only worktrees `dev` made, and refuses while one has:

- uncommitted changes, untracked files included;
- commits on no branch or tag, or submodule commits that are on no remote branch or tag;
- another worktree inside it;
- a rebase, merge or the like under way;
- something running in its session, an agent included, or an agent of another session started in the worktree.

Then it copies the Claude Code, Codex, Grok, Antigravity and OpenCode sessions run in the worktree into `.dev/sessions/`, with the commands that resume them, and archives `.dev/` without its `tmp/`, which `--keep-tmp` keeps. A branch that is not merged stays, unless you pass `-D`. `dev wt open <branch>` brings the latest archive back.

## Contributing

`src/` matches the layout of an installed release, so `src/dev` runs directly from a checkout:

- `src/dev`: entry point
- `src/cli/`: command implementations (`main.py`, `worktrees.py`, `overview.py`, `branches.py`, `ls.py`, `remove.py`, `share.py`, `tell.py`, `mcp.py`, `archive.py`)
- `src/common/`: shared code (`runtime.py`, `repositories.py`, `sessions.py`, `agents.py`, `names.py`, `caller.py`, `sharing.py`, `tree.py`, `units.py`); `cli/` and `web/` import from `common/` and not from each other
- `src/web/`: HTTP and WebSocket server (`server.py`, `terminal.py`, `tailnet.py`) and frontend (`index.html`, `style.css`, `app.js`)
- `src/dev-install`: the installer, a file that needs none of the others, and `src/install/`, what it copies out of a release

Run the full test suite in a Docker container (repository mounted read-only, loopback-only network, Chromium and pinned `herdr-core` included):

```bash
tests/container.sh
```

Run a single test file in the container:

```bash
tests/container.sh python3 tests/run.py test_skill.py
```

GitHub Actions runs the Linux container tests on pushes to `master` and pull requests. Public repositories also run the suite on hosted macOS. To test on Intel from a repository enrolled with the lab, open **Actions → CI → Run workflow**, enable **Test on macOS too**, and select **lab-macos-intel**. The default is hosted macOS.

The Intel runner uses the non-admin CI account, Command Line Tools with Python 3.9 or newer, and Homebrew Git, bash, bash-completion@2, tmux, and fzf under `/usr/local`. Git must support `git worktree add --orphan` for worktrees created before the first commit. Its boot configuration must supply the loopback aliases listed in `tests/test_devices.py`.

To build release artifacts (`dev-cli.tar.gz`, `dev-install`, and `SHA256SUMS`) locally without publishing:

```bash
scripts/build_release.py v0.1.0 /tmp/dev-release
```

To publish a release, push a `v*` tag; GitHub Actions runs the tests, those on macOS only in a public repository, and publishes the release with commit subjects since the previous tag as notes:

```bash
git tag v0.1.0
git push origin v0.1.0
```

## Credits and license

The agent logos in the browser page are from [lobe-icons](https://github.com/lobehub/lobe-icons), MIT License, Copyright (c) 2023 LobeHub. The marks are their owners'.

`dev` is licensed under the MIT License; see [LICENSE](LICENSE).
