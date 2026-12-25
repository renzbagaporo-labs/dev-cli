# Worktrees with `dev`

`dev` is a Python script that gives each branch a git worktree, a tmux session and a
`.dev/` scratch folder, and removes them again without losing notes. It needs
git, tmux and fzf.

```bash
dev <branch>        # find or create the worktree, switch to its session
dev [-a]            # pick one of this repo's worktrees with fzf, ● current, ○ open; -a: every named repo's
dev ls [-l] [-a]    # this repo's worktrees, as a table; -l adds disk usage and what busy sessions run, -a every named repo
dev rm [<branch>]   # archive .dev/, remove worktree, session and merged branch
dev name [<name>]   # print or set this repo's name, git config dev.name
dev init [<ref>]    # record where new branches start, git config dev.base; git init a new folder
dev close [<branch>] [-f]  # end the session, keep the worktree; -f while busy
dev share [<file>] [-m <note>]  # put a file on the worktree's page, print its link
dev share --curl    # print a curl command that sends a file to the page from another machine
dev update          # install dev's latest release; dev --version prints the installed one
dev <Tab>           # bash completes subcommands, branches, sessions and flags
```

## Install and update

`dev` is installed for one user, on Linux or macOS, from the releases of
`renzbagaporo-labs/dev-cli`. The installer, `dev-install`, is a Python script
that needs nothing else, and is a file of each release by itself:

```bash
curl -fsSL \
  https://github.com/renzbagaporo-labs/dev-cli/releases/latest/download/dev-install \
  | python3 -
```

It leaves `~/.bashrc` to you: `~/.local/bin` has to be on `PATH`, and after
that line comes

```bash
. "${XDG_DATA_HOME:-$HOME/.local/share}/dev-cli/dev-shell.bash"
```

which has `claude`, `codex` and `agy` run in dev's own terminals inside a dev
session, and sets `DEV_PROMPT_TAG` and `DEV_PROMPT_PWD` before each prompt, the
working directory with a worktree's shortened to `dev:` and `<repo>/<name>`,
for a `PS1` to use.

- `dev update` installs the latest release and says which one it replaced, or
  that dev is current. dev updates only when you run it, and never mentions a
  new release by itself.
- `dev-install --tag <tag>` installs that release, older or newer, and pins it
  in `~/.config/dev-cli/pin.json`; `dev update` then refuses. `dev-install`
  without a tag clears the pin and leaves the installed release as it is, and
  only installs the latest when none is. The installed release's is
  `~/.local/share/dev-cli/releases/<tag>/dev-install`.
- A release is one folder, `~/.local/share/dev-cli/releases/<tag>/`: `dev`, the
  share page and the rest of `src/`, and the herdr-core `herdr-core.json` pins,
  downloaded from its own site. Both downloads are checked against their
  SHA-256 before anything is unpacked. The folder is prepared beside the others
  and named once it is complete, and then `~/.local/bin/dev`, a link to its
  `dev`, is switched in one step, so an install that fails or is killed leaves
  the dev there was; run it again to finish. Two at once take turns. A release
  with a file missing or changed since is downloaded again and put right.
- On a platform herdr-core has no build for, `dev-install` says so and installs
  `dev` without it: agents then run in their panes and end with them, unless
  there is a `herdr-core` on `PATH`.
- Every run also writes, as copies and only when they differ, the bash
  completion, `~/.local/share/dev-cli/dev-shell.bash`, and the `dev-share`
  skill in `~/.agents/skills/dev-share/SKILL.md` and
  `~/.claude/commands/dev-share.md`, each as the installed release has it. It
  touches no other file of yours. When one cannot be written, the rest is done
  all the same, and `dev-install` names it and exits 1.
- An update removes the older releases, but not the one it replaced, nor any
  that a process still runs from.
- When a new release turns out broken, `dev-install --tag <tag>` run from the
  one before it, still in `releases/`, goes back.
- A `~/.local/bin/dev` that `dev-install` did not put there is left, and the
  install refused.

Nothing has to be restarted after an update:

- The share server sees within a few seconds that the link names another
  release and turns itself into that one's, once no request or upload is open.
  An upload or a download holds that up for as long as it takes, a connection
  that is open but silent until it is dropped after two minutes. It keeps its
  process, port and lock, and connections made at that moment wait, so an open
  page notices nothing until it is reloaded. When the new release cannot start,
  the server says so in its log, serves on as it is and tries again every minute.
- herdr-core's server and the agents in it go on. `dev` talks to it with the new
  release's herdr-core, and the server itself is the new one after the last dev
  session closes and another opens.
- A `dev` run from a checkout, and the share server it starts, stay on the
  checkout.

`scripts/build_release.py <tag> <outdir>` writes the files of a release from the
checkout as it is, `dev-cli.tar.gz`, `dev-install` and `SHA256SUMS`, and
publishes nothing. The same files give the same bytes.

```bash
scripts/build_release.py v1.0.0 .dev/tmp/release
```

## The commands

- `dev close [<branch>]` ends the worktree's tmux session and keeps the
  worktree and its `.dev/`; `dev <branch>` opens the session again. Without a
  branch it closes the session dev runs in, or, outside any dev session, picks
  one. Refused while something runs there, unless `-f`.
- Outside a repository dev knows the sessions it made that are open:
  `dev` picks one, `dev ls` lists them with the folder each started in and
  what runs there, `dev <repo>` or `dev <repo>/<name>` switches to one,
  `dev close <repo>/<name>` ends one, and `dev rm <repo>/<name>`, or `dev rm`
  with the picker, removes the worktree behind one, through that worktree's
  own repository and with every refusal `dev rm` has there. Making a worktree
  and `dev name` need a repository.
- `-a` reaches every repository dev has named, read from
  `~/.local/share/dev-cli/names/`, wherever it runs: `dev ls -a` (or `-la`)
  lists all their worktrees in the usual table, this repository's first, and
  `dev -a` picks among them, closed sessions included. Open sessions of a
  repository not yet named are listed as `not registered`; a named checkout
  that is gone is skipped with a note. Outside a repository `dev <repo>/<name>`
  falls back to those worktrees when no open session matches, so it reopens a
  closed one, `<name>` being the branch as a C identifier.
- Bash completes every argument: subcommands and local branches after `dev`,
  with branches that exist only on a remote once nothing local matches, refs
  after `--from`, worktrees dev made after `rm`, branches with an open session
  after `close`, open session names outside a repository, flags after a dash.
  `dev-install` writes the completion file to
  `~/.local/share/bash-completion/completions/dev`, where bash-completion loads
  it; without bash-completion `.bashrc` has to source it.
- Anything else, a new worktree, `dev name`, `dev share` and `dev init <ref>`
  among it, needs a repository: its main checkout or any of its worktrees. A
  `.dev/` that is a git repository of its own is none: `dev` says to run it
  one folder up.
- A new worktree goes to `~/.local/share/dev-cli/worktrees/<repo>/<name>`,
  beside the archive, and outside the main checkout, so nothing that
  walks the main checkout reaches it. `<name>` is the branch as a C
  identifier: every character outside `[A-Za-z0-9_]` becomes `_`, and a
  leading digit gets a `_` in front, so `feat/my-fix` is `feat_my_fix`. The
  branch keeps its own name.
- `<repo>` is `git config dev.name` in the repository, which its worktrees
  share. The first `dev` there sets it to the main checkout's folder name, so
  moving or renaming the main checkout keeps the same worktree and archive
  folders and session names. Which checkout holds a name is recorded in
  `~/.local/share/dev-cli/names/<repo>`, so a second main checkout with the
  same folder name gets that name `@` as much of its path as tells the two
  apart, nearest folder first and joined by `+`: `hello@work` for
  `~/Dev/work/hello` when `hello` is held, `hello@work+Dev` when that is too.
  It says so once; worktrees, archive, hook and sessions follow the name,
  `worktrees/hello@work/<name>` and `hello@work/<name>`. `dev name <name>`
  picks a different name, and fixes a name another checkout holds or a folder
  name that is none; it renames the main session, moves the archive and the
  hook to the new name, and is refused while the
  checkout has worktrees dev made, whose folders and sessions carry the current
  name, or when another checkout that still exists holds the name.
- A worktree's `.git` names its repository by full path, so moving the main
  checkout disconnects the worktrees. `dev` run in the main checkout first
  runs `git worktree repair`, which reconnects them; from a disconnected
  worktree `dev` says to do that. In a copy of a main checkout, whose
  worktrees still name the original, nothing is repaired: `dev <branch>` and
  `dev rm` there refuse them, and `dev name` gives the copy a name of its own
  and leaves the original its worktrees, archive and hook.
- In tmux, the session `dev` runs in is its pane's, and only the clients on
  that session move with `dev <branch>`; from a session no client is on, an
  agent's say, `dev` prints the `tmux attach` command rather than move yours.
  `dev rm` and `dev close` move every client on the session they end to the main
  checkout's first. A branch's name reaches tmux messages as text.
- Finding a worktree again, and `dev ls` and `dev rm`, go through git's own
  list of the repository's worktrees, so a worktree made elsewhere by an
  earlier `dev` is still listed, and found when its folder name is the
  branch's C identifier.
- The tmux session is `<key> <repo>/<name>`, and `<key> <repo>` for the main
  checkout. The key is `d`
  and the first of `0`–`9`, `a`–`z`, then `A`–`Z` that makes one no session's
  name starts with: `d0`, `d1`, … `da`, … `dA`. So `tmux switch -t <key>`
  reaches it, and the `d` keeps it clear of the digits tmux names an unnamed
  session with. `dev ls` shows it.
- A branch or tag that exists locally is checked out as it is; one known only
  as a remote's branch is fetched first, as it may have moved since, then
  checked out; when more than one remote has the branch, origin's is taken. One that only
  another remote has, `upstream` in a fork, tracks that remote's and gets
  `branch.<branch>.pushRemote origin`, so `git push` sends it to your fork. A name not
  known locally is looked up on each remote with `git ls-remote`, which asks
  for that one ref, and fetched alone when a remote has it. A name found
  nowhere becomes a new branch, with no upstream, from its base, fetched first
  when it is a remote's branch so it is current; nothing else is fetched.
- The base is `--from <ref>`, read as git reads it where `dev` runs, so
  `--from HEAD` in a worktree is that worktree's branch, else picked on a
  terminal with fzf. The picker
  lists the default on top, so Enter takes it, then each remote's default
  branch (`<remote>/HEAD`), then the main checkout's branch unless it only
  tracks one of those, then every branch and tag: typing searches them all,
  and what is typed and matches none is taken as a ref, such as a commit. With
  one base to offer, or no terminal, as for an agent or a script, the default
  is taken without asking. The default is `git config dev.base`, which
  `dev init <ref>` records, as `dev init origin/master` in a fork whose own
  `master` stays where it was; else `origin/HEAD`; else the main checkout's
  branch. `dev init` without a ref records `origin/HEAD`'s branch, else the
  main checkout's, and prints the one recorded when there is one; outside a
  repository it runs `git init -b main` first. The base is recorded with the
  branch, as `git config branch.<branch>.devBase`, in full
  (`refs/remotes/upstream/master`), and `dev ls` and `dev rm` measure the
  branch against it.
- When `origin/HEAD` is missing, as after
  `git remote rename origin upstream` and `git remote add origin <fork>`, or
  names a branch that is gone, origin is asked for its default branch, which
  becomes `origin/HEAD`, as `git remote set-head origin -a` would set it.
- At the start of a repository, with no remote named origin or one with
  nothing pushed yet, a new branch starts from the main checkout's branch, or
  its commit when detached. Right after `git init`, before any commit, it
  starts with no commits (`git worktree add --orphan`), and its first commit
  leaves the main checkout's branch as it was, still without one. Once origin's
  HEAD names a branch origin has, as after the first push of that branch, the
  next new branch sets `origin/HEAD` and starts from it. An origin whose HEAD
  names none of its branches, as a bare repository made by hand with another
  default branch can, is taken as one with nothing pushed, and `dev` says so.
- A new worktree is locked, so `git worktree remove` refuses it. It runs
  `~/.config/dev-cli/hooks/<repo>`, when that is executable, in the worktree with
  the main checkout's path in `DEV_MAIN`, for files git does not carry (`.env`,
  keys); then gets a `.dev/` folder, the one last archived for that branch
  when there is one. `dev` also adds `.dev` to the repository's
  `info/exclude`. Submodules are not fetched; run
  `git submodule update --init --recursive` in the worktree when you need them.
- `dev ls` has a row per worktree, the main checkout first: its session key,
  worktree, branch, the age of its checked-out commit, and its state. The
  state lists only what applies: `changed` (uncommitted changes), `+<ahead>
  -<behind>` against the branch's upstream, else its base, when not level,
  `merged` (all of it is in its base, which has moved past it, as far as the
  last fetch knows), `no submodules` (some are not fetched),
  `busy: <names>` (its session runs more than a shell at its prompt, which
  `dev rm` would refuse; up to two process names, then `+N`), `missing`,
  `broken`, and `not managed by dev`. A session of
  the repository left without its worktree gets a row of its own marked `no worktree`. Colour, only on a terminal and
  never with `NO_COLOR` set, marks the state words. `dev ls -l` adds two
  columns, to find what to clean up: `SIZE`, the worktree's disk usage (the
  main checkout's leaves out `.git`, whose objects every worktree shares), and
  `.DEV`, how much of it is `.dev/`, which `dev rm` archives but for
  `.dev/tmp/`. It reads every file, so plain `dev ls` leaves it out. Below
  the table it adds each busy session with every process it runs: its
  `window.pane`, that is its tab and pane as the status bar and `prefix q`
  number them, and its full command line, which tells `idf.py monitor` from
  another `python3`.
- `dev rm` refuses a worktree with uncommitted changes, untracked files
  counted whatever `status.showUntrackedFiles` says, with a worktree inside it,
  as an agent makes one under `.dev/tmp/<task>/`, with commits no branch or
  tag reaches, or no remote branch or tag in its submodules, or whose session
  has a pane running more than a shell at its prompt: a command, a script or
  a job in the background, naming each by `window.pane` and command line; in
  the pane `dev rm` runs in, all but `dev` and what runs it. One `dev` at a time makes or removes a
  worktree, picker, fetches, hook and archiving included: a second of the
  same worktree says it waits, then checks again what it found, while `dev`
  for other worktrees goes on. A hook may run `dev` for another worktree. Otherwise it
  moves `.dev/` to
  `~/.local/share/dev-cli/archive/<repo>/<name>/<YYYYmmdd-HHMMSS>/`, `-2`
  after it for a second in the same second, without `tmp/` unless
  `--keep-tmp`. A `.dev` that is a link is archived as what its folder holds,
  which stays as it is, `tmp/` included, and only the link goes. Then it
  removes the worktree and its session, and deletes the branch when its base,
  fetched first when it is a remote's branch, contains it; a branch made
  before dev recorded bases is measured against the default, and one whose
  base is a commit, not a branch or tag, only when another branch, tag or
  remote branch has its commits too. A name that is a worktree's folder
  rather than its branch, `feat_x` for `feat/x`, reaches that worktree unless
  it is a branch of its own. `-D` deletes it anyway. A branch with no commits yet
  has nothing to delete. Run
  from the session it removes, it moves the tmux client to the main
  checkout's session first. For a branch whose worktree is gone but whose
  session is left, `dev rm <branch>` ends the session, unless it is busy; and
  `dev <branch>`, making the worktree again, replaces an idle one of those
  rather than switch into shells whose folder is gone, and refuses while it is
  busy, naming what it runs. Such a session is known by its name alone, so one
  you made yourself and named like dev's, `d8 <repo>/<x>`, is listed as
  `no worktree` too, and `dev rm <x>` ends it.
- `dev rm` also copies the agent sessions run in the worktree, or in a folder
  in it, into the archive's `sessions/<cli>/`:
  - Claude Code's `<id>.jsonl` and `<id>/`, its subagents' logs, from
    `~/.claude/projects/<path with every character but letters and digits made ->/`;
  - Codex's rollout files in `~/.codex/sessions/` and
    `~/.codex/archived_sessions/` whose first line names that folder;
  - Grok's session folders, its subagents' sessions inside, from
    `~/.grok/sessions/<URL-encoded path>/`;
  - Antigravity's `conversations/<id>.db`, `annotations/<id>.pbtxt` and
    `brain/<id>/` in `~/.gemini/antigravity-cli/`, for each conversation
    `conversation_summaries.db` lists with that folder among its workspaces;
  - OpenCode's sessions with that `directory` in
    `~/.local/share/opencode/opencode.db`, each kept as the `<id>.json` of
    `opencode export <id>`.

  It lists them in `sessions/index.txt`, oldest first, with the command that
  resumes each: `claude --resume <id>`, `codex resume <id>`,
  `grok --resume <id>`, `agy --conversation <id>` or `opencode -s <id>`, and
  prints that list. Claude Code and Grok look a session up by the folder they
  run in, so a session from a folder in the worktree gets `cd <folder> &&`
  first.
  Subagents' sessions are copied but not listed. The worktree's path depends
  only on the repository and the branch, so `dev <branch>` makes it again
  where the sessions ran, and the command resumes the session there. Each CLI
  resumes from its own store, which `dev rm` leaves as it is; the copy keeps a
  session the CLI has since deleted. Copying a Claude Code, Codex or Grok
  session back into its store, or `opencode import <file>` for OpenCode,
  resumes it again; an Antigravity conversation copied back needs its row in
  `conversation_summaries.db` too, which the archive does not hold. `dev rm`
  reads the stores' databases from a copy in `~/.local/share/dev-cli/`, since
  SQLite writes beside a database it opens, copies their files as they are, and
  runs `opencode export --pure` against that copy. The exports get five minutes
  together; after one times out, or with no `opencode`, the rest are skipped
  with a warning. Archiving comes before anything else `dev rm` changes, and it
  checks again for uncommitted changes and busy panes afterwards; stopped
  midway, it leaves a partial `sessions/` the next `dev rm` completes. A `.dev/` restored from the
  archive brings its `sessions/` along, so the next `dev rm` keeps listing
  them. Cursor and T3 Code sessions are not copied; T3 Code runs Codex
  and Claude Code, whose sessions are. The `.gitignore` `dev` writes in a new
  `.dev/` lists `sessions/`, and `dev rm` and `dev <branch>` add it to an older
  one. A worktree without a `.dev/` folder has its sessions put in the latest
  archive of its name, or, with none, in an archive `<YYYYmmdd-HHMMSS>-sessions`.
- The worktrees, the archive and the hooks live under the XDG base directories, in a
  `dev-cli` folder of their own: `$XDG_DATA_HOME` (default `~/.local/share`)
  and `$XDG_CONFIG_HOME` (default `~/.config`).
- tmux sessions are not saved or restored: after a reboot `dev <branch>` makes
  the session again, and `.dev/` is on disk.
- `prefix S` opens `dev` in a tmux popup, bound only where `dev` is on `PATH`.
  `prefix s` stays tmux's own session switcher.

## In the browser

Over ssh or mosh nothing pastes an image or a file into Claude Code, Codex or
Cursor. So `dev` serves a page: a sidebar with the worktrees of every named
repository and the agents in them, and for each worktree the files passed both
ways, kept in its `.dev/share/`.

- `<base>/` is the overview: the sidebar, the agents that are blocked and the
  latest file of each open worktree. `<base>/<repo>/` is the main checkout's files
  and `<base>/<repo>/<name>/` another worktree's, named as its session is;
  `#<file>` after it opens that file.
- A link `dev share` prints opens its worktree alone. The button in its
  corner shows the sidebar, for that window until it closes. Which worktree and file a window
  shows is in its address, so several stay apart, each through a reload, and the
  window's title begins with the worktree. On a phone the sidebar is a screen of
  its own.
- It lists the main checkout and the worktrees `dev` made, not one you made with
  git yourself, and each address is one folder's: where two have a name in
  common, as `my.app` and `my-app` do, it is that of the open session.
- A worktree goes by its branch, the main checkout with a house. One whose
  session is closed can be viewed while its folder exists, but not sent to; the
  sidebar folds these away under a count, by repository, and the repositories
  with nothing open under one at its end. The search above it, which `/` goes
  to, finds worktrees by repository and name, closed ones too; Enter opens the
  first.
- An agent shows as its logo and what its session is about: the task its
  terminal title names, else the name Claude Code or Codex itself records for the
  session, when that process says which session is its, else the agent's name,
  numbered when there are several. Idle, working or blocked shows for an agent
  `dev` started, which reports it; others `dev` finds among the processes of
  the session's panes.
- An open worktree has two views, Shared files and Terminal, `#/terminal` after
  its address. The terminal is a tmux client on the worktree's session: what you
  type there runs as you. Click an agent to go to its window. Each browser's
  terminal is a tmux session of its own, `web-…`, on the same windows, so going
  to another window there leaves your own terminal where it is, and it ends with
  the page or the worktree's session. While your own terminal shows the same
  window, the window keeps its size there; the Fit button takes it for the
  browser's. Text you paste is typed; a pasted or dropped file, an image say, is
  shared and its path typed. What tmux copies goes to your clipboard, over plain
  HTTP after a click on the copy button that then appears. A phone gets a row of
  the keys its keyboard lacks. `"terminal": false` in
  `~/.config/dev-cli/share.json` turns the terminal off. It draws with xterm.js,
  from jsdelivr; a reverse proxy has to pass WebSockets on.
- The server answers only requests for an address, a name without a dot or
  under `.local`, `.localhost`, `.internal`, `.lan`, `.home.arpa` or `.ts.net`,
  the host's own name and that of `url`, so that no web site can pass itself
  off as it; list any other name it goes by in `hosts` in
  `~/.config/dev-cli/share.json`. It takes a file from its own page or from a
  program such as curl, never from another web page, and no page can frame it.

The share pages need no login, so keep the port on a network you trust.

- What you paste, drop or attach on the page lands in `.dev/share/` as
  `YYYYmmdd-HHMMSS-<name>`, with a line in `.dev/share/log.jsonl` that has the
  `<name>` alone too, and tmux
  names it on the clients of that session: `dev share: you sent
  .dev/share/<file>`. Text you paste or drop, a selection dragged from the
  page included, becomes a snippet, a file to send like any other:
  tab-separated lines as `.tsv`, JSON as `.json`, anything else as `.md`. Click it to edit its text or name, whose extension
  sets the type; Text snippet starts an empty one. A file whose sending failed
  or was cut off stays in the list to send again, and is kept once even when it
  had arrived and only the answer was lost.
- `dev share <file> [-m <note>]`, run by an agent, copies the file there too
  and prints its link, the page with `#<file>`. The page previews images,
  video, tables, Markdown (including fenced Mermaid diagrams), code and text,
  HTML and PDFs, and copies a path, text or an image with one click. Files one
  sender shared within three minutes of each other stand together, and of
  several with one name each leads to the others, an older one to the newest.
  An image that Markdown takes from another site shows as a link to it, so
  that opening a file tells no other site.
  HTML shows rendered, with its source a click away, and runs its scripts in
  a sandbox: an origin of its own, with no cookie and no access to the page,
  that loads only scripts, styles and fonts from jsdelivr, cdnjs, unpkg and
  Google Fonts and fetches nothing. It can still navigate itself to another
  site, taking what it holds along, so don't share one that runs scripts
  copied from the web next to anything private. A page that keeps things in
  the browser's storage, reads data from a file beside it or submits a form
  does not work here. The sender is the agent `dev` runs under, `claude`, `codex`,
  `agy`, `cursor`, `opencode` or `grok`, found among its parent processes,
  with the agent's session id (`CLAUDE_CODE_SESSION_ID`, or a
  `CODEX_…`/`CURSOR_…`/`OPENCODE_…_SESSION_ID`, `_THREAD_ID` or
  `_CONVERSATION_ID`, else the agent's pid) and the tmux `window.pane`; the
  page shows its session's name, else the agent's, with a letter when several
  sessions of it without a name have shared files.
  From your own shell it is you, `me` in the log. `--from` and `--session` say otherwise. `dev share`
  alone prints the session's page link, and `dev ls -l` prints each open
  session's under its name.
- One server per machine serves the page. `dev` starts it, detached and outside
  tmux, whenever it opens a session and none runs; it ends a few seconds after
  the last dev session closes. It holds a lock on
  `~/.local/share/dev-cli/share/server.json`, which names its pid and port,
  so a file left by a crash or a reboot does not stop the next one; its log
  is `server.log` beside it. One that cannot start, say on a port something
  else holds, is reported and the session opens all the same. After
  `dev update` it carries on as the new release, as [Install and
  update](#install-and-update) says.
- It listens on `0.0.0.0`, on `port` in `~/.config/dev-cli/share.json`, 8765
  when unset. `<base>` is `url` there when set, else `http://<address>:<port>`, the address your
  terminal reached the machine at: the third field of `SSH_CONNECTION`, else
  the host name. In tmux it is the current pane's session's `SSH_CONNECTION`,
  which each attach updates (none after a local attach), not the shell's,
  which is what the pane started with. An IPv6 address falls back to the host
  name, as the listener is IPv4 only; set `url` for one that works.
- A symlink in `.dev/share/`, or that folder being one, is neither served nor
  written through.
  An upload makes `.dev/share/` but never
  `.dev/` itself, save in a main checkout: one to a worktree that `dev rm` is
  removing gets 409 rather than being taken and lost. The page's scripts and
  styles from cdnjs carry `integrity` hashes.
- From another machine's terminal, send a file with the curl command
  `dev share --curl` prints for the session, `FILE` replaced by its path and
  name; add `&note=<note>` for a note. It lands as yours, as an upload from
  the page does:

  ```sh
  curl --data-binary @FILE \
    'http://<address>:8765/<repo>/<name>/upload?name=FILE'
  ```

- On a slow link the page fetches an image only when its card comes into view,
  two at a time, none over 3 MB, and each once; an unchanged poll is a few
  hundred bytes. When `dev` does not answer, the page says it is offline and
  goes on by itself once it does.
- Copying an image to the clipboard needs HTTPS. Over plain HTTP the page
  copies text only, and says so when the browser refuses that too.
- For HTTPS, put a reverse proxy such as Caddy in front of the port and set
  `url` to its URL, which must begin with `https://`. `dev` accepts what the page
  at `url` sends whether the proxy passes on the `Host` it was asked for, as
  Caddy does, or puts `dev`'s address there, as nginx does unless told
  `proxy_set_header Host $host`. Prefer the first: with the address in its place
  `dev` cannot tell which name was asked for, unless the proxy adds
  `X-Forwarded-Host`, which `dev` then checks. A proxy that does neither must
  itself answer for its own name only. `http://<address>:<port>` goes on working
  beside it.
- The `.gitignore` `dev` writes in a new `.dev/` lists `share/` too, and
  `dev rm` archives `.dev/share/` with the rest of `.dev/`, so a worktree made
  again restores it.
- `src/install/dev-share.SKILL.md` is the `dev-share` skill, which `dev-install`
  writes to `~/.agents/skills/dev-share/` and as the Claude Code command
  `~/.claude/commands/dev-share.md`. It has an agent read the end of
  `.dev/share/log.jsonl` and open the file when you say you sent something,
  and run `dev share <file> -m <note>` and give you the link when it has
  something worth seeing in a browser.
- The page loads `marked` and `DOMPurify` from cdnjs to render Markdown, and
  `highlight.js` to colour code. Mermaid fences load Mermaid from cdnjs, with
  its integrity hash, only when needed and render in its sandbox mode; the
  Source view keeps the original Markdown. Without the libraries, the source
  remains readable.
- The agents' logos are from [lobe-icons](https://github.com/lobehub/lobe-icons),
  MIT License, Copyright (c) 2023 LobeHub. The marks are their owners'.

## Source

`src/` is laid out as a release is, so `src/dev` runs from a checkout too:

- `dev` starts `cli/main.py`, which holds the usage text and imports what the
  command needs.
- `common/` is what both sides stand on: repositories, tmux sessions, agents in
  herdr-core and the shared files.
- `cli/` is the commands: opening worktrees, branches, `dev ls`, `dev rm` and
  `dev close`, `dev share` and the archive.
- `web/` is the page and its server: `server.py`, the sidebar's data in
  `tree.py`, terminals in `terminal.py`, and the page in `index.html`,
  `style.css` and `app.js`, which the server sends as one.
- `install/` is what `dev-install` copies out of a release, and `dev-install`
  is a file that needs none of the others.

`cli/` and `web/` import from `common/` and not from each other.

## Tests

`tests/container.sh` runs the tests in a container with the tools they need,
Chromium for the page's among them, and the herdr-core release
`herdr-core.json` pins, the repository mounted read-only and no network but
loopback. A command after it runs there instead:

```bash
tests/container.sh python3 tests/run.py test_skill.py
```

GitHub Actions runs them on each push to `master` and each pull request, on
Linux and on macOS, there with the Python it comes with. By hand:

```bash
gh workflow run ci.yml
```

## Releasing

Push a tag, `v` and a number. Once the tests pass, on Linux and macOS, the
files `scripts/build_release.py` makes are published as that release, its notes
the subjects of the commits since the last:

```bash
git tag v0.1.0
git push origin v0.1.0
```
