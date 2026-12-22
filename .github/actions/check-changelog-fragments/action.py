#!/usr/bin/env python3
"""Check the changelog fragments a pull request adds or changes.

Compares the pull request merge commit with its first parent, the base branch. Every added or
modified fragment must be named <JIRA-KEY>-<slug>.md, have valid front matter and a title on the
first line of its body, and the pull request must add at least one fragment unless it carries the
SKIP_LABEL label. Fragments are validated either way.
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import NamedTuple

import yaml

TYPES = ["added", "changed", "deprecated", "removed", "fixed", "security"]
AUDIENCES = ["public", "internal"]
REQUIRED_FIELDS = ["type", "audience"]
FIELDS = REQUIRED_FIELDS + ["related", "breaking"]
ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]+-[0-9]+")
FILE_NAME = re.compile(r"(?P<key>[A-Z][A-Z0-9]+-[0-9]+)-[a-z0-9]+(?:-[a-z0-9]+)*\.md")
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(?:(.*?)\n)?---[ \t]*(?:\n(.*))?\Z", re.DOTALL)
README = "README.md"
FORMAT_SPEC_URL = (
    "https://github.com/Alfresco/alfresco-build-tools/blob/master/.github/actions/check-changelog-fragments/README.md"
)
DEFAULT_SKIP_LABEL = "no-changelog"
ADDED = "A"
DELETED = "D"


class Change(NamedTuple):
    status: str
    path: str


@dataclass(frozen=True)
class Problem:
    message: str
    path: str | None = None


@dataclass(frozen=True)
class Settings:
    sha: str
    directory: str
    require_fragment: bool


class ConfigError(ValueError):
    """The action's inputs or event cannot be used; reported on the run rather than on a file."""


class FragmentError(ValueError):
    """The fragment cannot be parsed, so its fields cannot be checked."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """A SafeLoader that rejects duplicate keys, where PyYAML would silently keep the last one."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                continue
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate field '{key}'", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def ensure_parent(sha: str) -> None:
    """Fetch the base parent of the merge commit, which a depth 1 checkout does not have."""
    has_parent = subprocess.run(["git", "cat-file", "-e", f"{sha}^1"], capture_output=True).returncode == 0
    if not has_parent:
        _git("fetch", "--quiet", "--no-tags", "--depth=2", "origin", sha)


def list_changes(sha: str, directory: str) -> list[Change]:
    """Return each file under directory that the pull request changes; renames are a delete and an add."""
    output = _git("diff", "--name-status", "--no-renames", "-z", f"{sha}^1", sha, "--", directory)
    fields = output.decode("utf-8").split("\0")
    return [Change(status[0], path) for status, path in zip(fields[0::2], fields[1::2])]


def read_at(sha: str) -> Callable[[str], str]:
    """Return a reader for files at sha; it raises UnicodeDecodeError for a file that is not UTF-8."""

    def read(path: str) -> str:
        return _git("show", f"{sha}:{path}").decode("utf-8")

    return read


def fragment_changes(changes: list[Change], directory: str) -> list[Change]:
    """Return the added or modified files under directory, except its README."""
    root = PurePosixPath(directory)
    return [
        Change(status, path)
        for status, path in changes
        if status != DELETED and PurePosixPath(path).is_relative_to(root) and PurePosixPath(path) != root / README
    ]


def _parse(text: str) -> tuple[dict, str, str]:
    """Split a fragment into its front matter, title and description."""
    match = FRONT_MATTER.match(text.removeprefix("\ufeff").replace("\r\n", "\n"))
    if not match:
        raise FragmentError("no front matter between '---' lines")
    front_matter, body = match.group(1) or "", match.group(2) or ""
    try:
        meta = yaml.load(front_matter, Loader=_UniqueKeyLoader) or {}
    except yaml.YAMLError as exc:
        raise FragmentError(f"front matter is not valid YAML: {exc}") from exc
    if not isinstance(meta, dict):
        raise FragmentError("front matter must be a mapping")
    title, _, description = body.partition("\n")
    return meta, title.strip(), description.strip()


def _is_issue_key_list(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(key, str) and ISSUE_KEY.fullmatch(key) for key in value)
    )


def _check_fields(meta: dict) -> list[str]:
    fragment_type = meta.get("type")
    audience = meta.get("audience")
    errors = [f"missing {name}" for name in REQUIRED_FIELDS if not meta.get(name)]
    errors += [f"unknown field '{name}'; allowed fields are {', '.join(FIELDS)}" for name in meta if name not in FIELDS]
    if fragment_type and fragment_type not in TYPES:
        errors.append(f"type '{fragment_type}' is not one of {', '.join(TYPES)}")
    if audience and audience not in AUDIENCES:
        errors.append(f"audience '{audience}' is not one of {', '.join(AUDIENCES)}")
    if "related" in meta and not _is_issue_key_list(meta["related"]):
        errors.append("related must be a list of Jira keys, e.g. [ACS-12345]")
    return errors


def _check_breaking(meta: dict, description: str) -> list[str]:
    if "breaking" not in meta:
        if meta.get("type") == "removed":
            return ["a removed change must set breaking to true or false"]
        return []
    breaking = meta["breaking"]
    if not isinstance(breaking, bool):
        return ["breaking must be true or false"]
    if breaking and not description:
        return ["a breaking change needs a description after the title that explains the migration"]
    return []


def _check_content(text: str) -> list[str]:
    try:
        meta, title, description = _parse(text)
    except FragmentError as exc:
        return [str(exc)]
    errors = _check_fields(meta)
    if not title:
        errors.append("missing title: the first line of the body")
    errors += _check_breaking(meta, description)
    return errors


def _check_fragment(path: str, text: str) -> list[Problem]:
    errors = []
    name = PurePosixPath(path).name
    if not FILE_NAME.fullmatch(name):
        errors.append(f"file name '{name}' does not match <JIRA-KEY>-<slug>.md, e.g. ACS-12345-short-description.md")
    errors += _check_content(text)
    return [Problem(error, path) for error in errors]


def _check_fragments(
    fragments: list[Change], read: Callable[[str], str], directory: str, require_fragment: bool
) -> list[Problem]:
    problems = []
    added_any = False
    for status, path in fragments:
        if PurePosixPath(path).parent != PurePosixPath(directory):
            problems.append(Problem(f"fragments go directly in {directory}/, not in a subdirectory", path))
            continue
        added_any = added_any or status == ADDED
        try:
            text = read(path)
        except UnicodeDecodeError:
            problems.append(Problem("fragment is not UTF-8 encoded; save it as UTF-8", path))
            continue
        problems += _check_fragment(path, text)

    if require_fragment and not added_any:
        problems.append(
            Problem(f"no changelog fragment added: add {directory}/<JIRA-KEY>-<slug>.md (see {FORMAT_SPEC_URL})")
        )
    return problems


def check(changes: list[Change], read: Callable[[str], str], directory: str, require_fragment: bool) -> list[Problem]:
    """Return every problem with the changed fragments; an empty list means the pull request passes."""
    return _check_fragments(fragment_changes(changes, directory), read, directory, require_fragment)


def _escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def annotation(problem: Problem) -> str:
    """Return a GitHub workflow command that shows the problem on the file, or on the run when it has none."""
    location = f" file={_escape_property(problem.path)}" if problem.path else ""
    return f"::error{location}::{_escape_data(problem.message)}"


def _pull_request_labels(event_path: str) -> list[str]:
    try:
        with open(event_path, encoding="utf-8") as event_file:
            event = json.load(event_file)
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read the event payload '{event_path}': {exc}") from exc
    return [label["name"] for label in event.get("pull_request", {}).get("labels", [])]


def _settings(env: Mapping[str, str]) -> Settings:
    if env.get("GITHUB_EVENT_NAME") != "pull_request":
        # On other events GITHUB_SHA is not a merge commit, so its first parent is not the pull request base.
        raise ConfigError("check-changelog-fragments runs only on pull_request events")
    directory = env.get("CHANGELOG_DIRECTORY", "changelog.d").strip().strip("/")
    if not directory:
        raise ConfigError("directory must name a directory in the repository")
    skip_label = env.get("SKIP_LABEL", DEFAULT_SKIP_LABEL).strip()
    skipped = bool(skip_label) and skip_label in _pull_request_labels(env.get("GITHUB_EVENT_PATH", ""))
    return Settings(sha=env["GITHUB_SHA"], directory=directory, require_fragment=not skipped)


def _check_pull_request(env: Mapping[str, str]) -> tuple[list[Problem], int]:
    """Return the problems with the pull request's fragments and how many fragments were checked."""
    settings = _settings(env)
    ensure_parent(settings.sha)
    fragments = fragment_changes(list_changes(settings.sha, settings.directory), settings.directory)
    problems = _check_fragments(fragments, read_at(settings.sha), settings.directory, settings.require_fragment)
    return problems, len(fragments)


def run(env: Mapping[str, str]) -> int:
    """Check the pull request, print the problems as annotations, and return the exit code."""
    try:
        problems, checked = _check_pull_request(env)
    except ConfigError as exc:
        problems, checked = [Problem(str(exc))], 0
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", "replace").strip()
        problems, checked = [Problem(f"git {exc.cmd[1]} failed: {stderr}")], 0

    for problem in problems:
        print(annotation(problem))
    if problems:
        return 1
    print(f"{checked} fragment(s) checked")
    return 0


def main() -> None:
    sys.exit(run(os.environ))


if __name__ == "__main__":
    main()
