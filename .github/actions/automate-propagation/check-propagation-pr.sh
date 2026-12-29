#!/bin/bash
# Decides whether a pull request is a version propagation PR that should be
# auto-approved and auto-merged, and writes `continue=true|false` to
# $GITHUB_OUTPUT.
#
# Inputs (environment):
#   LABEL             name of the label that triggered the event
#   PR_LOGIN          login of the pull request author
#   PR_AUTHOR_LOGIN   single allowed author login (legacy input)
#   PR_AUTHOR_LOGINS  allowed author logins, comma- or newline-separated
set -e

REQUIRED_LABEL='updatebot'
# Deprecated: will be removed in the next major version. Callers must list
# their propagation PR authors explicitly.
DEPRECATED_FALLBACK_LOGIN='alfresco-build'

trim() {
  local value="$1"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  printf '%s' "$value"
}

lowercase() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

set_output() {
  echo "continue=$1" >> "${GITHUB_OUTPUT:-/dev/null}"
}

allow_list=()
while IFS= read -r entry; do
  entry="$(trim "$entry")"
  [[ -z "$entry" ]] && continue
  for existing in "${allow_list[@]}"; do
    [[ "$(lowercase "$existing")" == "$(lowercase "$entry")" ]] && continue 2
  done
  allow_list+=("$entry")
done < <(printf '%s\n%s\n' "${PR_AUTHOR_LOGIN:-}" "${PR_AUTHOR_LOGINS:-}" | tr ',' '\n')

if (( ${#allow_list[@]} > 0 )); then
  allow_list_text="$(printf "'%s', " "${allow_list[@]}")"
  allow_list_text="${allow_list_text%, }"
else
  allow_list_text='(empty)'
fi

pr_login="${PR_LOGIN:-}"
label="${LABEL:-}"

if [[ "$label" != "$REQUIRED_LABEL" ]]; then
  echo "Skipping: label '${label}' is not '${REQUIRED_LABEL}' (PR author: '${pr_login}')."
  set_output false
  exit 0
fi

pr_login_lc="$(lowercase "$pr_login")"

if [[ -n "$pr_login" ]]; then
  for allowed in "${allow_list[@]}"; do
    if [[ "$(lowercase "$allowed")" == "$pr_login_lc" ]]; then
      echo "PR author '${pr_login}' matches allow-list entry '${allowed}': enabling auto-merge."
      set_output true
      exit 0
    fi
  done
fi

if [[ "$pr_login_lc" == "$DEPRECATED_FALLBACK_LOGIN" ]]; then
  echo "::warning title=automate-propagation::PR author '${pr_login}' is accepted only by the deprecated hard-coded '${DEPRECATED_FALLBACK_LOGIN}' fallback, which will be removed in the next major version. Add it to 'pr-author-logins' to keep auto-merging its PRs. Allow-list: ${allow_list_text}."
  set_output true
  exit 0
fi

echo "::notice title=automate-propagation::Skipping auto-merge: PR author '${pr_login}' is not in the allow-list ${allow_list_text} (label: '${label}'). Set 'pr-author-login' or 'pr-author-logins' to accept it."
set_output false
