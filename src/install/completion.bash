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
  # Bash's own completion, of file names, for the file of dev web share and the word after its -m, --from or --session, and for the
  # --file of dev agent tell and dev agent start.
  if [[ ${#words[@]} -gt 3 && ( "${words[1]} ${words[2]}" == "web share" && $whole != -* ||
        "${words[1]} ${words[2]}" == @(agent tell|agent start) && ${words[-2]} == --file ) ]]; then
    compopt -o default
    COMPREPLY=()
    return
  fi
  mapfile -t candidates < <(dev __complete "${words[@]:1}" 2>/dev/null)
  # A name can have what the shell would act on, as x$(rm -r .) has, which a branch of somebody else's may be called.
  local at
  for at in "${!candidates[@]}"; do
    candidates[at]=${candidates[at]#"$strip"}
    [[ ${candidates[at]} == *[!A-Za-z0-9_./@:+,=%-]* ]] && printf -v "candidates[at]" %q "${candidates[at]}"
  done
  COMPREPLY=("${candidates[@]}")
}
complete -F _dev dev
