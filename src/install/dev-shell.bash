# What dev adds to an interactive bash, for ~/.bashrc to source once dev is on
# PATH; sourcing it again changes nothing. dev-install writes it to
# $XDG_DATA_HOME/dev-cli/dev-shell.bash.

# The working directory as \w would show it, except inside a dev worktree,
# $XDG_DATA_HOME/dev-cli/worktrees/<repo>/<name>, which it shortens to
# dev:<repo>/<name>. Computed before each prompt into DEV_PROMPT_TAG, "dev:"
# or empty, and DEV_PROMPT_PWD, for a PS1 to use, each in its own colour.
# In a worktree that dev wt rename gave another folder, it first has the shell's
# $PWD say so. The rest of PROMPT_COMMAND still sees the last command's exit status.
__dev_prompt_pwd() {
  local status=$?
  local worktrees="${XDG_DATA_HOME:-$HOME/.local/share}/dev-cli/worktrees/"
  DEV_PROMPT_TAG=""
  [[ "$PWD" != "$worktrees"?* || "$PWD" -ef . ]] || cd -P . >/dev/null 2>&1
  case "$PWD" in
    "$worktrees"?*) DEV_PROMPT_TAG="dev:"; DEV_PROMPT_PWD="${PWD#"$worktrees"}" ;;
    "$HOME") DEV_PROMPT_PWD="~" ;;
    "$HOME"/*) DEV_PROMPT_PWD="~${PWD#"$HOME"}" ;;
    *) DEV_PROMPT_PWD="$PWD" ;;
  esac
  return "$status"
}
# PROMPT_COMMAND may be an array; without an index this reads and sets its first command.
if [[ "${PROMPT_COMMAND[*]-}" != *__dev_prompt_pwd* ]]; then
  PROMPT_COMMAND="__dev_prompt_pwd${PROMPT_COMMAND:+; $PROMPT_COMMAND}"
fi

# In a dev session, dev runs these agents in its herdr-core terminals, where
# they keep running and other agents and the share page can reach them; dev
# runs them as they are anywhere else. The function keyword keeps an alias of the
# same name, claude='claude --model x' say, out of the definition; it then runs
# the function.
if command -v dev >/dev/null 2>&1; then
  function claude { dev __agent claude "$@"; }
  function codex { dev __agent codex "$@"; }
  function agy { dev __agent agy "$@"; }
  function opencode { dev __agent opencode "$@"; }
fi
