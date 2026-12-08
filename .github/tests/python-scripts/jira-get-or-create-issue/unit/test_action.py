import json
from urllib.parse import parse_qs, urlparse

import pytest
import responses
from requests import HTTPError

BASE_URL = "https://example.atlassian.net"
SEARCH_URL = f"{BASE_URL}/rest/api/3/search/jql"
CREATE_URL = f"{BASE_URL}/rest/api/2/issue"
PROJECT_KEY = "OPSEXP"


@pytest.fixture
def jira():
    atlassian = pytest.importorskip("atlassian")
    return atlassian.Jira(url=BASE_URL, username="user", password="token", cloud=True)


@pytest.fixture
def github_output(tmp_path, monkeypatch):
    path = tmp_path / "output"
    path.write_text("")
    monkeypatch.setenv("GITHUB_OUTPUT", str(path))
    return path


@pytest.fixture
def required_env(monkeypatch):
    def _apply(**overrides):
        env = {
            "JIRA_URL": BASE_URL,
            "JIRA_USER": "user",
            "JIRA_TOKEN": "token",
            "JIRA_PROJECT_KEY": PROJECT_KEY,
            "JIRA_SUMMARY": "EKS upgrade to 1.36",
        }
        env.update(overrides)
        for name in (
            "JIRA_ISSUE_TYPE",
            "JIRA_DESCRIPTION",
            "JIRA_LABELS",
            "JIRA_MATCH_LABEL",
            "JIRA_MATCH_OPEN_ONLY",
            "JIRA_EXTRA_FIELDS",
        ):
            monkeypatch.delenv(name, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)

    return _apply


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch, action_module):
    monkeypatch.setattr(action_module.time, "sleep", lambda _: None)


def search_params(call):
    return {k: v[0] for k, v in parse_qs(urlparse(call.request.url).query).items()}


def outputs(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def test_get_required_env_returns_value(monkeypatch, action_module):
    monkeypatch.setenv("MY_VAR", "hello")

    assert action_module.get_required_env("MY_VAR") == "hello"


@pytest.mark.parametrize("value", [None, "", "   ", "\n\t"])
def test_get_required_env_exits_on_missing_or_blank(monkeypatch, capsys, value, action_module):
    if value is None:
        monkeypatch.delenv("MISSING_VAR", raising=False)
    else:
        monkeypatch.setenv("MISSING_VAR", value)

    with pytest.raises(SystemExit) as exc:
        action_module.get_required_env("MISSING_VAR")

    assert exc.value.code == 1
    assert "MISSING_VAR" in capsys.readouterr().err


@pytest.mark.parametrize("raw", [None, "", "  ", ",, ,"])
def test_parse_labels_empty(raw, action_module):
    assert action_module.parse_labels(raw) == []


def test_parse_labels_trims_drops_empty_and_dedupes_in_order(action_module):
    assert action_module.parse_labels(" b , a ,, b,c ") == ["b", "a", "c"]


@pytest.mark.parametrize("raw", ["has space", 'quo"te', "back\\slash", "new\nline"])
def test_parse_labels_rejects_labels_jira_or_jql_cannot_take(raw, capsys, action_module):
    with pytest.raises(SystemExit) as exc:
        action_module.parse_labels(raw)

    assert exc.value.code == 1
    assert "Invalid Jira label" in capsys.readouterr().err


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_parse_extra_fields_empty(raw, action_module):
    assert action_module.parse_extra_fields(raw) == {}


def test_parse_extra_fields_returns_object(action_module):
    raw = '{"customfield_13654": {"value": "Argon"}, "components": [{"name": "Repository"}]}'

    assert action_module.parse_extra_fields(raw) == {
        "customfield_13654": {"value": "Argon"},
        "components": [{"name": "Repository"}],
    }


@pytest.mark.parametrize("raw", ["{not json", '["a"]', '"text"', "42"])
def test_parse_extra_fields_rejects_non_object(raw, capsys, action_module):
    with pytest.raises(SystemExit) as exc:
        action_module.parse_extra_fields(raw)

    assert exc.value.code == 1
    assert "jira-extra-fields" in capsys.readouterr().err


@responses.activate
def test_find_issue_returns_key_of_issue_with_label(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json={"issues": [{"key": "OPSEXP-4635"}]}, status=200)

    assert action_module.find_issue(jira, PROJECT_KEY, "eks-upgrade-1.36") == "OPSEXP-4635"
    params = search_params(responses.calls[0])
    assert params["jql"] == 'project = "OPSEXP" AND labels = "eks-upgrade-1.36" ORDER BY created DESC'
    assert params["maxResults"] == "1"


@responses.activate
def test_find_issue_open_only_leaves_out_done_issues(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json={"issues": []}, status=200)

    action_module.find_issue(jira, PROJECT_KEY, "eks-upgrade-1.36", open_only=True)

    assert search_params(responses.calls[0])["jql"] == (
        'project = "OPSEXP" AND labels = "eks-upgrade-1.36" AND statusCategory != Done ORDER BY created DESC'
    )


@responses.activate
def test_find_issue_returns_none_without_match(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json={"issues": []}, status=200)

    assert action_module.find_issue(jira, PROJECT_KEY, "eks-upgrade-1.36") is None


@responses.activate
def test_find_issue_raises_on_http_error(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json={"errorMessages": ["bad jql"]}, status=400)

    with pytest.raises(HTTPError):
        action_module.find_issue(jira, PROJECT_KEY, "eks-upgrade-1.36")


def test_build_fields_minimal_leaves_out_empty_optional_fields(action_module):
    fields = action_module.build_fields(PROJECT_KEY, "Task", "Summary", None, [], {})

    assert fields == {"project": {"key": PROJECT_KEY}, "issuetype": {"name": "Task"}, "summary": "Summary"}


def test_build_fields_with_everything(action_module):
    fields = action_module.build_fields(
        PROJECT_KEY, "Bug", "Summary", "Details", ["a", "b"], {"customfield_1": {"value": "x"}}
    )

    assert fields == {
        "project": {"key": PROJECT_KEY},
        "issuetype": {"name": "Bug"},
        "summary": "Summary",
        "description": "Details",
        "labels": ["a", "b"],
        "customfield_1": {"value": "x"},
    }


@pytest.mark.parametrize("field", ["project", "issuetype", "summary", "description", "labels"])
def test_build_fields_rejects_extra_fields_overriding_an_input(field, capsys, action_module):
    with pytest.raises(SystemExit) as exc:
        action_module.build_fields(PROJECT_KEY, "Task", "Summary", None, [], {field: "x"})

    assert exc.value.code == 1
    assert field in capsys.readouterr().err


def test_write_github_output_appends(github_output, action_module):
    action_module.write_github_output("issue-key", "OPSEXP-1")
    action_module.write_github_output("created", "true")

    assert outputs(github_output) == {"issue-key": "OPSEXP-1", "created": "true"}


def test_write_github_output_without_file_is_a_noop(monkeypatch, action_module):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

    action_module.write_github_output("issue-key", "OPSEXP-1")


@responses.activate
def test_main_reuses_issue_with_match_label_without_creating(required_env, github_output, action_module):
    required_env(JIRA_MATCH_LABEL="eks-upgrade-1.36", JIRA_LABELS="eks-upgrade,eks-upgrade-1.36")
    responses.add(responses.GET, SEARCH_URL, json={"issues": [{"key": "OPSEXP-4635"}]}, status=200)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["GET"]
    assert outputs(github_output) == {"issue-key": "OPSEXP-4635", "created": "false"}


@responses.activate
def test_main_creates_issue_and_adds_match_label_when_none_matches(required_env, github_output, action_module):
    required_env(
        JIRA_MATCH_LABEL="eks-upgrade-1.36",
        JIRA_LABELS="eks-upgrade",
        JIRA_DESCRIPTION="Upgrade PR: https://example.com/pull/1",
        JIRA_EXTRA_FIELDS='{"customfield_1": {"value": "x"}}',
    )
    responses.add(responses.GET, SEARCH_URL, json={"issues": []}, status=200)
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-9999"}, status=201)
    responses.add(responses.GET, SEARCH_URL, json={"issues": []}, status=200)
    responses.add(responses.GET, SEARCH_URL, json={"issues": [{"key": "OPSEXP-9999"}]}, status=200)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["GET", "POST", "GET", "GET"]
    sent = json.loads(responses.calls[1].request.body)["fields"]
    assert sent == {
        "project": {"key": PROJECT_KEY},
        "issuetype": {"name": "Task"},
        "summary": "EKS upgrade to 1.36",
        "description": "Upgrade PR: https://example.com/pull/1",
        "labels": ["eks-upgrade", "eks-upgrade-1.36"],
        "customfield_1": {"value": "x"},
    }
    assert outputs(github_output) == {"issue-key": "OPSEXP-9999", "created": "true"}


@responses.activate
def test_main_without_match_label_always_creates(required_env, github_output, action_module):
    required_env(JIRA_ISSUE_TYPE="Bug")
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-10000"}, status=201)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["POST"]
    assert json.loads(responses.calls[0].request.body)["fields"]["issuetype"] == {"name": "Bug"}
    assert outputs(github_output) == {"issue-key": "OPSEXP-10000", "created": "true"}


@responses.activate
def test_main_exits_without_outputs_on_http_error(required_env, github_output, capsys, action_module):
    required_env()
    responses.add(responses.POST, CREATE_URL, json={"errorMessages": ["no permission"]}, status=403)

    with pytest.raises(SystemExit) as exc:
        action_module.main()

    assert exc.value.code == 1
    assert "HTTP error" in capsys.readouterr().err
    assert github_output.read_text() == ""


@pytest.mark.parametrize(
    "overrides",
    [
        {"JIRA_SUMMARY": "first line\nsecond line"},
        {"JIRA_PROJECT_KEY": 'OPSEXP" OR project = "X'},
        {"JIRA_PROJECT_KEY": "opsexp"},
        {"JIRA_MATCH_LABEL": "has space"},
        {"JIRA_MATCH_LABEL": "one,two"},
    ],
)
@responses.activate
def test_main_rejects_invalid_input_before_calling_jira(overrides, required_env, github_output, action_module):
    required_env(**overrides)

    with pytest.raises(SystemExit) as exc:
        action_module.main()

    assert exc.value.code == 1
    assert len(responses.calls) == 0
    assert github_output.read_text() == ""


@responses.activate
def test_main_open_only_searches_open_issues(required_env, github_output, action_module):
    required_env(JIRA_MATCH_LABEL="pipeline-failure", JIRA_MATCH_OPEN_ONLY="true")
    responses.add(responses.GET, SEARCH_URL, json={"issues": [{"key": "OPSEXP-7"}]}, status=200)

    action_module.main()

    assert "AND statusCategory != Done" in search_params(responses.calls[0])["jql"]
    assert outputs(github_output) == {"issue-key": "OPSEXP-7", "created": "false"}


@pytest.mark.parametrize("value", ["yes", "1", "TRUE "])
@responses.activate
def test_main_rejects_invalid_open_only_before_calling_jira(value, required_env, github_output, action_module):
    required_env(JIRA_MATCH_LABEL="pipeline-failure", JIRA_MATCH_OPEN_ONLY=value)

    with pytest.raises(SystemExit) as exc:
        action_module.main()

    assert exc.value.code == 1
    assert len(responses.calls) == 0


@responses.activate
def test_main_warns_but_succeeds_when_created_issue_is_not_searchable_in_time(
    required_env, github_output, capsys, monkeypatch, action_module
):
    required_env(JIRA_MATCH_LABEL="eks-upgrade-1.36")
    monkeypatch.setattr(action_module, "SEARCHABLE_TIMEOUT_SECONDS", 0)
    responses.add(responses.GET, SEARCH_URL, json={"issues": []}, status=200)
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-9999"}, status=201)

    action_module.main()

    assert "not searchable yet" in capsys.readouterr().out
    assert outputs(github_output) == {"issue-key": "OPSEXP-9999", "created": "true"}


@responses.activate
def test_main_without_match_label_does_not_wait_for_search(required_env, github_output, action_module):
    required_env()
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-10001"}, status=201)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["POST"]
