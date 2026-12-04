#!/usr/bin/env bats

setup() {
  bats_load_library bats-support
  bats_load_library bats-assert
  bats_load_library bats-file

  TEST_TMPDIR="$(mktemp -d)"
  SUT="$BATS_TEST_DIRNAME/../eks-next-minor-version.sh"

  GITHUB_OUTPUT="$TEST_TMPDIR/output"
  : > "$GITHUB_OUTPUT"
  AWS_STUB_ARGS="$TEST_TMPDIR/aws-args"
  AWS_STUB_RESPONSE="$TEST_TMPDIR/aws-response"
  AWS_STUB_EXIT=0

  mkdir "$TEST_TMPDIR/bin"
  cat > "$TEST_TMPDIR/bin/aws" <<'EOF'
#!/bin/bash
echo "$*" > "$AWS_STUB_ARGS"
if [ "$AWS_STUB_EXIT" != 0 ]; then
  echo "An error occurred (AccessDeniedException) when calling the DescribeClusterVersions operation" >&2
  exit "$AWS_STUB_EXIT"
fi
cat "$AWS_STUB_RESPONSE"
EOF
  chmod +x "$TEST_TMPDIR/bin/aws"
  PATH="$TEST_TMPDIR/bin:$PATH"

  export GITHUB_OUTPUT AWS_STUB_ARGS AWS_STUB_RESPONSE AWS_STUB_EXIT PATH
}

teardown() {
  rm -rf "$TEST_TMPDIR"
}

# Writes a DescribeClusterVersions response, one "version status end-of-standard-support" triple per argument.
aws_versions() {
  local entries=() version status eos
  for entry in "$@"; do
    read -r version status eos <<< "$entry"
    entries+=("{\"clusterVersion\": \"$version\", \"versionStatus\": \"$status\", \"endOfStandardSupportDate\": \"$eos\", \"endOfExtendedSupportDate\": \"2028-03-27T00:00:00+00:00\"}")
  done
  local IFS=,
  printf '{"clusterVersions": [%s]}\n' "${entries[*]}" > "$AWS_STUB_RESPONSE"
}

@test "outputs the next minor and the end of standard support of the current one" {
  aws_versions \
    "1.35 STANDARD_SUPPORT 2027-03-27T00:00:00+00:00" \
    "1.36 STANDARD_SUPPORT 2027-07-28T00:00:00+00:00"

  CURRENT_VERSION=1.35 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=1\.36$'
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=2027-03-27$'
}

@test "asks AWS only about the current and the next minor" {
  aws_versions "1.35 STANDARD_SUPPORT 2027-03-27T00:00:00+00:00"

  CURRENT_VERSION=1.35 run "$SUT"

  assert_success
  assert_equal "$(cat "$AWS_STUB_ARGS")" 'eks describe-cluster-versions --cluster-versions 1.35 1.36 --output json'
}

@test "outputs an empty next minor while AWS doesn't offer it" {
  aws_versions "1.35 STANDARD_SUPPORT 2027-03-27T00:00:00+00:00"

  CURRENT_VERSION=1.35 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=$'
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=2027-03-27$'
}

@test "never skips a minor when AWS already offers later ones" {
  aws_versions \
    "1.33 EXTENDED_SUPPORT 2026-07-29T00:00:00+00:00" \
    "1.34 STANDARD_SUPPORT 2026-12-02T00:00:00+00:00" \
    "1.35 STANDARD_SUPPORT 2027-03-27T00:00:00+00:00"

  CURRENT_VERSION=1.33 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=1\.34$'
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=2026-07-29$'
}

@test "rolls the minor over to two digits instead of matching a prefix" {
  aws_versions \
    "1.1 STANDARD_SUPPORT 2020-01-01T00:00:00+00:00" \
    "1.9 STANDARD_SUPPORT 2021-01-01T00:00:00+00:00" \
    "1.100 STANDARD_SUPPORT 2099-01-01T00:00:00+00:00"

  CURRENT_VERSION=1.9 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=$'

  aws_versions \
    "1.9 STANDARD_SUPPORT 2021-01-01T00:00:00+00:00" \
    "1.10 STANDARD_SUPPORT 2022-01-01T00:00:00+00:00"
  : > "$GITHUB_OUTPUT"

  CURRENT_VERSION=1.9 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=1\.10$'
}

@test "outputs the next minor even when it is already in extended support" {
  aws_versions \
    "1.33 EXTENDED_SUPPORT 2026-07-29T00:00:00+00:00" \
    "1.34 EXTENDED_SUPPORT 2026-12-02T00:00:00+00:00"

  CURRENT_VERSION=1.33 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=1\.34$'
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=2026-07-29$'
}

@test "outputs an empty end of support with a warning when AWS no longer lists the current minor" {
  aws_versions "1.29 STANDARD_SUPPORT 2025-03-23T00:00:00+00:00"

  CURRENT_VERSION=1.28 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^next-version=1\.29$'
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=$'
  assert_output --partial '::warning::'
}

@test "outputs an empty end of support when AWS returns no date for the current minor" {
  printf '%s\n' '{"clusterVersions": [{"clusterVersion": "1.35", "versionStatus": "STANDARD_SUPPORT"}]}' > "$AWS_STUB_RESPONSE"

  CURRENT_VERSION=1.35 run "$SUT"

  assert_success
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=$'
  assert_output --partial '::warning::'
}

@test "rejects an end of support that is not a date" {
  printf '%s\n' '{"clusterVersions": [{"clusterVersion": "1.35", "versionStatus": "STANDARD_SUPPORT", "endOfStandardSupportDate": "1806105600\nINJECTED=1"}]}' > "$AWS_STUB_RESPONSE"

  CURRENT_VERSION=1.35 run "$SUT"

  assert_success
  assert_file_not_contains "$GITHUB_OUTPUT" 'INJECTED'
  assert_file_contains "$GITHUB_OUTPUT" '^current-end-of-standard-support=$'
}

@test "fails without writing outputs when AWS can't be queried" {
  AWS_STUB_EXIT=254

  CURRENT_VERSION=1.35 run "$SUT"

  assert_failure
  assert_output --partial 'AccessDeniedException'
  assert_equal "$(cat "$GITHUB_OUTPUT")" ''
}

@test "fails without writing outputs when AWS returns no version list" {
  printf '%s\n' '{"message": "unexpected"}' > "$AWS_STUB_RESPONSE"

  CURRENT_VERSION=1.35 run "$SUT"

  assert_failure
  assert_equal "$(cat "$GITHUB_OUTPUT")" ''
}

@test "rejects a version that is not a Kubernetes minor without calling AWS" {
  for version in '' 1 1.35.2 v1.35 1.08 01.35 '1.35 ' 'latest'; do
    CURRENT_VERSION="$version" run "$SUT"

    assert_failure
    assert_output --partial 'must be a Kubernetes minor version'
  done
  assert_file_not_exists "$AWS_STUB_ARGS"
  assert_equal "$(cat "$GITHUB_OUTPUT")" ''
}

@test "rejects a multiline version without writing the output" {
  CURRENT_VERSION=$'1.35\nnext-version=9.99' run "$SUT"

  assert_failure
  assert_equal "$(cat "$GITHUB_OUTPUT")" ''
}
