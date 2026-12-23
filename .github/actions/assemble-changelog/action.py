"""Assemble changelog fragments into CHANGELOG.md and per-version release notes.

A fragment is a Markdown file named <JIRA-KEY>-<slug>.md in a changelog.d directory: YAML front
matter, a title on the first line after it and an optional description below the title. The
format is specified in ../check-changelog-fragments/README.md. Fragments can come from several
directories (sources), e.g. one per repository checked out next to each other.

An alpha such as 27.1.0-A.4 replaces the one preview section. A GA such as 27.1.0 replaces it with
the final section and records the fragments it used in released.yml, so later releases skip them
even before they are deleted.
"""

import os
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import chain, count
from pathlib import Path, PurePosixPath
from typing import NamedTuple, TypeAlias

import yaml

# Fragment format
TYPES = ("added", "changed", "deprecated", "removed", "fixed", "security")
AUDIENCES = ("public", "internal")
REQUIRED_FIELDS = ("type", "audience")
FIELDS = (*REQUIRED_FIELDS, "related", "breaking")
ISSUE_KEY = re.compile(r"([A-Z][A-Z0-9]+)-([0-9]+)")
FILE_NAME = re.compile(rf"({ISSUE_KEY.pattern})-[a-z0-9]+(?:-[a-z0-9]+)*\.md")
FRONT_MATTER = re.compile(r"---[ \t]*\n(?:(.*?)\n)?---[ \t]*(?:\n(.*))?", re.DOTALL)

# Versions: a GA is X.Y.Z or X.Y.Z.N; anything with a suffix, such as 27.1.0-A.4, is a preview.
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2,3}(?:-[0-9A-Za-z][0-9A-Za-z.]*)?")
GA_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2,3}")
# "## 1.0.0 - 2026-12-13", "## [1.0.0] - 2026-12-13" or "## [1.0.0](release-notes/1.0.0.md) - 2026-12-13"
SECTION_HEADING = re.compile(
    rf"^## (?:({VERSION.pattern})|\[({VERSION.pattern})\](?:\([^)\n]*\))?) - [0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}[ \t]*$",
    re.MULTILINE,
)

# Files in the changelog directory
CHANGELOG_FILE = "CHANGELOG.md"
RELEASED_FILE = "released.yml"
RELEASE_NOTES_DIR = "release-notes"
# Markdown files in a fragment directory that are not fragments; the changelog may live there too.
NON_FRAGMENT_FILES = ("README.md", CHANGELOG_FILE)
RELEASED_HEADER = (
    "# Fragments published by each GA release. Later releases skip them,"
    " even before they are removed from the directories that hold them.\n"
)

LOCAL_SOURCE = "local"
DEFAULT_SOURCES = "changelog.d"
DEFAULT_PROJECT_NAME = "this project"

# {GA version: {source name: [fragment paths]}}
Released: TypeAlias = dict[str, dict[str, list[str]]]


class ChangelogError(Exception):
    """An input, a fragment or a file the action cannot use."""


@dataclass(frozen=True, slots=True)
class Source:
    """A fragment directory, and the name released.yml records its fragments under."""

    name: str
    directory: Path


@dataclass(frozen=True, slots=True)
class Fragment:
    source: str
    path: str
    type: str
    title: str
    issues: tuple[str, ...]
    audience: str
    breaking: bool = False
    description: str = ""


@dataclass(frozen=True, slots=True)
class Release:
    version: str
    date: str

    @property
    def is_ga(self) -> bool:
        return GA_VERSION.fullmatch(self.version) is not None

    @property
    def final_version(self) -> str:
        """The GA this release previews: 27.1.0 for 27.1.0-A.4."""
        return self.version.partition("-")[0]

    @property
    def heading(self) -> str:
        """The section heading text, without links, which GitHub derives the section anchor from."""
        return f"{self.version} - {self.date}"

    @property
    def notes_link(self) -> str:
        return f"{RELEASE_NOTES_DIR}/{self.version}.md"


@dataclass(frozen=True, slots=True)
class Assembled:
    changelog: str
    release_notes: str | None
    released: Released


@dataclass(frozen=True, slots=True)
class Settings:
    release: Release
    changelog_directory: Path
    sources: tuple[Source, ...]
    project_name: str = DEFAULT_PROJECT_NAME


class Written(NamedTuple):
    changelog_file: Path
    release_notes_file: Path | None
    fragment_count: int


# --- Reading fragments ---


class _InvalidFragment(ValueError):
    """A problem with one fragment; parse_fragment adds the file it is in."""


def _check_front_matter(meta: dict) -> None:
    if unknown := [field for field in meta if field not in FIELDS]:
        raise _InvalidFragment(f"unknown field '{unknown[0]}'; allowed fields are {', '.join(FIELDS)}")
    if missing := [field for field in REQUIRED_FIELDS if not meta.get(field)]:
        raise _InvalidFragment(f"missing {', '.join(missing)}")
    if meta["type"] not in TYPES:
        raise _InvalidFragment(f"type '{meta['type']}' is not one of {', '.join(TYPES)}")
    if meta["audience"] not in AUDIENCES:
        raise _InvalidFragment(f"audience '{meta['audience']}' is not one of {', '.join(AUDIENCES)}")
    related = meta.get("related")
    if "related" in meta and not (
        isinstance(related, list)
        and related
        and all(isinstance(key, str) and ISSUE_KEY.fullmatch(key) for key in related)
    ):
        raise _InvalidFragment("related must be a list of Jira keys, e.g. [ACS-12345]")
    if "breaking" not in meta and meta["type"] == "removed":
        raise _InvalidFragment("a removed change must set breaking to true or false")
    if not isinstance(meta.get("breaking", False), bool):
        raise _InvalidFragment("breaking must be true or false")


def _parse(source: str, path: str, text: str) -> Fragment:
    name = PurePosixPath(path).name
    if not (name_match := FILE_NAME.fullmatch(name)):
        raise _InvalidFragment(
            f"file name '{name}' does not match <JIRA-KEY>-<slug>.md, e.g. ACS-12345-short-description.md"
        )
    if not (match := FRONT_MATTER.fullmatch(text.removeprefix("\ufeff").replace("\r\n", "\n"))):
        raise _InvalidFragment("no front matter between '---' lines")
    try:
        meta = yaml.safe_load(match.group(1) or "") or {}
    except yaml.YAMLError as e:
        raise _InvalidFragment(f"front matter is not valid YAML: {e}") from e
    if not isinstance(meta, dict):
        raise _InvalidFragment("front matter must be a mapping")
    _check_front_matter(meta)

    title, _, description = (match.group(2) or "").partition("\n")
    title, description = title.strip(), description.strip()
    if not title:
        raise _InvalidFragment("missing title: the first line after the front matter")
    breaking = meta.get("breaking", False)
    if breaking and not description:
        raise _InvalidFragment("a breaking change needs a description after the title that explains the migration")

    return Fragment(
        source=source,
        path=path,
        type=meta["type"],
        title=title,
        issues=tuple(dict.fromkeys([name_match.group(1), *meta.get("related", [])])),
        audience=meta["audience"],
        breaking=breaking,
        description=description,
    )


def parse_fragment(source: str, path: str, text: str) -> Fragment:
    """Parse and validate one fragment; ChangelogError names the file and the first problem.

    The issues are the Jira key from the file name, then the related keys.
    """
    try:
        return _parse(source, path, text)
    except _InvalidFragment as e:
        raise ChangelogError(f"{source}/{path}: {e}") from e


def read_fragments(source: Source) -> list[Fragment]:
    """Every fragment in the source directory, in file name order."""
    if not source.directory.is_dir():
        raise ChangelogError(f"{source.name}: fragment directory {source.directory} does not exist")
    fragments = []
    for file in sorted(source.directory.glob("*.md")):
        if file.name in NON_FRAGMENT_FILES:
            continue
        path = f"{source.directory.name}/{file.name}"
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError as e:
            raise ChangelogError(f"{source.name}/{path}: fragment is not UTF-8 encoded; save it as UTF-8") from e
        fragments.append(parse_fragment(source.name, path, text))
    return fragments


# --- Rendering ---


def github_anchor(heading: str) -> str:
    """The id GitHub gives the first heading with this text; only for text without Markdown."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def _details_heading(fragment: Fragment) -> str:
    return f"{', '.join(fragment.issues)}: {fragment.title}"


def _sort_key(fragment: Fragment) -> tuple[bool, str, int, str]:
    """Breaking changes first, then by the first issue key compared numerically, then by title."""
    project, number = ISSUE_KEY.fullmatch(fragment.issues[0]).groups()
    return not fragment.breaking, project, int(number), fragment.title


def _by_type(fragments: Iterable[Fragment]) -> list[tuple[str, list[Fragment]]]:
    """(type, sorted fragments) for each type that has fragments, in the order of TYPES."""
    fragments = list(fragments)
    groups = [(kind, sorted((f for f in fragments if f.type == kind), key=_sort_key)) for kind in TYPES]
    return [(kind, entries) for kind, entries in groups if entries]


def _note_anchors(fragments: Sequence[Fragment]) -> dict[Fragment, str]:
    """A unique id for the release-notes entry of each fragment that has a description.

    Explicit ids, because GitHub derives heading ids from rendered text, which Markdown in a title
    changes. The "change-" prefix keeps them apart from the ids GitHub gives the headings.
    """
    anchors: dict[Fragment, str] = {}
    used: set[str] = set()
    for _, entries in _by_type(f for f in fragments if f.description):
        for fragment in entries:
            base = "change-" + "-".join(fragment.issues).lower()
            anchor = next(a for a in chain([base], (f"{base}-{n}" for n in count(1))) if a not in used)
            used.add(anchor)
            anchors[fragment] = anchor
    return anchors


def _render_entry(release: Release, fragment: Fragment, anchors: Mapping[Fragment, str]) -> str:
    prefix = "**BREAKING:** " if fragment.breaking else ""
    if fragment in anchors:
        keys = ", ".join(f"[{key}]({release.notes_link}#{anchors[fragment]})" for key in fragment.issues)
    else:
        keys = ", ".join(fragment.issues)
    return f"- {prefix}{fragment.title} ({keys})"


def _render_section(release: Release, fragments: Sequence[Fragment], anchors: Mapping[Fragment, str]) -> str:
    # The version links to the release notes only when they are written, so the link is never dead.
    version = f"[{release.version}]({release.notes_link})" if anchors else release.version
    blocks = [f"## {version} - {release.date}"]
    if not release.is_ga:
        final = release.final_version
        blocks.append(f"_Preview of {final}. Replaced by the final section when {final} is released._")

    groups = _by_type(fragments)
    if not groups:
        blocks.append("_No notable changes._")
    for kind, entries in groups:
        blocks.append(f"### {kind.capitalize()}")
        blocks.append("\n".join(_render_entry(release, f, anchors) for f in entries))
    return "\n\n".join(blocks) + "\n"


def _render_release_notes(release: Release, anchors: Mapping[Fragment, str]) -> str | None:
    """The descriptions of the fragments that have one; None when there are none."""
    groups = _by_type(anchors)
    if not groups:
        return None
    blocks = [
        f"# {release.version} release notes",
        f"Released {release.date}. Summary: [CHANGELOG](../{CHANGELOG_FILE}#{github_anchor(release.heading)})",
    ]
    for kind, entries in groups:
        blocks.append(f"## {kind.capitalize()}")
        for fragment in entries:
            blocks += [f'### <a id="{anchors[fragment]}"></a>{_details_heading(fragment)}', fragment.description]
    return "\n\n".join(blocks) + "\n"


# --- Assembling ---


def _split_changelog(changelog: str) -> tuple[str, list[tuple[str, str]]]:
    """The text before the first release section, and (version, text) for each release section."""
    matches = list(SECTION_HEADING.finditer(changelog))
    if not matches:
        return changelog, []
    ends = [m.start() for m in matches[1:]] + [len(changelog)]
    sections = [(m.group(1) or m.group(2), changelog[m.start() : end]) for m, end in zip(matches, ends, strict=True)]
    return changelog[: matches[0].start()], sections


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
    # The release's own record is left out so that running a GA again rebuilds the same section.
    already_released = {
        (source, path)
        for version, by_source in released.items()
        if version != release.version
        for source, paths in by_source.items()
        for path in paths
    }
    unreleased = [f for f in fragments if (f.source, f.path) not in already_released]
    public = [f for f in unreleased if f.audience == "public"]
    anchors = _note_anchors(public)

    header, sections = _split_changelog(changelog)
    if not header.strip():
        header = f"# Changelog\n\nAll notable changes to {project_name} are documented in this file.\n"
    # Every preview section goes, and so does an earlier run of this version.
    kept = [text for version, text in sections if GA_VERSION.fullmatch(version) and version != release.version]
    parts = [header, _render_section(release, public, anchors), *kept]

    new_released = {
        version: {s: list(paths) for s, paths in by_source.items()} for version, by_source in released.items()
    }
    if release.is_ga:
        # Starts from the earlier record: fragments deleted since the first run must stay recorded.
        used = {source: set(paths) for source, paths in released.get(release.version, {}).items()}
        for fragment in unreleased:
            used.setdefault(fragment.source, set()).add(fragment.path)
        new_released[release.version] = {source: sorted(paths) for source, paths in sorted(used.items())}

    return Assembled(
        changelog="\n".join(part.strip("\n") + "\n" for part in parts),
        release_notes=_render_release_notes(release, anchors),
        released=new_released,
    )


# --- Files ---


def _load_released(path: Path) -> Released:
    if not path.exists():
        return {}
    try:
        released = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ChangelogError(f"{path}: not valid YAML: {e}") from e
    if not isinstance(released, dict) or not all(
        isinstance(by_source, dict) and all(isinstance(paths, list) for paths in by_source.values())
        for by_source in released.values()
    ):
        raise ChangelogError(f"{path}: expected {{GA version: {{source name: [fragment paths]}}}}")
    return {str(version): by_source for version, by_source in released.items()}


def _check_unique_names(sources: Iterable[Source]) -> None:
    counts = Counter(source.name for source in sources)
    if duplicates := sorted(name for name, count in counts.items() if count > 1):
        raise ChangelogError(f"source names must be unique: {', '.join(duplicates)}")


def _is_stale_notes(file: Path, release: Release) -> bool:
    """Release notes of a preview, or of this release from an earlier run; other files are left alone."""
    version = file.stem
    return VERSION.fullmatch(version) is not None and (not GA_VERSION.fullmatch(version) or version == release.version)


def update_files(settings: Settings) -> Written:
    """Rewrite the changelog directory."""
    _check_unique_names(settings.sources)
    release = settings.release
    directory = settings.changelog_directory
    changelog_file = directory / CHANGELOG_FILE
    released_file = directory / RELEASED_FILE
    notes_dir = directory / RELEASE_NOTES_DIR

    # Read everything before writing anything, so an invalid input leaves the files untouched.
    fragments = [fragment for source in settings.sources for fragment in read_fragments(source)]
    changelog = changelog_file.read_text(encoding="utf-8") if changelog_file.exists() else ""
    released = _load_released(released_file)

    result = assemble(release, fragments, changelog, released, settings.project_name)

    directory.mkdir(parents=True, exist_ok=True)
    changelog_file.write_text(result.changelog, encoding="utf-8")

    for old_notes in notes_dir.glob("*.md"):
        if _is_stale_notes(old_notes, release):
            old_notes.unlink()
    notes_file = None
    if result.release_notes:
        notes_file = notes_dir / f"{release.version}.md"
        notes_dir.mkdir(exist_ok=True)
        notes_file.write_text(result.release_notes, encoding="utf-8")

    if result.released != released:
        released_file.write_text(RELEASED_HEADER + yaml.safe_dump(result.released, sort_keys=False), encoding="utf-8")

    return Written(changelog_file, notes_file, len(fragments))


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


def parse_version(value: str) -> str:
    value = value.strip()
    if not value:
        raise ChangelogError("version is required")
    if not VERSION.fullmatch(value):
        raise ChangelogError(f"version: expected X.Y.Z, X.Y.Z.N or a preview such as X.Y.Z-A.4, got '{value}'")
    return value


def parse_date(value: str, today: date) -> str:
    value = value.strip()
    if not value:
        return today.isoformat()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as e:
        raise ChangelogError(f"release-date: expected YYYY-MM-DD, got '{value}'") from e


def read_settings(env: Mapping[str, str], today: date) -> Settings:
    return Settings(
        release=Release(parse_version(env.get("VERSION", "")), parse_date(env.get("RELEASE_DATE", ""), today)),
        changelog_directory=Path(env.get("CHANGELOG_DIRECTORY", "").strip() or "."),
        sources=parse_sources(env.get("SOURCES", "").strip() or DEFAULT_SOURCES),
        project_name=env.get("PROJECT_NAME", "").strip() or DEFAULT_PROJECT_NAME,
    )


def _error_annotation(message: str) -> str:
    escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::error::{escaped}"


def run(env: Mapping[str, str]) -> int:
    try:
        settings = read_settings(env, datetime.now(UTC).date())
        written = update_files(settings)
    except ChangelogError as e:
        print(_error_annotation(str(e)))
        return 1

    names = ", ".join(source.name for source in settings.sources)
    print(
        f"{settings.release.version}: {written.fragment_count} fragment(s) read from {names};"
        f" changelog written to {written.changelog_file}"
    )
    if output := env.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as file:
            file.write(f"changelog-file={written.changelog_file}\n")
            file.write(f"release-notes-file={written.release_notes_file or ''}\n")
    return 0


def main() -> None:
    sys.exit(run(os.environ))


if __name__ == "__main__":
    main()
