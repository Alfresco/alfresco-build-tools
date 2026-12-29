#!/bin/bash
# Check functions run indirectly, through check.
# shellcheck disable=SC2329
# Checks the git setup done by the github-setup-git-auth action.
# Usage: verify.sh app|legacy, with MODE, TOKEN, AUTHOR_NAME and AUTHOR_EMAIL
# set from the action outputs.
set -euo pipefail

expected_mode="$1"
status=0

check() {
  local description="$1"
  shift
  if "$@"; then
    echo "ok: $description"
  else
    echo "::error::failed: $description"
    status=1
  fi
}

token_not_in_gitconfig() { ! grep -qF "$TOKEN" "$HOME/.gitconfig"; }
author_name_is_bot() { [[ "$AUTHOR_NAME" == *"[bot]" ]]; }
author_email_is_noreply() {
  [[ "$AUTHOR_EMAIL" =~ ^[0-9]+\+.+\[bot\]@users\.noreply\.github\.com$ ]]
}

check "mode is $expected_mode" test "$MODE" = "$expected_mode"
check "token output is set" test -n "$TOKEN"
check "git user.name matches the output" \
  test "$(git config --global user.name)" = "$AUTHOR_NAME"
check "git user.email matches the output" \
  test "$(git config --global user.email)" = "$AUTHOR_EMAIL"
check "no token in the global git config" token_not_in_gitconfig

# The credential helper must hand out the token, without printing it.
credential=$(printf 'protocol=https\nhost=github.com\n\n' | git credential fill)
check "credential helper returns the token" \
  grep -qxF "password=$TOKEN" <<< "$credential"
check "git can reach the repository with the helper" \
  git ls-remote --exit-code "https://github.com/${GITHUB_REPOSITORY}.git" HEAD

if [[ "$expected_mode" == "app" ]]; then
  check "author name is a bot" author_name_is_bot
  check "author email is the bot noreply address" author_email_is_noreply
  check "no commit signing in App mode" \
    test "$(git config --global --get commit.gpgsign || true)" != "true"
  check "token is an installation token" \
    env GH_TOKEN="$TOKEN" gh api /installation/repositories --silent
else
  # Sign a commit in a scratch repository with the imported key.
  repo=$(mktemp -d)
  git -C "$repo" init --quiet
  git -C "$repo" commit --quiet --allow-empty -m "signing test"
  check "commit is signed with the fallback GPG key" \
    git -C "$repo" verify-commit HEAD
  rm -rf "$repo"
fi

exit $status
