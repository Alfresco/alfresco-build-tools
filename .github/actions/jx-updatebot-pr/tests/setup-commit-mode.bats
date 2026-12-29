setup() {
    DIR="$( cd "$( dirname "$BATS_TEST_FILENAME" )" >/dev/null 2>&1 && pwd )"
    export GITHUB_ACTION_PATH="$DIR/.."
    export GITHUB_OUTPUT="$BATS_TEST_TMPDIR/output"
    unset COMMIT_MODE GPG_PRIVATE_KEY GPG_PRIVATE_KEY_FINGERPRINT GIT_TOKEN GIT_AUTHOR_NAME GIT_CONFIG_COUNT
}

resolve() {
    # Source the script in a subshell and print what the jx-updatebot step would see.
    bash -c 'source "$GITHUB_ACTION_PATH/setup-commit-mode.sh" >/dev/null &&
      echo "count=${GIT_CONFIG_COUNT:-} key0=${GIT_CONFIG_KEY_0:-} helper=$(command -v git-remote-github-api || true)"'
}

@test "auto resolves to git without a bot identity (legacy PAT)" {
    export GIT_TOKEN=pat GIT_AUTHOR_NAME=alfresco-build
    run resolve
    [ "$status" -eq 0 ]
    [[ "$output" == "count= key0= helper=" ]]
    grep -qx 'commit-mode=git' "$GITHUB_OUTPUT"
}

@test "auto resolves to git when a GPG key is given" {
    export GIT_TOKEN=t GIT_AUTHOR_NAME='app[bot]' GPG_PRIVATE_KEY=key
    run resolve
    # the GPG script runs and needs a fingerprint: proves the legacy path was taken
    [ "$status" -eq 1 ]
    [[ "$output" == *"gpg-private-key-fingerprint must be set"* ]]
}

@test "auto resolves to api with an App token and bot identity" {
    export GIT_TOKEN=ghs_x GIT_AUTHOR_NAME='app[bot]'
    run resolve
    [ "$status" -eq 0 ]
    [[ "$output" == "count=2 key0=url.github-api::https://.pushInsteadOf helper="*/git-remote-github-api ]]
    grep -qx 'commit-mode=api' "$GITHUB_OUTPUT"
}

@test "app and legacy aliases map to api and git" {
    export GIT_TOKEN=ghs_x COMMIT_MODE=app
    run resolve
    [ "$status" -eq 0 ]
    grep -qx 'commit-mode=api' "$GITHUB_OUTPUT"
    export GIT_AUTHOR_NAME='app[bot]' COMMIT_MODE=legacy
    run resolve
    [ "$status" -eq 0 ]
    grep -qx 'commit-mode=git' "$GITHUB_OUTPUT"
}

@test "api refuses a GPG key or a missing token" {
    export COMMIT_MODE=api GPG_PRIVATE_KEY=key GIT_TOKEN=t
    run resolve
    [ "$status" -eq 1 ]
    [[ "$output" == *"do not pass gpg-private-key"* ]]
    unset GPG_PRIVATE_KEY GIT_TOKEN
    run resolve
    [ "$status" -eq 1 ]
    [[ "$output" == *"needs git-token"* ]]
}

@test "unknown mode is rejected" {
    export COMMIT_MODE=svn
    run resolve
    [ "$status" -eq 1 ]
    [[ "$output" == *"commit-mode must be one of"* ]]
}
