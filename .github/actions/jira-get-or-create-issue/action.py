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
MATCH_FIELDS = ("summary", "labels")
SEARCH_PAGE_SIZE = 100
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


def parse_match_on(raw: Optional[str]) -> List[str]:
    fields: List[str] = []

    for field in (raw or "").split(","):
        field = field.strip()
        if not field:
            continue
        if field not in MATCH_FIELDS:
            fail(f"jira-match-on only takes {', '.join(MATCH_FIELDS)}, got {field!r}")
        if field not in fields:
            fields.append(field)

    return fields


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


# Jira's text search splits "1.36" or "2027-03-27" differently from a regex, so the summary is searched as typed.
def jql_summary_phrase(summary: str) -> str:
    return escape(f'"{escape(summary)}"')


def build_jql(project_key: str, match_on: List[str], summary: str, labels: List[str], open_only: bool) -> str:
    clauses = [f'project = "{project_key}"']
    if "labels" in match_on:
        clauses += [f'labels = "{label}"' for label in labels]
    if "summary" in match_on:
        clauses.append(f'summary ~ "{jql_summary_phrase(summary)}"')
    if open_only:
        clauses.append("statusCategory != Done")

    return " AND ".join(clauses) + " ORDER BY created DESC"


def find_matches(jira: Jira, jql: str, match_on: List[str], summary: str) -> List[str]:
    result = jira.enhanced_jql(jql, fields="summary", limit=SEARCH_PAGE_SIZE)
    if not result.get("isLast", True):
        fail(f"More than {SEARCH_PAGE_SIZE} issues to compare, add fields to jira-match-on to narrow the search")

    issues = result.get("issues", [])
    if "summary" in match_on:
        issues = [issue for issue in issues if issue["fields"]["summary"] == summary]

    return [issue["key"] for issue in issues]


def find_issue(jira: Jira, jql: str, match_on: List[str], summary: str) -> Optional[str]:
    keys = find_matches(jira, jql, match_on, summary)
    if len(keys) > 1:
        fail(f"Several issues match ({', '.join(keys)}), so none is returned")

    return keys[0] if keys else None


def wait_until_searchable(jira: Jira, jql: str, match_on: List[str], summary: str, issue_key: str) -> bool:
    """Jira's search index lags behind issue creation; waiting lets the next run find the new issue."""
    deadline = time.monotonic() + SEARCHABLE_TIMEOUT_SECONDS
    while True:
        keys = find_matches(jira, jql, match_on, summary)
        others = [key for key in keys if key != issue_key]
        if others:
            fail(f"Created {issue_key}, but {', '.join(others)} also matches, likely from a run at the same time")
        if issue_key in keys:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(SEARCHABLE_POLL_SECONDS)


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
    match_on = parse_match_on(os.getenv("JIRA_MATCH_ON"))
    open_only_raw = get_optional_env("JIRA_OPEN_ONLY") or "false"
    extra_fields = parse_extra_fields(os.getenv("JIRA_EXTRA_FIELDS"))

    if not PROJECT_KEY_PATTERN.match(project_key):
        fail(f"Invalid Jira project key: {project_key!r}")
    if "\n" in summary or "\r" in summary:
        fail("jira-summary must be a single line")
    if open_only_raw not in ("true", "false"):
        fail(f"jira-open-only must be true or false, got {open_only_raw!r}")
    open_only = open_only_raw == "true"
    if "labels" in match_on and not labels:
        fail("jira-match-on includes labels, but jira-labels is empty")
    if "summary" in match_on and not re.search(r"\w", summary):
        fail("jira-match-on includes summary, but jira-summary has no words to search for")

    fields = build_fields(project_key, issue_type, summary, description, labels, extra_fields)
    jql = build_jql(project_key, match_on, summary, labels, open_only) if match_on else None
    jira = Jira(url=jira_url, username=jira_user, password=jira_token, cloud=True)

    try:
        issue_key = find_issue(jira, jql, match_on, summary) if jql else None
        created = issue_key is None
        if created:
            issue_key = jira.issue_create(fields)["key"]
            print(f"Created {issue_key}: {summary}")
            if jql and not wait_until_searchable(jira, jql, match_on, summary, issue_key):
                print(f"Warning: {issue_key} is not searchable yet, a run started now could create a duplicate")
        else:
            print(f"{issue_key} matches on {', '.join(match_on)}, not creating another issue")
    except HTTPError as e:
        print("HTTP error occurred.", file=sys.stderr)
        print(str(e), file=sys.stderr)
        sys.exit(1)

    write_github_output("issue-key", issue_key)
    write_github_output("created", "true" if created else "false")


if __name__ == "__main__":
    main()  # pragma: no cover
