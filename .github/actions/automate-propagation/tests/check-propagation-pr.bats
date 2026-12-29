setup() {
    DIR="$( cd "$( dirname "$BATS_TEST_FILENAME" )" >/dev/null 2>&1 && pwd )"
    PATH="$DIR/..:$PATH"

    GITHUB_OUTPUT="$(mktemp)"
    export GITHUB_OUTPUT

    export LABEL="updatebot"
    export PR_LOGIN=""
    export PR_AUTHOR_LOGIN=""
    export PR_AUTHOR_LOGINS=""
}

teardown() {
    rm -f "$GITHUB_OUTPUT"
}

assert_continue() {
    [ "$status" -eq 0 ]
    [ "$(cat "$GITHUB_OUTPUT")" = "continue=$1" ]
}

@test "matches the legacy pr-author-login input" {
    export PR_LOGIN="activiti-ci-bot[bot]"
    export PR_AUTHOR_LOGIN="activiti-ci-bot[bot]"
    run check-propagation-pr.sh
    assert_continue true
    [[ "$output" == *"matches allow-list entry 'activiti-ci-bot[bot]'"* ]]
    [[ "$output" != *"::warning"* ]]
}

@test "matches every comma-separated login and trims whitespace" {
    export PR_AUTHOR_LOGINS=" activiti-ci-bot[bot] ,automate-ci-bot[bot] "
    for login in "activiti-ci-bot[bot]" "automate-ci-bot[bot]"; do
        : > "$GITHUB_OUTPUT"
        export PR_LOGIN="$login"
        run check-propagation-pr.sh
        assert_continue true
    done
}

@test "matches newline-separated logins" {
    export PR_AUTHOR_LOGINS=$'activiti-ci-bot[bot]\n\n  automate-ci-bot[bot]\n'
    export PR_LOGIN="automate-ci-bot[bot]"
    run check-propagation-pr.sh
    assert_continue true
}

@test "combines pr-author-login and pr-author-logins" {
    export PR_AUTHOR_LOGIN="activiti-ci-bot[bot]"
    export PR_AUTHOR_LOGINS="automate-ci-bot[bot]"
    export PR_LOGIN="activiti-ci-bot[bot]"
    run check-propagation-pr.sh
    assert_continue true

    : > "$GITHUB_OUTPUT"
    export PR_LOGIN="automate-ci-bot[bot]"
    run check-propagation-pr.sh
    assert_continue true
}

@test "matches logins case-insensitively" {
    export PR_AUTHOR_LOGINS="Automate-CI-Bot[bot]"
    export PR_LOGIN="automate-ci-bot[bot]"
    run check-propagation-pr.sh
    assert_continue true
}

@test "skips an author outside the allow-list and logs why" {
    export PR_AUTHOR_LOGINS="activiti-ci-bot[bot],automate-ci-bot[bot]"
    export PR_LOGIN="someone-else"
    run check-propagation-pr.sh
    assert_continue false
    [[ "$output" == *"::notice"* ]]
    [[ "$output" == *"'someone-else' is not in the allow-list 'activiti-ci-bot[bot]', 'automate-ci-bot[bot]'"* ]]
}

@test "skips when the label is not updatebot, even for an allowed author" {
    export LABEL="enhancement"
    export PR_AUTHOR_LOGINS="activiti-ci-bot[bot]"
    export PR_LOGIN="activiti-ci-bot[bot]"
    run check-propagation-pr.sh
    assert_continue false
    [[ "$output" == *"label 'enhancement' is not 'updatebot'"* ]]
}

@test "accepts alfresco-build through the deprecated fallback with a warning" {
    export PR_LOGIN="alfresco-build"
    run check-propagation-pr.sh
    assert_continue true
    [[ "$output" == *"::warning"* ]]
    [[ "$output" == *"deprecated"* ]]
    [[ "$output" == *"Allow-list: (empty)"* ]]
}

@test "does not warn when alfresco-build is listed explicitly" {
    export PR_AUTHOR_LOGINS="alfresco-build"
    export PR_LOGIN="alfresco-build"
    run check-propagation-pr.sh
    assert_continue true
    [[ "$output" != *"::warning"* ]]
}

@test "skips with an empty allow-list and an empty author" {
    run check-propagation-pr.sh
    assert_continue false
    [[ "$output" == *"allow-list (empty)"* ]]
}
