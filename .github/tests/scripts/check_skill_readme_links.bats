#!/usr/bin/env bats

setup() {
    SCRIPT="$BATS_TEST_DIRNAME/../../scripts/check_skill_readme_links.sh"
    TMP="$(mktemp -d)"
    mkdir -p "$TMP/skills/foo"
    printf '## Community\n\n### Create a pull request\n\n### setup-java-build\n' > "$TMP/README.md"
}

teardown() {
    rm -rf "$TMP"
}

@test "passes when every README link in a skill matches a heading" {
    cat > "$TMP/skills/foo/SKILL.md" <<'EOF'
| [Create a pull request](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#create-a-pull-request) |
| [setup-java-build](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#setup-java-build) |
EOF

    run "$SCRIPT" --skills-dir "$TMP/skills" --readme-file "$TMP/README.md"

    [ "$status" -eq 0 ]
}

@test "fails when a skill links to a README heading that no longer exists" {
    cat > "$TMP/skills/foo/SKILL.md" <<'EOF'
| [setup-java-build](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#setup-java-build) |
| [Git commit and push](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#git-commit-and-push) |
EOF

    run "$SCRIPT" --skills-dir "$TMP/skills" --readme-file "$TMP/README.md"

    [ "$status" -eq 1 ]
    [[ "$output" == *"SKILL.md links to docs/README.md#git-commit-and-push"* ]]
    [[ "$output" != *"#setup-java-build"* ]]
}

@test "passes when no skill links to the README" {
    printf 'No links here.\n' > "$TMP/skills/foo/SKILL.md"

    run "$SCRIPT" --skills-dir "$TMP/skills" --readme-file "$TMP/README.md"

    [ "$status" -eq 0 ]
}
