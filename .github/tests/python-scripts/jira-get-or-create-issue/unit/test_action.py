import json
from urllib.parse import parse_qs, urlparse

import pytest
import responses
from requests import HTTPError

BASE_URL = "https://example.atlassian.net"
SEARCH_URL = f"{BASE_URL}/rest/api/3/search/jql"
CREATE_URL = f"{BASE_URL}/rest/api/2/issue"
PROJECT_KEY = "OPSEXP"
SUMMARY = "EKS upgrade to 1.36 (1.35 EOL 2027-03-27)"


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
            "JIRA_SUMMARY": SUMMARY,
        }
        env.update(overrides)
        for name in (
            "JIRA_ISSUE_TYPE",
            "JIRA_DESCRIPTION",
            "JIRA_LABELS",
            "JIRA_MATCH_ON",
            "JIRA_OPEN_ONLY",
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


def found(*issues, is_last=True):
    return {"issues": [{"key": key, "fields": {"summary": summary}} for key, summary in issues], "isLast": is_last}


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


@pytest.mark.parametrize("raw", [None, "", "  ", ", ,"])
def test_parse_match_on_empty(raw, action_module):
    assert action_module.parse_match_on(raw) == []


def test_parse_match_on_trims_and_dedupes_in_order(action_module):
    assert action_module.parse_match_on(" labels, summary ,labels") == ["labels", "summary"]


@pytest.mark.parametrize("raw", ["title", "summary,status", "Summary"])
def test_parse_match_on_rejects_unknown_fields(raw, capsys, action_module):
    with pytest.raises(SystemExit) as exc:
        action_module.parse_match_on(raw)

    assert exc.value.code == 1
    assert "summary, labels" in capsys.readouterr().err


@pytest.mark.parametrize(
    "summary,expected",
    [
        (SUMMARY, r"\"EKS upgrade to 1.36 (1.35 EOL 2027-03-27)\""),
        ('Say "hi" now', r"\"Say \\\"hi\\\" now\""),
        ("back\\slash", r"\"back\\\\slash\""),
        ("[x] *y* {z} ^ ~ : + ! & | ?", r"\"[x] *y* {z} ^ ~ : + ! & | ?\""),
    ],
)
def test_jql_summary_phrase_keeps_the_text_and_escapes_quotes_and_backslashes(summary, expected, action_module):
    assert action_module.jql_summary_phrase(summary) == expected


def test_build_jql_on_labels(action_module):
    jql = action_module.build_jql(PROJECT_KEY, ["labels"], SUMMARY, ["eks-upgrade", "eks-upgrade-1.36"], False)

    assert jql == 'project = "OPSEXP" AND labels = "eks-upgrade" AND labels = "eks-upgrade-1.36" ORDER BY created DESC'


def test_build_jql_on_summary_searches_the_exact_text_as_a_phrase(action_module):
    jql = action_module.build_jql(PROJECT_KEY, ["summary"], SUMMARY, ["ignored"], False)

    assert (
        jql == r'project = "OPSEXP" AND summary ~ "\"EKS upgrade to 1.36 (1.35 EOL 2027-03-27)\"" ORDER BY created DESC'
    )


def test_build_jql_on_both_and_open_only(action_module):
    jql = action_module.build_jql(PROJECT_KEY, ["summary", "labels"], "Nightly failing", ["pipeline"], True)

    assert jql == (
        'project = "OPSEXP" AND labels = "pipeline" AND summary ~ "\\"Nightly failing\\""'
        " AND statusCategory != Done ORDER BY created DESC"
    )


@responses.activate
def test_find_issue_returns_the_single_match(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-4635", SUMMARY)), status=200)

    assert action_module.find_issue(jira, "the jql", ["labels"], SUMMARY) == "OPSEXP-4635"
    params = search_params(responses.calls[0])
    assert params["jql"] == "the jql"
    assert params["fields"] == "summary"
    assert params["maxResults"] == "100"


@responses.activate
def test_find_issue_returns_none_without_match(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json=found(), status=200)

    assert action_module.find_issue(jira, "the jql", ["labels"], SUMMARY) is None


@responses.activate
def test_find_issue_on_summary_keeps_only_exact_summaries(jira, action_module):
    responses.add(
        responses.GET,
        SEARCH_URL,
        json=found(("OPSEXP-3", SUMMARY + " follow-up"), ("OPSEXP-2", SUMMARY), ("OPSEXP-1", SUMMARY.lower())),
        status=200,
    )

    assert action_module.find_issue(jira, "the jql", ["summary"], SUMMARY) == "OPSEXP-2"


@responses.activate
def test_find_issue_on_summary_without_exact_match_returns_none(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-3", SUMMARY + " follow-up")), status=200)

    assert action_module.find_issue(jira, "the jql", ["summary"], SUMMARY) is None


@responses.activate
def test_find_issue_fails_listing_keys_when_several_match(jira, capsys, action_module):
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-2", SUMMARY), ("OPSEXP-1", SUMMARY)), status=200)

    with pytest.raises(SystemExit) as exc:
        action_module.find_issue(jira, "the jql", ["summary", "labels"], SUMMARY)

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "OPSEXP-2" in err and "OPSEXP-1" in err


@responses.activate
def test_find_issue_fails_when_candidates_do_not_fit_one_page(jira, capsys, action_module):
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-3", "other"), is_last=False), status=200)

    with pytest.raises(SystemExit) as exc:
        action_module.find_issue(jira, "the jql", ["summary"], SUMMARY)

    assert exc.value.code == 1
    assert "jira-match-on" in capsys.readouterr().err


@responses.activate
def test_find_issue_raises_on_http_error(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json={"errorMessages": ["bad jql"]}, status=400)

    with pytest.raises(HTTPError):
        action_module.find_issue(jira, "the jql", ["labels"], SUMMARY)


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
def test_main_reuses_the_matching_issue_without_creating(required_env, github_output, action_module):
    required_env(JIRA_MATCH_ON="labels", JIRA_LABELS="eks-upgrade,eks-upgrade-1.36")
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-4635", "edited by hand")), status=200)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["GET"]
    assert 'labels = "eks-upgrade-1.36"' in search_params(responses.calls[0])["jql"]
    assert outputs(github_output) == {"issue-key": "OPSEXP-4635", "created": "false"}


@responses.activate
def test_main_creates_and_waits_until_the_issue_is_searchable(required_env, github_output, action_module):
    required_env(
        JIRA_MATCH_ON="summary,labels",
        JIRA_LABELS="eks-upgrade,eks-upgrade-1.36",
        JIRA_DESCRIPTION="Upgrade PR: https://example.com/pull/1",
        JIRA_EXTRA_FIELDS='{"customfield_1": {"value": "x"}}',
    )
    responses.add(responses.GET, SEARCH_URL, json=found(), status=200)
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-9999"}, status=201)
    responses.add(responses.GET, SEARCH_URL, json=found(), status=200)
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-9999", SUMMARY)), status=200)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["GET", "POST", "GET", "GET"]
    assert json.loads(responses.calls[1].request.body)["fields"] == {
        "project": {"key": PROJECT_KEY},
        "issuetype": {"name": "Task"},
        "summary": SUMMARY,
        "description": "Upgrade PR: https://example.com/pull/1",
        "labels": ["eks-upgrade", "eks-upgrade-1.36"],
        "customfield_1": {"value": "x"},
    }
    assert outputs(github_output) == {"issue-key": "OPSEXP-9999", "created": "true"}


@responses.activate
def test_main_without_match_on_always_creates_without_searching(required_env, github_output, action_module):
    required_env(JIRA_ISSUE_TYPE="Bug", JIRA_LABELS="pipeline")
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-10000"}, status=201)

    action_module.main()

    assert [c.request.method for c in responses.calls] == ["POST"]
    assert json.loads(responses.calls[0].request.body)["fields"]["issuetype"] == {"name": "Bug"}
    assert outputs(github_output) == {"issue-key": "OPSEXP-10000", "created": "true"}


@responses.activate
def test_main_does_not_create_when_several_issues_match(required_env, github_output, action_module):
    required_env(JIRA_MATCH_ON="labels", JIRA_LABELS="eks-upgrade-1.36")
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-2", "a"), ("OPSEXP-1", "b")), status=200)

    with pytest.raises(SystemExit) as exc:
        action_module.main()

    assert exc.value.code == 1
    assert [c.request.method for c in responses.calls] == ["GET"]
    assert github_output.read_text() == ""


@responses.activate
def test_main_fails_when_a_parallel_run_created_a_duplicate(required_env, github_output, capsys, action_module):
    required_env(JIRA_MATCH_ON="labels", JIRA_LABELS="eks-upgrade-1.36")
    responses.add(responses.GET, SEARCH_URL, json=found(), status=200)
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-9999"}, status=201)
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-9999", "a"), ("OPSEXP-9998", "b")), status=200)

    with pytest.raises(SystemExit) as exc:
        action_module.main()

    assert exc.value.code == 1
    assert "OPSEXP-9998" in capsys.readouterr().err


@responses.activate
def test_main_warns_but_succeeds_when_created_issue_is_not_searchable_in_time(
    required_env, github_output, capsys, monkeypatch, action_module
):
    required_env(JIRA_MATCH_ON="labels", JIRA_LABELS="eks-upgrade-1.36")
    monkeypatch.setattr(action_module, "SEARCHABLE_TIMEOUT_SECONDS", 0)
    responses.add(responses.GET, SEARCH_URL, json=found(), status=200)
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-9999"}, status=201)

    action_module.main()

    assert "not searchable yet" in capsys.readouterr().out
    assert outputs(github_output) == {"issue-key": "OPSEXP-9999", "created": "true"}


@responses.activate
def test_main_open_only_leaves_out_done_issues(required_env, github_output, action_module):
    required_env(JIRA_MATCH_ON="labels", JIRA_LABELS="pipeline-failure", JIRA_OPEN_ONLY="true")
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-7", "a")), status=200)

    action_module.main()

    assert "AND statusCategory != Done" in search_params(responses.calls[0])["jql"]
    assert outputs(github_output) == {"issue-key": "OPSEXP-7", "created": "false"}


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
        {"JIRA_LABELS": "has space"},
        {"JIRA_MATCH_ON": "labels"},
        {"JIRA_MATCH_ON": "title"},
        {"JIRA_MATCH_ON": "summary", "JIRA_SUMMARY": "!!!"},
        {"JIRA_MATCH_ON": "labels", "JIRA_LABELS": "a", "JIRA_OPEN_ONLY": "yes"},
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
def test_main_fails_when_a_parallel_run_issue_becomes_searchable_first(
    required_env, github_output, capsys, action_module
):
    required_env(JIRA_MATCH_ON="labels", JIRA_LABELS="eks-upgrade-1.36")
    responses.add(responses.GET, SEARCH_URL, json=found(), status=200)
    responses.add(responses.POST, CREATE_URL, json={"key": "OPSEXP-9999"}, status=201)
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-9998", "a")), status=200)

    with pytest.raises(SystemExit) as exc:
        action_module.main()

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "OPSEXP-9998" in err and "OPSEXP-9999" in err


@responses.activate
def test_find_matches_returns_all_exact_keys_without_failing(jira, action_module):
    responses.add(responses.GET, SEARCH_URL, json=found(("OPSEXP-2", SUMMARY), ("OPSEXP-1", SUMMARY)), status=200)

    assert action_module.find_matches(jira, "the jql", ["summary"], SUMMARY) == ["OPSEXP-2", "OPSEXP-1"]
