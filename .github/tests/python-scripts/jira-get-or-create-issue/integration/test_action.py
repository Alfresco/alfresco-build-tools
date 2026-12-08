import os
import uuid

import pytest
import requests

JIRA_PROJECT_KEY = "OPSEXP"


def delete_issue(jira_url: str, user: str, token: str, issue_key: str) -> None:
    url = jira_url.rstrip("/") + f"/rest/api/2/issue/{issue_key}"
    r = requests.delete(url, auth=(user, token), timeout=30)
    if r.status_code not in (204, 404):
        r.raise_for_status()


def get_issue(jira_url: str, user: str, token: str, issue_key: str) -> dict:
    url = jira_url.rstrip("/") + f"/rest/api/2/issue/{issue_key}"
    r = requests.get(url, auth=(user, token), params={"fields": "summary,labels,issuetype"}, timeout=30)
    r.raise_for_status()
    return r.json()


def run_action_main(action_module, jira_env, tmp_path, monkeypatch, **inputs) -> dict:
    out_file = tmp_path / f"github_output_{uuid.uuid4().hex}.txt"
    monkeypatch.setenv("JIRA_URL", jira_env["jira_url"])
    monkeypatch.setenv("JIRA_USER", jira_env["jira_user"])
    monkeypatch.setenv("JIRA_TOKEN", jira_env["jira_token"])
    monkeypatch.setenv("JIRA_PROJECT_KEY", JIRA_PROJECT_KEY)
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    for name in (
        "JIRA_SUMMARY",
        "JIRA_ISSUE_TYPE",
        "JIRA_DESCRIPTION",
        "JIRA_LABELS",
        "JIRA_MATCH_LABEL",
        "JIRA_MATCH_OPEN_ONLY",
        "JIRA_EXTRA_FIELDS",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in inputs.items():
        monkeypatch.setenv(name, value)

    action_module.main()

    return dict(line.split("=", 1) for line in out_file.read_text(encoding="utf-8").splitlines())


@pytest.fixture
def jira_env():
    return {
        "jira_url": os.environ["JIRA_URL"],
        "jira_user": os.environ["JIRA_USER"],
        "jira_token": os.environ["JIRA_TOKEN"],
    }


@pytest.fixture
def unique_label() -> str:
    return f"build-tools-test-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def created_issue_keys(jira_env):
    created: list[str] = []
    yield created
    for key in created:
        try:
            delete_issue(jira_env["jira_url"], jira_env["jira_user"], jira_env["jira_token"], key)
        except requests.HTTPError:
            pass


@pytest.mark.integration
def test_find_issue_returns_none_for_unused_label(jira_env, unique_label, action_module):
    from atlassian import Jira

    jira = Jira(url=jira_env["jira_url"], username=jira_env["jira_user"], password=jira_env["jira_token"], cloud=True)

    assert action_module.find_issue(jira, JIRA_PROJECT_KEY, unique_label) is None


@pytest.mark.integration_pollution
def test_creates_then_reuses_issue_with_match_label(
    jira_env, unique_label, created_issue_keys, tmp_path, monkeypatch, action_module
):
    inputs = {
        "JIRA_SUMMARY": f"alfresco-build-tools jira-get-or-create-issue test {unique_label}",
        "JIRA_LABELS": "build-tools-test",
        "JIRA_MATCH_LABEL": unique_label,
    }

    first = run_action_main(action_module, jira_env, tmp_path, monkeypatch, **inputs)
    created_issue_keys.append(first["issue-key"])
    second = run_action_main(action_module, jira_env, tmp_path, monkeypatch, **inputs)

    assert first["created"] == "true"
    assert second == {"issue-key": first["issue-key"], "created": "false"}
    issue = get_issue(jira_env["jira_url"], jira_env["jira_user"], jira_env["jira_token"], first["issue-key"])
    assert issue["fields"]["summary"] == inputs["JIRA_SUMMARY"]
    assert sorted(issue["fields"]["labels"]) == sorted(["build-tools-test", unique_label])
    assert issue["fields"]["issuetype"]["name"] == "Task"
