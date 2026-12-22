#!/usr/bin/env python3
"""Check the changelog fragments a pull request adds or changes.

Compares the pull request merge commit with its first parent, the base branch. Every added or
modified fragment must be named <JIRA-KEY>-<slug>.md and have valid front matter, and the pull
request must add at least one fragment unless it carries the SKIP_LABEL label. Fragments are
validated either way.
"""

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Callable, List, Mapping, Optional, Tuple

import yaml

TYPES = ["added", "changed", "deprecated", "removed", "fixed", "security"]
AUDIENCES = ["public", "internal"]
REQUIRED_FIELDS = ["type", "title", "issues", "audience"]
ISSUE_KEY = re.compile(r"^[A-Z][A-Z0-9]+-[0-9]+$")
FILE_NAME = re.compile(r"^(?P<key>[A-Z][A-Z0-9]+-[0-9]+)-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n?---[ \t]*(?:\n(.*))?\Z", re.DOTALL)
README = "README.md"
DEFAULT_SKIP_LABEL = "no-changelog"

Change = Tuple[str, str]


@dataclass(frozen=True)
class Problem:
    message: str
    path: Optional[str] = None


class ConfigError(ValueError):
    pass


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def ensure_parent(sha: str) -> None:
    """Fetch the base parent of the merge commit, which a depth 1 checkout does not have."""
    has_parent = subprocess.run(["git", "cat-file", "-e", f"{sha}^1"], capture_output=True).returncode == 0
    if not has_parent:
        _git("fetch", "--quiet", "--no-tags", "--depth=2", "origin", sha)


def list_changes(sha: str, directory: str) -> List[Change]:
    """(status, path) for each file under directory that the pull request changes; renames are a delete and an add."""
    fields = _git("diff", "--name-status", "--no-renames", "-z", f"{sha}^1", sha, "--", directory).split("\0")
    return [(status[0], path) for status, path in zip(fields[0::2], fields[1::2])]


def read_at(sha: str) -> Callable[[str], str]:
    return lambda path: _git("show", f"{sha}:{path}")


def fragment_changes(changes: List[Change], directory: str) -> List[Change]:
    """The added or modified files under directory, except its README."""
    root = PurePosixPath(directory)
    return [
        (status, path)
        for status, path in changes
        if status != "D" and PurePosixPath(path).is_relative_to(root) and PurePosixPath(path) != root / README
    ]


def _check_front_matter(text: str) -> Tuple[List[str], dict]:
    match = FRONT_MATTER.match(text)
    if not match:
        return ["no front matter between '---' lines"], {}
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as e:
        return [f"front matter is not valid YAML: {e}"], {}
    if not isinstance(meta, dict):
        return ["front matter must be a mapping"], {}

    errors = [f"missing {name}" for name in REQUIRED_FIELDS if not meta.get(name)]
    if meta.get("type") and meta["type"] not in TYPES:
        errors.append(f"type '{meta['type']}' is not one of {', '.join(TYPES)}")
    if meta.get("audience") and meta["audience"] not in AUDIENCES:
        errors.append(f"audience '{meta['audience']}' is not one of {', '.join(AUDIENCES)}")
    issues = meta.get("issues")
    if issues and (not isinstance(issues, list) or not all(isinstance(i, str) and ISSUE_KEY.match(i) for i in issues)):
        errors.append("issues must be a list of Jira keys, e.g. [ACS-12345]")

    breaking = meta.get("breaking", False)
    if not isinstance(breaking, bool):
        errors.append("breaking must be true or false")
    elif breaking and not (match.group(2) or "").strip():
        errors.append("a breaking change needs a body that explains the migration")
    return errors, meta


def _check_fragment(path: str, text: str) -> List[Problem]:
    errors = []
    name_match = FILE_NAME.match(PurePosixPath(path).name)
    if not name_match:
        errors.append(
            f"file name '{PurePosixPath(path).name}' does not match <JIRA-KEY>-<slug>.md,"
            " e.g. ACS-12345-short-description.md"
        )

    front_matter_errors, meta = _check_front_matter(text)
    errors += front_matter_errors
    issues = meta.get("issues")
    if name_match and isinstance(issues, list) and name_match["key"] not in issues:
        errors.append(f"issues must include {name_match['key']}, the key in the file name")
    return [Problem(error, path) for error in errors]


def check(changes: List[Change], read: Callable[[str], str], directory: str, require_fragment: bool) -> List[Problem]:
    """Every problem with the changed fragments; an empty list means the pull request passes."""
    problems = []
    added = 0
    for status, path in fragment_changes(changes, directory):
        if PurePosixPath(path).parent != PurePosixPath(directory):
            problems.append(Problem(f"fragments go directly in {directory}/, not in a subdirectory", path))
            continue
        added += status == "A"
        problems += _check_fragment(path, read(path))

    if require_fragment and not added:
        problems.append(
            Problem(f"no changelog fragment added: add {directory}/<JIRA-KEY>-<slug>.md (see {directory}/{README})")
        )
    return problems


def _escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def annotation(problem: Problem) -> str:
    """A GitHub workflow command that shows the problem on the file, or on the run when it has none."""
    location = f" file={_escape_property(problem.path)}" if problem.path else ""
    return f"::error{location}::{_escape_data(problem.message)}"


def _pull_request_labels(event_path: str) -> List[str]:
    try:
        with open(event_path, encoding="utf-8") as event_file:
            event = json.load(event_file)
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read the event payload '{event_path}': {e}") from e
    return [label["name"] for label in event.get("pull_request", {}).get("labels", [])]


def _settings(env: Mapping[str, str]) -> Tuple[str, str, bool]:
    """(merge commit, fragment directory, whether the pull request must add a fragment)."""
    if env.get("GITHUB_EVENT_NAME") != "pull_request":
        # On other events GITHUB_SHA is not a merge commit, so its first parent is not the pull request base.
        raise ConfigError("check-changelog-fragments runs only on pull_request events")
    directory = env.get("CHANGELOG_DIRECTORY", "changelog.d").strip().strip("/")
    if not directory:
        raise ConfigError("directory must name a directory in the repository")
    skip_label = env.get("SKIP_LABEL", DEFAULT_SKIP_LABEL).strip()
    skipped = bool(skip_label) and skip_label in _pull_request_labels(env.get("GITHUB_EVENT_PATH", ""))
    return env["GITHUB_SHA"], directory, not skipped


def run(env: Mapping[str, str]) -> int:
    try:
        sha, directory, require_fragment = _settings(env)
        ensure_parent(sha)
        changes = list_changes(sha, directory)
        problems = check(changes, read_at(sha), directory, require_fragment)
    except ConfigError as e:
        problems = [Problem(str(e))]
    except subprocess.CalledProcessError as e:
        problems = [Problem(f"git {e.cmd[1]} failed: {e.stderr.strip()}")]
    else:
        if not problems:
            print(f"{len(fragment_changes(changes, directory))} fragment(s) checked")
            return 0

    for problem in problems:
        print(annotation(problem))
    return 1


def main() -> None:
    sys.exit(run(os.environ))


if __name__ == "__main__":
    main()
