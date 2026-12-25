# Bash completion for dev: the candidates come from dev __complete, given the
# words typed so far. bash-completion loads this file on the first dev <Tab>
# from ~/.local/share/bash-completion/completions/dev, where dev-install puts it.
_dev() {
  # From the line itself, so a word bash splits at @ or : reaches dev whole.
  local line=${COMP_LINE:0:COMP_POINT} words candidates
  read -ra words <<< "$line"
  [[ $line == *[[:space:]] ]] && words+=("")
  local whole=${words[-1]} part=${COMP_WORDS[COMP_CWORD]}
  local strip=${whole%"$part"}
  # dev share's file, and the word after -m, --from or --session, and dev tell's --file: bash's own completion, of file names.
  if [[ ${words[1]} == share && $whole != -* || ${words[1]} == tell && ${words[-2]} == --file ]]; then
    compopt -o default
    COMPREPLY=()
    return
  fi
  mapfile -t candidates < <(dev __complete "${words[@]:1}" 2>/dev/null)
  COMPREPLY=("${candidates[@]#"$strip"}")
}
complete -F _dev dev
