#!/usr/bin/env bash
# Sourced by action.yml before jx-updatebot runs. Resolves the commit mode:
# - git: jx-updatebot commits and pushes with the git CLI, signed with the GPG
#   key when one is given (legacy behaviour).
# - api: jx-updatebot still commits locally, but its pushes go through the
#   git-remote-github-api helper, which recreates the commits with the GitHub
#   Git Data API so GitHub signs them as the App (Verified, no GPG key).

commit_mode="${COMMIT_MODE:-auto}"
case "$commit_mode" in
  app) commit_mode=api ;;
  legacy) commit_mode=git ;;
  auto)
    if [[ -z "${GPG_PRIVATE_KEY:-}" && -n "${GIT_TOKEN:-}" && "${GIT_AUTHOR_NAME:-}" == *'[bot]' ]]; then
      commit_mode=api
    else
      commit_mode=git
    fi
    ;;
  api | git) ;;
  *)
    echo "commit-mode must be one of auto, api, git, app or legacy, got: ${commit_mode}" >&2
    exit 1
    ;;
esac
echo "Commit mode: ${commit_mode}"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "commit-mode=${commit_mode}" >>"$GITHUB_OUTPUT"
fi

if [[ "$commit_mode" == "git" ]]; then
  # shellcheck source=../setup-gpg-commit-signing/setup-gpg-commit-signing.sh
  source "${GITHUB_ACTION_PATH}/../setup-gpg-commit-signing/setup-gpg-commit-signing.sh"
  return 0 2>/dev/null || exit 0
fi

if [[ -n "${GPG_PRIVATE_KEY:-}" ]]; then
  echo "commit-mode api signs commits through GitHub: do not pass gpg-private-key" >&2
  exit 1
fi
if [[ -z "${GIT_TOKEN:-}" ]]; then
  echo "commit-mode api needs git-token (a GitHub App installation token)" >&2
  exit 1
fi
if ! command -v python3 >/dev/null; then
  echo "commit-mode api needs python3 on the runner" >&2
  exit 1
fi

helper_bin=$(mktemp -d)
ln -s "${GITHUB_ACTION_PATH}/git_remote_github_api.py" "${helper_bin}/git-remote-github-api"
export PATH="${helper_bin}:${PATH}"
# Rewrite push URLs only: clones and fetches keep using git over HTTPS.
export GIT_CONFIG_COUNT=2
export GIT_CONFIG_KEY_0='url.github-api::https://.pushInsteadOf'
export GIT_CONFIG_VALUE_0='https://'
export GIT_CONFIG_KEY_1=commit.gpgsign
export GIT_CONFIG_VALUE_1=false
