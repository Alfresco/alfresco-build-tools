import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

from atlassian import Jira
from requests import HTTPError

PROJECT_KEY_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]+$")
# Jira labels can't contain spaces; quotes and backslashes are rejected too since labels go into JQL.
LABEL_PATTERN = re.compile(r'^[^\s"\\]+$')
INPUT_FIELDS = ("project", "issuetype", "summary", "description", "labels")
SEARCHABLE_TIMEOUT_SECONDS = 60
SEARCHABLE_POLL_SECONDS = 3


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    sys.exit(1)


def get_required_env(var_name: str) -> str:
    value = os.getenv(var_name)

    if value is None or value.strip() == "":
        fail(f"Missing required environment variable: {var_name}")

    return value


def get_optional_env(var_name: str) -> Optional[str]:
    value = os.getenv(var_name)

    return value.strip() if value and value.strip() else None


def parse_labels(raw: Optional[str]) -> List[str]:
    labels: List[str] = []

    for label in (raw or "").split(","):
        label = label.strip()
        if not label:
            continue
        if not LABEL_PATTERN.match(label):
            fail(f"Invalid Jira label: {label!r}")
        if label not in labels:
            labels.append(label)

    return labels


def parse_extra_fields(raw: Optional[str]) -> Dict[str, Any]:
    if raw is None or raw.strip() == "":
        return {}

    try:
        fields = json.loads(raw)
    except json.JSONDecodeError as e:
        fail(f"jira-extra-fields is not valid JSON: {e}")

    if not isinstance(fields, dict):
        fail("jira-extra-fields must be a JSON object")

    return fields


def find_issue(jira: Jira, project_key: str, label: str, open_only: bool = False) -> Optional[str]:
    jql = f'project = "{project_key}" AND labels = "{label}"'
    if open_only:
        jql += " AND statusCategory != Done"
    jql += " ORDER BY created DESC"
    issues = jira.enhanced_jql(jql, fields="key", limit=1).get("issues", [])

    return issues[0]["key"] if issues else None


def wait_until_searchable(jira: Jira, project_key: str, label: str, open_only: bool) -> bool:
    """Jira's search index lags behind issue creation; waiting lets the next run find the new issue."""
    deadline = time.monotonic() + SEARCHABLE_TIMEOUT_SECONDS
    while find_issue(jira, project_key, label, open_only) is None:
        if time.monotonic() >= deadline:
            return False
        time.sleep(SEARCHABLE_POLL_SECONDS)
    return True


def build_fields(
    project_key: str,
    issue_type: str,
    summary: str,
    description: Optional[str],
    labels: List[str],
    extra_fields: Dict[str, Any],
) -> Dict[str, Any]:
    overridden = [f for f in INPUT_FIELDS if f in extra_fields]
    if overridden:
        fail(f"jira-extra-fields must not set {', '.join(overridden)}, use the matching inputs")

    fields: Dict[str, Any] = {
        "project": {"key": project_key},
        "issuetype": {"name": issue_type},
        "summary": summary,
    }
    if description:
        fields["description"] = description
    if labels:
        fields["labels"] = labels
    fields.update(extra_fields)

    return fields


def write_github_output(key: str, value: str) -> None:
    out_path = os.getenv("GITHUB_OUTPUT")
    out_path = out_path.strip() if out_path else None

    if not out_path:
        return

    with open(out_path, "a", encoding="utf-8") as f:
        f.write(f"{key}={value}\n")


def main() -> None:
    jira_url = get_required_env("JIRA_URL")
    jira_user = get_required_env("JIRA_USER")
    jira_token = get_required_env("JIRA_TOKEN")
    project_key = get_required_env("JIRA_PROJECT_KEY").strip()
    summary = get_required_env("JIRA_SUMMARY").strip()
    issue_type = get_optional_env("JIRA_ISSUE_TYPE") or "Task"
    description = get_optional_env("JIRA_DESCRIPTION")
    labels = parse_labels(os.getenv("JIRA_LABELS"))
    match_labels = parse_labels(os.getenv("JIRA_MATCH_LABEL"))
    open_only_raw = get_optional_env("JIRA_MATCH_OPEN_ONLY") or "false"
    extra_fields = parse_extra_fields(os.getenv("JIRA_EXTRA_FIELDS"))

    if not PROJECT_KEY_PATTERN.match(project_key):
        fail(f"Invalid Jira project key: {project_key!r}")
    if "\n" in summary or "\r" in summary:
        fail("jira-summary must be a single line")
    if open_only_raw not in ("true", "false"):
        fail(f"jira-match-open-only must be true or false, got {open_only_raw!r}")
    open_only = open_only_raw == "true"
    if len(match_labels) > 1:
        fail("jira-match-label takes a single label")
    match_label = match_labels[0] if match_labels else None
    if match_label and match_label not in labels:
        labels.append(match_label)

    fields = build_fields(project_key, issue_type, summary, description, labels, extra_fields)
    jira = Jira(url=jira_url, username=jira_user, password=jira_token, cloud=True)

    try:
        issue_key = find_issue(jira, project_key, match_label, open_only) if match_label else None
        created = issue_key is None
        if created:
            issue_key = jira.issue_create(fields)["key"]
            print(f"Created {issue_key}: {summary}")
            if match_label and not wait_until_searchable(jira, project_key, match_label, open_only):
                print(f"Warning: {issue_key} is not searchable yet, a run started now could create a duplicate")
        else:
            print(f"{issue_key} already has the label {match_label}, not creating another issue")
    except HTTPError as e:
        print("HTTP error occurred.", file=sys.stderr)
        print(str(e), file=sys.stderr)
        sys.exit(1)

    write_github_output("issue-key", issue_key)
    write_github_output("created", "true" if created else "false")


if __name__ == "__main__":
    main()  # pragma: no cover
