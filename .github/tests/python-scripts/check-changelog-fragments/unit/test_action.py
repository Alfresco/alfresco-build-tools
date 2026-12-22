import json
import subprocess
from pathlib import Path

import pytest

DIR = "changelog.d"
FRAGMENT = f"{DIR}/ACS-1-thing.md"


def fragment(**overrides) -> str:
    fields = {"type": "fixed", "title": "A title", "issues": "[ACS-1]", "audience": "public"}
    fields.update(overrides)
    body = fields.pop("body", "")
    lines = [f"{key}: {value}" for key, value in fields.items() if value is not None]
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit_files(repo: Path, files: dict, message: str) -> None:
    for path, text in files.items():
        target = repo / path
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message)


@pytest.fixture
def problems(action_module):
    def run_check(files, statuses=None, require_fragment=True):
        changes = [((statuses or {}).get(path, "A"), path) for path in files]
        return action_module.check(changes, files.__getitem__, DIR, require_fragment)

    return run_check


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with a master branch and a pull request branch; merge(files) returns the merge commit."""
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "--quiet", "-b", "master")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "Test")
    git(path, "config", "commit.gpgsign", "false")
    commit_files(path, {f"{DIR}/README.md": "# Fragments\n", f"{DIR}/ACS-9-old.md": fragment(issues="[ACS-9]")}, "base")
    git(path, "switch", "--quiet", "-c", "pr")
    monkeypatch.chdir(path)

    class Repo:
        root = path

        @staticmethod
        def merge(files, base_files=None):
            commit_files(path, files, "pr")
            git(path, "switch", "--quiet", "master")
            commit_files(path, base_files or {"other.txt": "x"}, "master moves on")
            git(path, "merge", "--quiet", "--no-ff", "-m", "merge", "pr")
            return git(path, "rev-parse", "HEAD")

    return Repo


@pytest.fixture
def run_action(action_module, capsys, tmp_path):
    """run(sha, labels=(), **env) runs the action for a pull request that carries the given labels."""

    def run(sha, labels=(), **env):
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"pull_request": {"labels": [{"name": name} for name in labels]}}))
        values = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_SHA": sha, "GITHUB_EVENT_PATH": str(event)}
        values.update(env)
        code = action_module.run(values)
        return code, capsys.readouterr().out

    return run


# --- check(): which files are checked and whether a fragment is required ---


def test_valid_fragment_passes(problems):
    assert problems({FRAGMENT: fragment()}) == []


def test_no_fragment_fails(problems):
    result = problems({})
    assert len(result) == 1
    assert result[0].path is None
    assert "no changelog fragment" in result[0].message


def test_no_fragment_passes_when_not_required(problems):
    assert problems({}, require_fragment=False) == []


def test_readme_is_not_a_fragment(problems):
    assert "no changelog fragment" in problems({f"{DIR}/README.md": "# x"})[0].message


def test_modified_fragment_is_checked_but_does_not_count_as_added(problems):
    result = problems({FRAGMENT: fragment(type="bugfix")}, statuses={FRAGMENT: "M"})
    assert [p.path for p in result] == [FRAGMENT, None]


def test_deleted_fragment_is_ignored(action_module):
    changes = [("D", f"{DIR}/ACS-1-gone.md"), ("A", f"{DIR}/ACS-2-new.md")]
    files = {f"{DIR}/ACS-2-new.md": fragment(issues="[ACS-2]")}
    assert action_module.check(changes, files.__getitem__, DIR, True) == []


def test_files_outside_the_directory_are_ignored(action_module):
    changes = [("A", "src/ACS-1-thing.md"), ("A", "changelog.d-other/ACS-1-thing.md")]
    assert action_module.check(changes, {}.__getitem__, DIR, False) == []


def test_fragment_in_a_subdirectory_fails(action_module):
    changes = [("A", f"{DIR}/sub/ACS-1-thing.md")]
    result = action_module.check(changes, {}.__getitem__, DIR, False)
    assert len(result) == 1
    assert "subdirectory" in result[0].message


def test_fragment_changes_lists_checked_files(action_module):
    changes = [("A", FRAGMENT), ("D", f"{DIR}/ACS-2-x.md"), ("M", f"{DIR}/README.md"), ("M", "pom.xml")]
    assert action_module.fragment_changes(changes, DIR) == [("A", FRAGMENT)]


# --- check(): file name ---


@pytest.mark.parametrize(
    "name",
    ["ACS-1.md", "acs-1-thing.md", "ACS-1-Thing.md", "ACS-1-thing.txt", "ACS-1-some_thing.md", "ACS-1--thing.md"],
)
def test_bad_file_name_fails(problems, name):
    result = problems({f"{DIR}/{name}": fragment()})
    assert len(result) == 1, result
    assert "<JIRA-KEY>-<slug>.md" in result[0].message


def test_key_in_file_name_must_be_in_issues(problems):
    result = problems({f"{DIR}/ACS-2-thing.md": fragment(issues="[ACS-1]")})
    assert len(result) == 1
    assert "ACS-2" in result[0].message


def test_several_issues_are_allowed(problems):
    assert problems({FRAGMENT: fragment(issues="[MNT-5, ACS-1]")}) == []


# --- check(): front matter ---


def front_matter_problems(problems, text):
    return [p.message for p in problems({FRAGMENT: text})]


def test_problems_name_the_file(problems):
    assert problems({FRAGMENT: "no front matter"})[0].path == FRAGMENT


def test_no_front_matter_fails(problems):
    assert "front matter" in front_matter_problems(problems, "just text\n")[0]


def test_invalid_yaml_fails(problems):
    assert "YAML" in front_matter_problems(problems, "---\ntype: [fixed\n---\n")[0]


def test_front_matter_must_be_a_mapping(problems):
    assert "mapping" in front_matter_problems(problems, "---\n- fixed\n---\n")[0]


def test_empty_front_matter_reports_every_required_field(problems):
    messages = front_matter_problems(problems, "---\n\n---\n")
    assert messages == ["missing type", "missing title", "missing issues", "missing audience"]


@pytest.mark.parametrize("name", ["type", "title", "issues", "audience"])
def test_each_required_field(problems, name):
    assert f"missing {name}" in front_matter_problems(problems, fragment(**{name: None}))


def test_unknown_type_fails(problems):
    assert "type 'bugfix'" in front_matter_problems(problems, fragment(type="bugfix"))[0]


def test_unknown_audience_fails(problems):
    assert "audience 'everyone'" in front_matter_problems(problems, fragment(audience="everyone"))[0]


@pytest.mark.parametrize("issues", ["[acs-1]", "ACS-1", "[ACS-1, 42]"])
def test_issues_must_be_a_list_of_jira_keys(problems, issues):
    assert "issues must be a list" in front_matter_problems(problems, fragment(issues=issues))[0]


def test_breaking_must_be_boolean(problems):
    assert "breaking must be true or false" in front_matter_problems(problems, fragment(breaking="yes please"))[0]


def test_breaking_change_needs_a_body(problems):
    assert "breaking change needs a body" in front_matter_problems(problems, fragment(breaking="true"))[0]


def test_breaking_change_with_a_body_passes(problems):
    assert problems({FRAGMENT: fragment(breaking="true", body="Set foo=bar.\n")}) == []


def test_all_problems_are_reported(problems):
    result = problems({f"{DIR}/bad.md": fragment(type="bugfix", audience="all")})
    assert len(result) == 3, result


# --- annotation() ---


def test_annotation_with_a_file(action_module):
    problem = action_module.Problem("type 'x' is wrong", "changelog.d/a,b:c.md")
    assert action_module.annotation(problem) == "::error file=changelog.d/a%2Cb%3Ac.md::type 'x' is wrong"


def test_annotation_without_a_file(action_module):
    assert action_module.annotation(action_module.Problem("no fragment")) == "::error::no fragment"


def test_annotation_escapes_multiline_messages(action_module):
    problem = action_module.Problem("bad YAML:\r\n  line 2, 100%")
    assert action_module.annotation(problem) == "::error::bad YAML:%0D%0A  line 2, 100%25"


# --- run(): end to end against a real pull request merge commit ---


def test_run_passes_for_a_valid_fragment(repo, run_action):
    sha = repo.merge({FRAGMENT: fragment()})
    code, out = run_action(sha)
    assert code == 0
    assert "1 fragment(s) checked" in out


def test_run_reports_invalid_fragments_as_annotations(repo, run_action):
    sha = repo.merge({FRAGMENT: fragment(type="bugfix")})
    code, out = run_action(sha)
    assert code == 1
    assert f"::error file={FRAGMENT}::type 'bugfix'" in out


def test_run_fails_without_a_fragment(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"})
    code, out = run_action(sha)
    assert code == 1
    assert "::error::no changelog fragment added" in out


def test_run_passes_without_a_fragment_when_the_default_skip_label_is_set(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"})
    code, out = run_action(sha, labels=["bug", "no-changelog"])
    assert code == 0
    assert "0 fragment(s) checked" in out


def test_run_uses_a_custom_skip_label(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"})
    code, out = run_action(sha, labels=["skip-changelog"], SKIP_LABEL="skip-changelog")
    assert code == 0, out


def test_run_still_requires_a_fragment_when_another_label_is_set(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"})
    code, out = run_action(sha, labels=["skip-changelog", "bug"])
    assert code == 1
    assert "no changelog fragment added" in out


def test_run_skip_label_is_matched_exactly(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"})
    code, _ = run_action(sha, labels=["no-changelog-needed", "No-Changelog"])
    assert code == 1


def test_run_ignores_labels_when_the_skip_label_is_empty(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"})
    code, out = run_action(sha, labels=["no-changelog", ""], SKIP_LABEL="")
    assert code == 1
    assert "no changelog fragment added" in out


def test_run_validates_fragments_even_when_the_skip_label_is_set(repo, run_action):
    sha = repo.merge({FRAGMENT: fragment(type="bugfix")})
    code, out = run_action(sha, labels=["no-changelog"])
    assert code == 1
    assert f"::error file={FRAGMENT}::type 'bugfix'" in out


def test_run_validates_an_edited_fragment_when_the_skip_label_is_set(repo, run_action):
    sha = repo.merge({f"{DIR}/ACS-9-old.md": fragment(type="bugfix", issues="[ACS-9]")})
    code, out = run_action(sha, labels=["no-changelog"])
    assert code == 1
    assert f"::error file={DIR}/ACS-9-old.md::type 'bugfix'" in out


def test_run_ignores_fragments_added_on_the_base_branch(repo, run_action):
    sha = repo.merge({"pom.xml": "<project/>"}, base_files={f"{DIR}/bad.md": "broken"})
    code, out = run_action(sha, labels=["no-changelog"])
    assert code == 0, out


def test_run_reads_fragments_from_the_merge_commit_not_the_working_tree(repo, run_action):
    sha = repo.merge({FRAGMENT: fragment()})
    (repo.root / FRAGMENT).write_text("broken")
    code, out = run_action(sha)
    assert code == 0, out


def test_run_checks_a_renamed_fragment_under_its_new_name(repo, run_action):
    sha = repo.merge({f"{DIR}/ACS-9-old.md": None, f"{DIR}/ACS-9-Renamed.md": fragment(issues="[ACS-9]")})
    code, out = run_action(sha)
    assert code == 1
    assert f"::error file={DIR}/ACS-9-Renamed.md::file name" in out


def test_run_uses_a_custom_directory(repo, run_action):
    sha = repo.merge({"notes/ACS-1-thing.md": fragment()})
    code, out = run_action(sha, CHANGELOG_DIRECTORY="notes/")
    assert code == 0, out


def test_run_fetches_the_base_parent_of_a_shallow_checkout(repo, run_action, tmp_path, monkeypatch):
    sha = repo.merge({FRAGMENT: fragment()})
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", "--depth", "1", "--branch", "master", repo.root.as_uri(), str(clone))
    monkeypatch.chdir(clone)
    code, out = run_action(sha)
    assert code == 0, out


def test_run_reports_git_failures(repo, run_action):
    code, out = run_action("0" * 40)
    assert code == 1
    assert out.startswith("::error::git ")


def test_run_refuses_other_events(run_action):
    code, out = run_action("abc", GITHUB_EVENT_NAME="push")
    assert code == 1
    assert "pull_request" in out


def test_run_fails_when_the_event_payload_is_missing(run_action, tmp_path):
    code, out = run_action("abc", GITHUB_EVENT_PATH=str(tmp_path / "missing.json"))
    assert code == 1
    assert "event payload" in out


def test_run_fails_when_the_event_payload_is_not_json(run_action, tmp_path):
    payload = tmp_path / "bad.json"
    payload.write_text("not json")
    code, out = run_action("abc", GITHUB_EVENT_PATH=str(payload))
    assert code == 1
    assert "event payload" in out


def test_run_rejects_an_empty_directory(run_action):
    code, out = run_action("abc", CHANGELOG_DIRECTORY="/")
    assert code == 1
    assert "directory" in out


def test_main_exits_with_the_run_result(action_module, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    with pytest.raises(SystemExit) as exit_info:
        action_module.main()
    assert exit_info.value.code == 1
