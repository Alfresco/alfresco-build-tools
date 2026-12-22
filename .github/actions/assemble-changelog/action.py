"""Assemble changelog fragments into CHANGELOG.md and per-version release notes.

A fragment is a Markdown file with YAML front matter in a changelog.d directory.
The fragments can come from several directories (sources), e.g. one per
repository checked out next to each other.

An alpha such as 27.1.0-A.4 replaces the one preview section. A GA such as
27.1.0 replaces it with the final section and records the fragments it used in
released.yml, so later releases skip them even before they are deleted.
"""

import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import NamedTuple

import yaml

# Fragment format
TYPES = ("added", "changed", "deprecated", "removed", "fixed", "security")
AUDIENCES = ("public", "internal")
REQUIRED_FIELDS = ("type", "title", "issues", "audience")
ISSUE_KEY = re.compile(r"^([A-Z][A-Z0-9]+)-([0-9]+)$")
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n?---[ \t]*(?:\n(.*))?\Z", re.DOTALL)

# Files written to the changelog directory
CHANGELOG_FILE = "CHANGELOG.md"
RELEASED_FILE = "released.yml"
RELEASE_NOTES_DIR = "release-notes"
# Markdown files in a fragment directory that are not fragments; the changelog may live there too.
NON_FRAGMENT_FILES = ("README.md", CHANGELOG_FILE)
RELEASED_HEADER = (
    "# Fragments published by each GA release. Later releases skip them,"
    " even before they are removed from the directories that hold them.\n"
)

GA_VERSION = re.compile(r"^[0-9]+(\.[0-9]+){2,3}$")
# A release section starts with "## [1.0.0] - date", "## [1.0.0](release-notes/1.0.0.md) - date" or "## 1.0.0 - date".
SECTION_HEADING = re.compile(r"^## \[?([0-9][^\]\s(]*)", re.MULTILINE)

LOCAL_SOURCE = "local"
DEFAULT_SOURCES = "changelog.d"
DEFAULT_PROJECT_NAME = "this project"

# {GA version: {source name: [fragment paths]}}
Released = dict[str, dict[str, list[str]]]


class ChangelogError(Exception):
    """An input, a fragment or a source the action cannot use."""


class Source(NamedTuple):
    """A fragment directory, and the name released.yml records its fragments under."""

    name: str
    directory: Path


@dataclass(frozen=True)
class Fragment:
    source: str
    path: str
    type: str
    title: str
    issues: tuple[str, ...]
    audience: str
    breaking: bool = False
    body: str = ""


@dataclass(frozen=True)
class Release:
    version: str
    date: str

    @property
    def is_ga(self) -> bool:
        return bool(GA_VERSION.match(self.version))

    @property
    def final_version(self) -> str:
        """The GA this release previews: 27.1.0 for 27.1.0-A.4."""
        return self.version.split("-")[0]

    @property
    def title(self) -> str:
        """The section heading as GitHub shows it, which is what links to the section point at."""
        return f"{self.version} - {self.date}"


@dataclass(frozen=True)
class Assembled:
    changelog: str
    release_notes: str | None
    released: Released


@dataclass(frozen=True)
class Settings:
    release: Release
    changelog_directory: Path
    sources: tuple[Source, ...]
    project_name: str = DEFAULT_PROJECT_NAME


# --- Reading fragments ---


def parse_fragment(source: str, path: str, text: str) -> Fragment:
    """Parse and validate one fragment; ChangelogError names the file and the first problem."""

    def fail(problem: str) -> ChangelogError:
        return ChangelogError(f"{source}/{path}: {problem}")

    match = FRONT_MATTER.match(text)
    if not match:
        raise fail("no front matter between '---' lines")
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as e:
        raise fail(f"front matter is not valid YAML: {e}") from e
    if not isinstance(meta, dict):
        raise fail("front matter must be a mapping")

    missing = [name for name in REQUIRED_FIELDS if not meta.get(name)]
    if missing:
        raise fail(f"missing {', '.join(missing)}")
    if meta["type"] not in TYPES:
        raise fail(f"type '{meta['type']}' is not one of {', '.join(TYPES)}")
    if meta["audience"] not in AUDIENCES:
        raise fail(f"audience '{meta['audience']}' is not one of {', '.join(AUDIENCES)}")
    issues = meta["issues"]
    if not isinstance(issues, list) or not all(isinstance(i, str) and ISSUE_KEY.match(i) for i in issues):
        raise fail("issues must be a list of Jira keys, e.g. [ACS-12345]")
    breaking = meta.get("breaking", False)
    if not isinstance(breaking, bool):
        raise fail("breaking must be true or false")
    body = (match.group(2) or "").strip()
    if breaking and not body:
        raise fail("a breaking change needs a body that explains the migration")

    return Fragment(
        source=source,
        path=path,
        type=meta["type"],
        title=str(meta["title"]).strip(),
        issues=tuple(issues),
        audience=meta["audience"],
        breaking=breaking,
        body=body,
    )


def read_fragments(source: Source) -> list[Fragment]:
    """Every fragment in the source directory, in file name order."""
    if not source.directory.is_dir():
        raise ChangelogError(f"{source.name}: fragment directory {source.directory} does not exist")
    return [
        parse_fragment(source.name, f"{source.directory.name}/{file.name}", file.read_text(encoding="utf-8"))
        for file in sorted(source.directory.glob("*.md"))
        if file.name not in NON_FRAGMENT_FILES
    ]


# --- Rendering ---


def github_anchor(heading: str) -> str:
    """The id GitHub gives a Markdown heading."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def _details_heading(fragment: Fragment) -> str:
    return f"{', '.join(fragment.issues)}: {fragment.title}"


def _sort_key(fragment: Fragment) -> tuple:
    """Breaking changes first, then by the first issue key compared numerically, then by title."""
    project, number = ISSUE_KEY.match(fragment.issues[0]).groups()
    return (not fragment.breaking, project, int(number), fragment.title)


def _by_type(fragments: Sequence[Fragment]) -> list[tuple[str, list[Fragment]]]:
    """(type, sorted fragments) for each type that has fragments, in the order of TYPES."""
    groups = [(type_name, sorted((f for f in fragments if f.type == type_name), key=_sort_key)) for type_name in TYPES]
    return [(type_name, entries) for type_name, entries in groups if entries]


def _release_notes_link(release: Release) -> str:
    return f"{RELEASE_NOTES_DIR}/{release.version}.md"


def _render_entry(release: Release, fragment: Fragment) -> str:
    prefix = "**BREAKING:** " if fragment.breaking else ""
    if fragment.body:
        target = f"{_release_notes_link(release)}#{github_anchor(_details_heading(fragment))}"
        keys = ", ".join(f"[{key}]({target})" for key in fragment.issues)
    else:
        keys = ", ".join(fragment.issues)
    return f"- {prefix}{fragment.title} ({keys})"


def render_section(release: Release, fragments: Sequence[Fragment]) -> str:
    # The version links to the release notes only when they are written, so the link is never dead.
    has_release_notes = any(f.body for f in fragments)
    version = f"[{release.version}]({_release_notes_link(release)})" if has_release_notes else release.version
    blocks = [f"## {version} - {release.date}"]
    if not release.is_ga:
        final = release.final_version
        blocks.append(f"_Preview of {final}. Replaced by the final section when {final} is released._")

    groups = _by_type(fragments)
    if not groups:
        blocks.append("_No notable changes._")
    for type_name, entries in groups:
        blocks.append(f"### {type_name.capitalize()}")
        blocks.append("\n".join(_render_entry(release, f) for f in entries))
    return "\n\n".join(blocks) + "\n"


def render_release_notes(release: Release, fragments: Sequence[Fragment]) -> str | None:
    """The long descriptions of the fragments that have a body; None when there are none."""
    detailed = [f for f in fragments if f.body]
    if not detailed:
        return None
    blocks = [
        f"# {release.version} release notes",
        f"Released {release.date}. Summary: [CHANGELOG](../{CHANGELOG_FILE}#{github_anchor(release.title)})",
    ]
    for type_name, entries in _by_type(detailed):
        blocks.append(f"## {type_name.capitalize()}")
        for fragment in entries:
            blocks += [f"### {_details_heading(fragment)}", fragment.body]
    return "\n\n".join(blocks) + "\n"


# --- Assembling ---


def _split_changelog(changelog: str) -> tuple[str, list[tuple[str, str]]]:
    """The text before the first release section, and (version, text) for each release section."""
    starts = [match.start() for match in SECTION_HEADING.finditer(changelog)]
    ends = starts[1:] + [len(changelog)]
    sections = [
        (SECTION_HEADING.match(changelog, start).group(1), changelog[start:end]) for start, end in zip(starts, ends)
    ]
    header = changelog[: starts[0]] if starts else changelog
    return header, sections


def _new_header(project_name: str) -> str:
    return f"# Changelog\n\nAll notable changes to {project_name} are documented in this file.\n"


def assemble(
    release: Release,
    fragments: Iterable[Fragment],
    changelog: str,
    released: Released,
    project_name: str = DEFAULT_PROJECT_NAME,
) -> Assembled:
    """Build the new file contents from the old ones without touching the disk.

    project_name only goes into the header of a new changelog; an existing header is kept.
    """
    already_released = {
        (source, path) for by_source in released.values() for source, paths in by_source.items() for path in paths
    }
    unreleased = [f for f in fragments if (f.source, f.path) not in already_released]
    public = [f for f in unreleased if f.audience == "public"]

    header, sections = _split_changelog(changelog)
    if not header.strip():
        header = _new_header(project_name)
    # Every preview section goes, and so does an earlier run of this version, so reruns are safe.
    kept = [text for version, text in sections if GA_VERSION.match(version) and version != release.version]
    parts = [header, render_section(release, public), *kept]

    new_released = {
        version: {source: list(paths) for source, paths in by_source.items()} for version, by_source in released.items()
    }
    if release.is_ga:
        used: dict[str, list[str]] = {}
        for fragment in unreleased:
            used.setdefault(fragment.source, []).append(fragment.path)
        new_released[release.version] = {source: sorted(paths) for source, paths in sorted(used.items())}

    return Assembled(
        changelog="\n".join(part.strip("\n") + "\n" for part in parts),
        release_notes=render_release_notes(release, public),
        released=new_released,
    )


# --- Files ---


def _load_released(path: Path) -> Released:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _check_unique_names(sources: Sequence[Source]) -> None:
    names = [source.name for source in sources]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ChangelogError(f"source names must be unique: {', '.join(duplicates)}")


def update_files(settings: Settings) -> tuple[Path, Path | None, int]:
    """Rewrite the changelog directory; return the changelog, the release notes (or None) and the fragment count."""
    _check_unique_names(settings.sources)
    directory = settings.changelog_directory
    changelog_file = directory / CHANGELOG_FILE
    released_file = directory / RELEASED_FILE
    notes_dir = directory / RELEASE_NOTES_DIR

    # Read everything before writing anything, so an invalid fragment leaves the files untouched.
    fragments = [fragment for source in settings.sources for fragment in read_fragments(source)]
    changelog = changelog_file.read_text(encoding="utf-8") if changelog_file.exists() else ""
    released = _load_released(released_file)

    result = assemble(settings.release, fragments, changelog, released, settings.project_name)

    directory.mkdir(parents=True, exist_ok=True)
    changelog_file.write_text(result.changelog, encoding="utf-8")

    for old_notes in notes_dir.glob("*.md"):
        if not GA_VERSION.match(old_notes.stem) or old_notes.stem == settings.release.version:
            old_notes.unlink()
    notes_file = None
    if result.release_notes:
        notes_file = notes_dir / f"{settings.release.version}.md"
        notes_dir.mkdir(exist_ok=True)
        notes_file.write_text(result.release_notes, encoding="utf-8")

    if result.released != released:
        released_file.write_text(RELEASED_HEADER + yaml.safe_dump(result.released, sort_keys=False), encoding="utf-8")

    return changelog_file, notes_file, len(fragments)


# --- Action inputs and outputs ---


def parse_sources(text: str) -> tuple[Source, ...]:
    """One [NAME=]DIRECTORY per line; a source without a name is recorded as 'local'."""
    sources = []
    for line in filter(None, (line.strip() for line in text.splitlines())):
        name, separator, directory = line.rpartition("=")
        if (separator and not name) or not directory:
            raise ChangelogError(f"sources: expected [NAME=]DIRECTORY, got '{line}'")
        sources.append(Source(name or LOCAL_SOURCE, Path(directory)))
    if not sources:
        raise ChangelogError("sources: list at least one fragment directory")
    return tuple(sources)


def parse_date(value: str, today: date) -> str:
    value = value.strip()
    if not value:
        return today.isoformat()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as e:
        raise ChangelogError(f"release-date: expected YYYY-MM-DD, got '{value}'") from e


def read_settings(env: Mapping[str, str], today: date) -> Settings:
    version = env.get("VERSION", "").strip()
    if not version:
        raise ChangelogError("version is required")
    return Settings(
        release=Release(version, parse_date(env.get("RELEASE_DATE", ""), today)),
        changelog_directory=Path(env.get("CHANGELOG_DIRECTORY", "").strip() or "."),
        sources=parse_sources(env.get("SOURCES", "").strip() or DEFAULT_SOURCES),
        project_name=env.get("PROJECT_NAME", "").strip() or DEFAULT_PROJECT_NAME,
    )


def _annotation(message: str) -> str:
    escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::error::{escaped}"


def run(env: Mapping[str, str]) -> int:
    try:
        settings = read_settings(env, datetime.now(timezone.utc).date())
        changelog_file, notes_file, count = update_files(settings)
    except ChangelogError as e:
        print(_annotation(str(e)))
        return 1

    names = ", ".join(source.name for source in settings.sources)
    print(f"{settings.release.version}: {count} fragment(s) read from {names}; changelog written to {changelog_file}")
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"changelog-file={changelog_file}\n")
            output.write(f"release-notes-file={notes_file or ''}\n")
    return 0


def main() -> None:
    sys.exit(run(os.environ))


if __name__ == "__main__":
    main()
