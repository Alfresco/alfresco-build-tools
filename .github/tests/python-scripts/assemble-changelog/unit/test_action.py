import re
import textwrap
from datetime import date
from pathlib import Path

import pytest
import yaml

COMMUNITY = "alfresco-community-repo"
ENTERPRISE = "alfresco-enterprise-repo"
TODAY = date(2026, 12, 22)

EXISTING = textwrap.dedent("""\
    # Changelog

    Intro text.

    ## [27.1.0-A.3] - 2026-12-09

    _Preview of 27.1.0. Replaced by the final section when 27.1.0 is released._

    ### Fixed

    - Old alpha entry (ACS-1)

    ## [26.3.0] - 2026-11-27

    ### Added

    - Shipped in 26.3.0 (ACS-2)
    """)


def release_headings(changelog: str) -> list:
    return [line for line in changelog.splitlines() if line.startswith("## ")]


PREVIEW_27_1 = "_Preview of 27.1.0. Replaced by the final section when 27.1.0 is released._"


def fragment_text(type="fixed", title="A fix", audience="public", description="", extra=""):
    below_title = f"\n{description}" if description else ""
    return f"---\ntype: {type}\naudience: {audience}\n{extra}---\n{title}\n{below_title}"


def write_fragments(directory: Path, files: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "README.md").write_text("# How to write a fragment\n")
    for name, text in files.items():
        (directory / name).write_text(text)
    return directory


@pytest.fixture
def release(action_module):
    return action_module.Release


@pytest.fixture
def fragment(action_module):
    def make(
        path="changelog.d/ACS-10-x.md",
        type="fixed",
        title="A fix",
        issues=("ACS-10",),
        audience="public",
        breaking=False,
        description="",
        source=COMMUNITY,
    ):
        return action_module.Fragment(
            source=source,
            path=path,
            type=type,
            title=title,
            issues=tuple(issues),
            audience=audience,
            breaking=breaking,
            description=description,
        )

    return make


@pytest.fixture
def assemble(action_module, release):
    """assemble(version, date, fragments, changelog="", released=None, **kwargs) with plain values."""

    def call(version, release_date, fragments, changelog="", released=None, **kwargs):
        return action_module.assemble(release(version, release_date), fragments, changelog, released or {}, **kwargs)

    return call


# --- Release ---


@pytest.mark.parametrize("version", ["26.3.0", "26.2.6", "23.1.0.1"])
def test_ga_versions(release, version):
    assert release(version, "2026-12-13").is_ga


@pytest.mark.parametrize("version", ["27.1.0-A.4", "23.8.0-A7", "27.1.0-SNAPSHOT"])
def test_alpha_versions(release, version):
    assert not release(version, "2026-12-13").is_ga


def test_final_version_of_an_alpha(release):
    assert release("27.1.0-A.4", "2026-12-13").final_version == "27.1.0"


def test_heading(release):
    assert release("27.1.0-A.4", "2026-12-13").heading == "27.1.0-A.4 - 2026-12-13"


def test_github_anchor_of_a_release_heading(action_module):
    assert action_module.github_anchor("27.1.0-A.4 - 2026-12-13") == "2710-a4---2026-12-13"


# --- Parsing fragments ---


def test_parse_fragment(action_module):
    text = textwrap.dedent("""\
        ---
        type: fixed
        audience: public
        related: [MNT-24567, ACS-13400]
        breaking: false
        ---
        Folder listings return the correct `totalItems`

        Body line one.

        Body line two.
        """)

    parsed = action_module.parse_fragment(COMMUNITY, "changelog.d/ACS-13428-x.md", text)

    assert parsed == action_module.Fragment(
        source=COMMUNITY,
        path="changelog.d/ACS-13428-x.md",
        type="fixed",
        title="Folder listings return the correct `totalItems`",
        issues=("ACS-13428", "MNT-24567", "ACS-13400"),
        audience="public",
        breaking=False,
        description="Body line one.\n\nBody line two.",
    )


def test_breaking_defaults_to_false(action_module):
    parsed = action_module.parse_fragment(COMMUNITY, "changelog.d/ACS-1-t.md", fragment_text(audience="internal"))
    assert parsed.breaking is False


@pytest.mark.parametrize(
    "text, message",
    [
        ("just text", "no front matter"),
        ("---\n[unclosed\n---\n", "not valid YAML"),
        ("---\n- a list\n---\n", "must be a mapping"),
        ("---\ntype: added\naudience: public\n---\n", "missing title"),
        ("---\ntype: added\naudience: public\n---\n\nTitle on the second line\n", "missing title"),
        ("---\n---\n", "missing type, audience"),
        (fragment_text(type="improved"), "type 'improved' is not one of"),
        (fragment_text(audience="all"), "audience 'all' is not one of"),
        (fragment_text(extra="related: [acs1]\n"), "related must be a list of Jira keys"),
        (fragment_text(extra="related: ACS-1\n"), "related must be a list of Jira keys"),
        (fragment_text(extra="related: []\n"), "related must be a list of Jira keys"),
        (fragment_text(extra="breaking: maybe\n"), "breaking must be true or false"),
        (fragment_text(extra="breaking: true\n"), "a breaking change needs a description"),
        (fragment_text(extra="breakng: true\n"), "unknown field 'breakng'; allowed fields are"),
        (fragment_text(extra="issues: [ACS-1]\n"), "unknown field 'issues'"),
        (fragment_text(type="removed"), "a removed change must set breaking"),
    ],
)
def test_invalid_fragments_name_the_file(action_module, text, message):
    with pytest.raises(action_module.ChangelogError, match=message) as error:
        action_module.parse_fragment(COMMUNITY, "changelog.d/ACS-1-t.md", text)
    assert str(error.value).startswith(f"{COMMUNITY}/changelog.d/ACS-1-t.md: ")


def test_the_issue_comes_from_the_file_name_and_related_is_optional(action_module):
    parsed = action_module.parse_fragment(COMMUNITY, "changelog.d/MNT-7-x.md", fragment_text())

    assert parsed.issues == ("MNT-7",)


def test_related_repeating_the_file_name_key_is_listed_once(action_module):
    text = fragment_text(extra="related: [ACS-1, ACS-2]\n")

    parsed = action_module.parse_fragment(COMMUNITY, "changelog.d/ACS-1-x.md", text)

    assert parsed.issues == ("ACS-1", "ACS-2")


@pytest.mark.parametrize("name", ["notes.md", "acs-1-x.md", "ACS-1.md", "ACS-1-Not_Kebab.md"])
def test_file_name_must_be_jira_key_and_slug(action_module, name):
    with pytest.raises(action_module.ChangelogError, match=r"does not match <JIRA-KEY>-<slug>\.md"):
        action_module.parse_fragment(COMMUNITY, f"changelog.d/{name}", fragment_text())


@pytest.mark.parametrize("breaking", [True, False])
def test_removed_with_breaking_set_either_way_is_valid(action_module, breaking):
    text = fragment_text(type="removed", description="Migrate.", extra=f"breaking: {str(breaking).lower()}\n")

    parsed = action_module.parse_fragment(COMMUNITY, "changelog.d/ACS-1-x.md", text)

    assert parsed.breaking is breaking


def test_read_fragments_accepts_crlf_and_a_byte_order_mark(action_module, tmp_path):
    directory = write_fragments(tmp_path / "changelog.d", {})
    text = fragment_text(title="Windows title", description="Details.").replace("\n", "\r\n")
    (directory / "ACS-1-x.md").write_bytes(b"\xef\xbb\xbf" + text.encode())

    [parsed] = action_module.read_fragments(action_module.Source(COMMUNITY, directory))

    assert (parsed.title, parsed.description) == ("Windows title", "Details.")


def test_read_fragments_skips_readme_and_changelog(action_module, tmp_path):
    directory = write_fragments(
        tmp_path / "changelog.d",
        {
            "ACS-2-b.md": fragment_text(),
            "ACS-1-a.md": fragment_text(),
            "CHANGELOG.md": "# Changelog\n",
            "notes.txt": "not markdown",
        },
    )

    fragments = action_module.read_fragments(action_module.Source(COMMUNITY, directory))

    assert [f.path for f in fragments] == ["changelog.d/ACS-1-a.md", "changelog.d/ACS-2-b.md"]
    assert {f.source for f in fragments} == {COMMUNITY}


def test_read_fragments_rejects_a_file_that_is_not_utf8(action_module, tmp_path):
    directory = write_fragments(tmp_path / "changelog.d", {})
    (directory / "ACS-1-x.md").write_bytes(fragment_text(title="Caf\u00e9").encode("latin-1"))

    with pytest.raises(action_module.ChangelogError, match="ACS-1-x.md: .*UTF-8"):
        action_module.read_fragments(action_module.Source(COMMUNITY, directory))


def test_read_fragments_rejects_a_missing_directory(action_module, tmp_path):
    with pytest.raises(action_module.ChangelogError, match="does not exist"):
        action_module.read_fragments(action_module.Source(COMMUNITY, tmp_path / "missing"))


# --- Assembling ---


def test_alpha_on_a_new_changelog(assemble, fragment):
    result = assemble(
        "27.1.0-A.4", "2026-12-13", [fragment(issues=["ACS-13428"], title="Listing fix", description="Details.")]
    )

    assert result.changelog == (
        "# Changelog\n\nAll notable changes to this project are documented in this file.\n\n"
        "## [27.1.0-A.4](release-notes/27.1.0-A.4.md) - 2026-12-13\n\n"
        f"{PREVIEW_27_1}\n\n"
        "### Fixed\n\n"
        "- Listing fix ([ACS-13428](release-notes/27.1.0-A.4.md#change-acs-13428))\n"
    )
    assert result.release_notes == (
        "# 27.1.0-A.4 release notes\n\n"
        "Released 2026-12-13. Summary: [CHANGELOG](../CHANGELOG.md#2710-a4---2026-12-13)\n\n"
        '## Fixed\n\n### <a id="change-acs-13428"></a>ACS-13428: Listing fix\n\nDetails.\n'
    )
    assert result.released == {}


def test_heading_without_release_notes_is_plain_text(assemble, fragment):
    result = assemble("27.1.0-A.4", "2026-12-13", [fragment()])

    assert "## 27.1.0-A.4 - 2026-12-13\n" in result.changelog
    assert "- A fix (ACS-10)\n" in result.changelog
    assert result.release_notes is None


def test_new_changelog_names_the_project(assemble):
    result = assemble("27.1.0-A.4", "2026-12-13", [], project_name="the Alfresco Content Services repository")

    assert result.changelog.startswith(
        "# Changelog\n\nAll notable changes to the Alfresco Content Services repository are documented in this file.\n"
    )


def test_existing_header_is_kept(assemble):
    result = assemble("27.1.0-A.4", "2026-12-13", [], EXISTING, project_name="something else")

    assert result.changelog.startswith("# Changelog\n\nIntro text.\n")
    assert "something else" not in result.changelog


def test_alpha_replaces_the_previous_alpha_and_keeps_ga_sections(assemble, fragment):
    result = assemble("27.1.0-A.4", "2026-12-13", [fragment(title="New entry")], EXISTING)

    assert "27.1.0-A.3" not in result.changelog
    assert "Old alpha entry" not in result.changelog
    assert "## [26.3.0] - 2026-11-27\n\n### Added\n\n- Shipped in 26.3.0 (ACS-2)\n" in result.changelog
    assert result.changelog.index("27.1.0-A.4 - ") < result.changelog.index("[26.3.0]")


def test_ga_replaces_the_alpha_and_records_every_fragment_it_used(assemble, fragment):
    public = fragment(path="changelog.d/ACS-10-x.md")
    internal = fragment(path="changelog.d/ACS-11-y.md", issues=["ACS-11"], audience="internal")
    other_source = fragment(path="changelog.d/ACS-20-z.md", issues=["ACS-20"], source=ENTERPRISE)
    released = {"26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]}}

    result = assemble("27.1.0", "2027-01-20", [public, internal, other_source], EXISTING, released)

    assert "27.1.0-A." not in result.changelog
    assert "_Preview of" not in result.changelog
    assert "## 27.1.0 - 2027-01-20\n\n### Fixed\n\n- A fix (ACS-10)\n- A fix (ACS-20)\n" in result.changelog
    assert "ACS-11" not in result.changelog
    assert result.released == {
        "26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]},
        "27.1.0": {
            COMMUNITY: ["changelog.d/ACS-10-x.md", "changelog.d/ACS-11-y.md"],
            ENTERPRISE: ["changelog.d/ACS-20-z.md"],
        },
    }


def test_assemble_does_not_change_its_released_argument(assemble, fragment):
    released = {"26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]}}

    assemble("27.1.0", "2027-01-20", [fragment()], "", released)

    assert released == {"26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]}}


def test_ga_without_an_alpha_section_goes_above_the_previous_ga(assemble, fragment):
    existing = EXISTING[: EXISTING.index("## [27.1.0-A.3]")] + EXISTING[EXISTING.index("## [26.3.0]") :]

    result = assemble("26.3.1", "2027-02-01", [fragment()], existing)

    assert result.changelog.index("26.3.1 - ") < result.changelog.index("[26.3.0]")
    assert "Intro text." in result.changelog


def test_rerunning_a_version_replaces_its_section(assemble, fragment):
    first = assemble("27.1.0", "2027-01-20", [fragment(title="First")])

    second = assemble("27.1.0", "2027-01-21", [fragment(title="Second")], first.changelog)

    assert release_headings(second.changelog) == ["## 27.1.0 - 2027-01-21"]
    assert "- Second (ACS-10)" in second.changelog


def test_rerunning_a_ga_keeps_its_entries_and_its_released_record(assemble, fragment):
    first = assemble("27.1.0", "2027-01-20", [fragment()])

    second = assemble("27.1.0", "2027-01-21", [fragment()], first.changelog, first.released)

    assert "- A fix (ACS-10)" in second.changelog
    assert second.released == first.released == {"27.1.0": {COMMUNITY: ["changelog.d/ACS-10-x.md"]}}


def test_rerunning_a_ga_after_its_fragments_were_deleted_keeps_its_released_record(assemble, fragment):
    kept = fragment(path="changelog.d/ACS-10-x.md")
    deleted = fragment(path="changelog.d/ACS-11-y.md", source=ENTERPRISE)
    first = assemble("27.1.0", "2027-01-20", [kept, deleted])

    second = assemble("27.1.0", "2027-01-21", [kept], first.changelog, first.released)
    third = assemble("27.1.0", "2027-01-22", [], second.changelog, second.released)

    expected = {"27.1.0": {COMMUNITY: ["changelog.d/ACS-10-x.md"], ENTERPRISE: ["changelog.d/ACS-11-y.md"]}}
    assert first.released == second.released == third.released == expected


def test_a_fragment_recorded_by_an_earlier_ga_is_not_added_to_a_rerun_of_a_later_ga(assemble, fragment):
    old = fragment(path="changelog.d/ACS-2-z.md")
    released = {"26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]}}

    result = assemble("27.1.0", "2027-01-20", [old], "", released)

    assert result.released["27.1.0"] == {}
    assert result.released["26.3.0"] == {COMMUNITY: ["changelog.d/ACS-2-z.md"]}


def test_skips_released_and_internal_fragments(assemble, fragment):
    fragments = [
        fragment(path="changelog.d/ACS-2-z.md", issues=["ACS-2"], title="Already shipped"),
        fragment(path="changelog.d/ACS-3-i.md", issues=["ACS-3"], title="Internal", audience="internal"),
        fragment(path="changelog.d/ACS-4-n.md", issues=["ACS-4"], title="New"),
    ]
    released = {"26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]}}

    changelog = assemble("27.1.0-A.4", "2026-12-13", fragments, "", released).changelog

    assert "Already shipped" not in changelog
    assert "Internal" not in changelog
    assert "- New (ACS-4)" in changelog


def test_same_path_in_another_source_is_not_released(assemble, fragment):
    fragments = [
        fragment(title="Community"),
        fragment(title="Enterprise", source=ENTERPRISE),
    ]
    released = {"26.3.0": {COMMUNITY: ["changelog.d/ACS-10-x.md"]}}

    changelog = assemble("27.1.0-A.4", "2026-12-13", fragments, "", released).changelog

    assert "- Community" not in changelog
    assert "- Enterprise (ACS-10)" in changelog


def test_orders_by_type_then_breaking_then_issue_key(assemble, fragment):
    fragments = [
        fragment(type="security", issues=["ACS-1"], title="Sec"),
        fragment(type="fixed", issues=["ACS-10"], title="Fix ten"),
        fragment(type="fixed", issues=["ACS-9"], title="Fix nine"),
        fragment(type="added", issues=["ACS-7"], title="Add"),
        fragment(type="fixed", issues=["ACS-80"], title="Fix breaking", breaking=True, description="Migrate."),
    ]

    changelog = assemble("27.1.0-A.4", "2026-12-13", fragments).changelog

    order = [
        changelog.index(text)
        for text in ["### Added", "### Fixed", "**BREAKING:** Fix breaking", "Fix nine", "Fix ten", "### Security"]
    ]
    assert order == sorted(order)


def test_entry_with_several_issues(assemble, fragment):
    with_description = fragment(issues=["ACS-10", "MNT-20"], title="Both", description="Details.")
    without_description = fragment(issues=["ACS-11", "MNT-21"], title="Plain")

    changelog = assemble("27.1.0", "2027-01-20", [with_description, without_description]).changelog

    anchor = "release-notes/27.1.0.md#change-acs-10-mnt-20"
    assert f"- Both ([ACS-10]({anchor}), [MNT-20]({anchor}))\n" in changelog
    assert "- Plain (ACS-11, MNT-21)\n" in changelog


def test_same_issue_and_title_in_two_sources_link_to_their_own_notes(assemble, fragment):
    community = fragment(description="Community details.")
    enterprise = fragment(description="Enterprise details.", source=ENTERPRISE)

    result = assemble("27.1.0", "2027-01-20", [community, enterprise])

    notes = "release-notes/27.1.0.md"
    assert (
        f"- A fix ([ACS-10]({notes}#change-acs-10))\n- A fix ([ACS-10]({notes}#change-acs-10-1))\n" in result.changelog
    )
    assert result.release_notes.index("Community details.") < result.release_notes.index("Enterprise details.")


def link_targets(result) -> list:
    """For each changelog entry that links to the release notes: (its anchor, the notes heading carrying it)."""
    anchors = re.findall(r"release-notes/[^)#]+#([^)]+)\)", result.changelog)
    headings = re.findall(r'^### <a id="([^"]+)"></a>(.*)$', result.release_notes or "", re.MULTILINE)
    assert len({a for a, _ in headings}) == len(headings), f"duplicate ids in the release notes: {headings}"
    ids = dict(headings)
    assert set(anchors) <= set(ids), f"links without a target: {set(anchors) - set(ids)}"
    return [(anchor, ids[anchor]) for anchor in dict.fromkeys(anchors)]


@pytest.mark.parametrize(
    "title",
    ["Use [search](https://example.com)", "Set `my_prop` to _true_", "Fix <b>HTML</b> & entities"],
)
def test_a_title_with_markdown_links_to_its_own_notes(assemble, fragment, title):
    result = assemble("27.1.0", "2027-01-20", [fragment(title=title, description="Details.")])

    assert link_targets(result) == [("change-acs-10", f"ACS-10: {title}")]


def test_each_entry_links_to_its_own_notes_when_titles_differ_only_by_a_suffix(assemble, fragment):
    fragments = [
        fragment(title="A fix", description="First."),
        fragment(title="A fix", description="Second.", source=ENTERPRISE),
        fragment(path="changelog.d/ACS-10-y.md", title="A fix-1", description="Third."),
    ]

    targets = link_targets(assemble("27.1.0", "2027-01-20", fragments))

    assert len(targets) == 3
    assert sorted(heading for _, heading in targets) == ["ACS-10: A fix", "ACS-10: A fix", "ACS-10: A fix-1"]


def test_release_without_changes(assemble):
    result = assemble("27.1.0-A.4", "2026-12-13", [])

    assert result.changelog.endswith(f"## 27.1.0-A.4 - 2026-12-13\n\n{PREVIEW_27_1}\n\n_No notable changes._\n")


def test_a_linked_alpha_heading_is_replaced_by_the_ga(assemble, fragment):
    alpha = assemble("27.1.0-A.4", "2026-12-13", [fragment(description="Details.")])

    ga = assemble("27.1.0", "2027-01-20", [], alpha.changelog)

    assert "27.1.0-A.4" not in ga.changelog
    assert release_headings(ga.changelog) == ["## 27.1.0 - 2027-01-20"]


def test_a_linked_ga_heading_is_kept_by_the_next_alpha(assemble, fragment):
    ga = assemble("27.1.0", "2027-01-20", [fragment(description="Details.")])

    alpha = assemble("27.2.0-A.1", "2027-02-01", [], ga.changelog)

    assert alpha.changelog.count("## [27.1.0](release-notes/27.1.0.md) - 2027-01-20\n") == 1
    assert alpha.changelog.index("27.2.0-A.1 - ") < alpha.changelog.index("[27.1.0]")


@pytest.mark.parametrize(
    "heading",
    [
        "## How to read this file",
        "## 2024 Roadmap",
        "## 2027 support policy",
        "## 1. Versioning",
        "## 1.2.3 - Overview",
        "## 1.2.3 Roadmap",
        "## [1.2.3] - soon",
    ],
)
def test_other_level_two_headings_in_the_header_are_kept(assemble, heading):
    changelog = f"# Changelog\n\n{heading}\n\nText.\n"

    result = assemble("27.1.0-A.4", "2026-12-13", [], changelog)

    assert result.changelog.startswith(changelog)


@pytest.mark.parametrize(
    "heading",
    [
        "## 26.3.0 - 2026-11-27",
        "## [26.3.0] - 2026-11-27",
        "## [26.3.0](release-notes/26.3.0.md) - 2026-11-27",
        "## [26.3.0.1] - 2026-11-27",
    ],
)
def test_every_supported_release_heading_form_is_a_section(assemble, heading):
    changelog = f"# Changelog\n\nIntro.\n\n{heading}\n\n### Added\n\n- Old entry (ACS-1)\n"

    result = assemble("27.1.0", "2027-01-20", [], changelog)

    assert "Old entry" in result.changelog
    assert heading in result.changelog
    assert result.changelog.index("## 27.1.0 - 2027-01-20") < result.changelog.index(heading)


def test_a_preview_heading_is_a_section_and_is_replaced(assemble):
    changelog = "# Changelog\n\n## [27.1.0-A.3] - 2026-12-09\n\n### Fixed\n\n- Old alpha entry (ACS-1)\n"

    result = assemble("27.1.0-A.4", "2026-12-13", [], changelog)

    assert "Old alpha entry" not in result.changelog


# --- Updating the files ---


@pytest.fixture
def packaging(tmp_path, monkeypatch):
    """acs-packaging layout: the changelog has its own directory and reads fragments checked out from other repos."""
    monkeypatch.chdir(tmp_path)
    changelog_dir = tmp_path / "changelog"
    notes = changelog_dir / "release-notes"
    notes.mkdir(parents=True)
    (changelog_dir / "CHANGELOG.md").write_text(EXISTING)
    (changelog_dir / "released.yml").write_text(yaml.safe_dump({"26.3.0": {COMMUNITY: ["changelog.d/ACS-2-z.md"]}}))
    (notes / "27.1.0-A.3.md").write_text("old alpha notes")
    (notes / "26.3.0.md").write_text("ga notes")
    (notes / "README.md").write_text("not release notes")
    community = write_fragments(
        tmp_path / "community" / "changelog.d",
        {
            "ACS-10-x.md": fragment_text(description="Details.\n"),
            "ACS-2-z.md": fragment_text(type="added", title="Shipped"),
        },
    )
    return changelog_dir, community


@pytest.fixture
def settings(action_module, release):
    def make(version, release_date, changelog_directory, sources, project_name="this project"):
        return action_module.Settings(
            release=release(version, release_date),
            changelog_directory=Path(changelog_directory),
            sources=tuple(sources),
            project_name=project_name,
        )

    return make


def test_alpha_writes_its_notes_and_removes_the_previous_alpha_notes(action_module, packaging, settings):
    changelog_dir, community = packaging
    released_before = (changelog_dir / "released.yml").read_text()

    written = action_module.update_files(
        settings("27.1.0-A.4", "2026-12-13", changelog_dir, [action_module.Source(COMMUNITY, community)])
    )

    notes = changelog_dir / "release-notes"
    assert sorted(p.name for p in notes.iterdir()) == ["26.3.0.md", "27.1.0-A.4.md", "README.md"]
    changelog = (changelog_dir / "CHANGELOG.md").read_text()
    assert "- A fix ([ACS-10](release-notes/27.1.0-A.4.md#change-acs-10))" in changelog
    assert "Shipped" not in changelog.split("## [26.3.0]")[0]
    assert (changelog_dir / "released.yml").read_text() == released_before
    assert written == (changelog_dir / "CHANGELOG.md", notes / "27.1.0-A.4.md", 2)


def test_ga_removes_alpha_notes_and_records_released_fragments(action_module, packaging, settings):
    changelog_dir, community = packaging

    action_module.update_files(
        settings("27.1.0", "2027-01-20", changelog_dir, [action_module.Source(COMMUNITY, community)])
    )

    notes = changelog_dir / "release-notes"
    assert sorted(p.name for p in notes.iterdir()) == ["26.3.0.md", "27.1.0.md", "README.md"]
    released_text = (changelog_dir / "released.yml").read_text()
    assert released_text.startswith("# "), "released.yml keeps its explanatory comment"
    assert yaml.safe_load(released_text)["27.1.0"] == {COMMUNITY: ["changelog.d/ACS-10-x.md"]}


def test_release_without_notes_writes_none(action_module, packaging, settings, tmp_path):
    changelog_dir, _ = packaging
    plain = write_fragments(tmp_path / "plain" / "changelog.d", {"ACS-30-p.md": fragment_text()})

    written = action_module.update_files(
        settings("27.1.0-A.4", "2026-12-13", changelog_dir, [action_module.Source(COMMUNITY, plain)])
    )

    assert written[1] is None
    assert sorted(p.name for p in (changelog_dir / "release-notes").iterdir()) == ["26.3.0.md", "README.md"]


def test_reads_every_source(action_module, packaging, settings, tmp_path):
    changelog_dir, community = packaging
    enterprise = write_fragments(
        tmp_path / "enterprise" / "changelog.d",
        {
            "ACS-20-y.md": fragment_text(title="Enterprise fix"),
        },
    )

    action_module.update_files(
        settings(
            "27.1.0-A.4",
            "2026-12-13",
            changelog_dir,
            [
                action_module.Source(COMMUNITY, community),
                action_module.Source(ENTERPRISE, enterprise),
            ],
        )
    )

    changelog = (changelog_dir / "CHANGELOG.md").read_text()
    assert "- A fix ([ACS-10]" in changelog
    assert "- Enterprise fix (ACS-20)" in changelog


@pytest.mark.parametrize("content", ["- a list\n", "26.3.0: [unclosed\n"])
def test_rejects_an_unreadable_released_file(action_module, packaging, settings, content):
    changelog_dir, community = packaging
    (changelog_dir / "released.yml").write_text(content)

    with pytest.raises(action_module.ChangelogError, match="released.yml"):
        action_module.update_files(
            settings("27.1.0-A.4", "2026-12-13", changelog_dir, [action_module.Source(COMMUNITY, community)])
        )

    assert (changelog_dir / "CHANGELOG.md").read_text() == EXISTING


def test_rejects_two_sources_with_the_same_name(action_module, packaging, settings):
    changelog_dir, community = packaging
    source = action_module.Source(COMMUNITY, community)

    with pytest.raises(action_module.ChangelogError, match=f"source names must be unique: {COMMUNITY}"):
        action_module.update_files(settings("27.1.0-A.4", "2026-12-13", changelog_dir, [source, source]))


def test_an_invalid_fragment_leaves_the_files_untouched(action_module, packaging, settings):
    changelog_dir, community = packaging
    (community / "ACS-11-bad.md").write_text("no front matter")

    with pytest.raises(action_module.ChangelogError, match="ACS-11-bad.md"):
        action_module.update_files(
            settings("27.1.0-A.4", "2026-12-13", changelog_dir, [action_module.Source(COMMUNITY, community)])
        )

    assert (changelog_dir / "CHANGELOG.md").read_text() == EXISTING
    assert (changelog_dir / "release-notes" / "27.1.0-A.3.md").exists()


def test_single_repository_with_the_changelog_next_to_its_fragments(action_module, tmp_path, monkeypatch, settings):
    monkeypatch.chdir(tmp_path)
    directory = write_fragments(tmp_path / "changelog.d", {"ACS-10-x.md": fragment_text(title="Search fix")})
    source = action_module.Source(action_module.LOCAL_SOURCE, Path("changelog.d"))

    action_module.update_files(settings("5.3.0", "2027-01-20", "changelog.d", [source], "Alfresco Search"))
    action_module.update_files(settings("5.4.0-A.1", "2027-02-01", "changelog.d", [source], "Alfresco Search"))

    changelog = (directory / "CHANGELOG.md").read_text()
    assert "All notable changes to Alfresco Search are documented in this file." in changelog
    assert "## 5.4.0-A.1 - 2027-02-01\n" in changelog
    assert changelog.count("- Search fix (ACS-10)") == 1
    assert yaml.safe_load((directory / "released.yml").read_text()) == {
        "5.3.0": {action_module.LOCAL_SOURCE: ["changelog.d/ACS-10-x.md"]}
    }


def test_creates_a_missing_changelog_directory(action_module, tmp_path, monkeypatch, settings):
    monkeypatch.chdir(tmp_path)
    source = write_fragments(tmp_path / "changelog.d", {"ACS-10-x.md": fragment_text()})

    action_module.update_files(
        settings("1.0.0", "2027-01-20", "docs/changelog", [action_module.Source(action_module.LOCAL_SOURCE, source)])
    )

    assert (tmp_path / "docs" / "changelog" / "CHANGELOG.md").exists()


# --- Inputs ---


def test_parse_sources(action_module):
    sources = action_module.parse_sources(f"""
        {COMMUNITY}=community/changelog.d

          changelog.d
        """)

    assert sources == (
        action_module.Source(COMMUNITY, Path("community/changelog.d")),
        action_module.Source(action_module.LOCAL_SOURCE, Path("changelog.d")),
    )


@pytest.mark.parametrize("text", ["=changelog.d", f"{COMMUNITY}="])
def test_parse_sources_rejects_an_incomplete_line(action_module, text):
    with pytest.raises(action_module.ChangelogError, match=r"\[NAME=\]DIRECTORY"):
        action_module.parse_sources(text)


def test_parse_sources_rejects_an_empty_list(action_module):
    with pytest.raises(action_module.ChangelogError, match="sources"):
        action_module.parse_sources(" \n ")


def test_parse_date(action_module):
    assert action_module.parse_date("2026-12-13", TODAY) == "2026-12-13"
    assert action_module.parse_date("  ", TODAY) == "2026-12-22"


def test_parse_date_rejects_other_formats(action_module):
    with pytest.raises(action_module.ChangelogError, match="YYYY-MM-DD"):
        action_module.parse_date("13/12/2026", TODAY)


def test_read_settings_defaults(action_module):
    settings = action_module.read_settings({"VERSION": " 27.1.0-A.4 "}, TODAY)

    assert settings == action_module.Settings(
        release=action_module.Release("27.1.0-A.4", "2026-12-22"),
        changelog_directory=Path("."),
        sources=(action_module.Source(action_module.LOCAL_SOURCE, Path("changelog.d")),),
        project_name="this project",
    )


def test_read_settings_from_inputs(action_module):
    settings = action_module.read_settings(
        {
            "VERSION": "27.1.0",
            "RELEASE_DATE": "2027-01-20",
            "CHANGELOG_DIRECTORY": "changelog/repository",
            "SOURCES": f"{COMMUNITY}=community/changelog.d",
            "PROJECT_NAME": " the Alfresco Content Services repository ",
        },
        TODAY,
    )

    assert settings == action_module.Settings(
        release=action_module.Release("27.1.0", "2027-01-20"),
        changelog_directory=Path("changelog/repository"),
        sources=(action_module.Source(COMMUNITY, Path("community/changelog.d")),),
        project_name="the Alfresco Content Services repository",
    )


@pytest.mark.parametrize(
    "version",
    [
        "v27.1.0",
        "27",
        "latest",
        "27.1.0 A.4",
        "27.1.0/../../x",
        "27.1.0-A.4/x",
        "..\\27.1.0",
        "27.1.0\nA.4",
        "27.1.0-A.4\r\n::error::injected",
        "27.1.0-A.4%0A",
    ],
)
def test_read_settings_rejects_a_malformed_version(action_module, version):
    with pytest.raises(action_module.ChangelogError, match="version: expected"):
        action_module.read_settings({"VERSION": version}, TODAY)


def test_run_rejects_a_version_with_a_line_break_without_writing(action_module, repository, capsys):
    code = action_module.run({"VERSION": "27.1.0\n::error::injected"})

    assert code == 1
    assert capsys.readouterr().out.count("\n") == 1
    assert not (repository / "CHANGELOG.md").exists()
    assert not (repository / "release-notes").exists()


@pytest.mark.parametrize("version", ["27.1.0", "26.2.6", "23.1.0.1", "27.1.0-A.4", "23.8.0-A7", "27.1.0-SNAPSHOT"])
def test_read_settings_accepts_the_supported_versions(action_module, version):
    assert action_module.read_settings({"VERSION": f" {version}\n"}, TODAY).release.version == version


@pytest.mark.parametrize("env", [{}, {"VERSION": " "}])
def test_read_settings_requires_a_version(action_module, env):
    with pytest.raises(action_module.ChangelogError, match="version"):
        action_module.read_settings(env, TODAY)


# --- Entry point ---


@pytest.fixture
def repository(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_fragments(tmp_path / "changelog.d", {"ACS-10-x.md": fragment_text(description="Details.\n")})
    return tmp_path


def test_run_writes_the_files_and_the_outputs(action_module, repository, capsys):
    output = repository / "github_output"

    code = action_module.run({"VERSION": "27.1.0-A.4", "RELEASE_DATE": "2026-12-13", "GITHUB_OUTPUT": str(output)})

    assert code == 0
    assert "## [27.1.0-A.4](release-notes/27.1.0-A.4.md) - 2026-12-13" in (repository / "CHANGELOG.md").read_text()
    assert output.read_text() == "changelog-file=CHANGELOG.md\nrelease-notes-file=release-notes/27.1.0-A.4.md\n"
    assert "27.1.0-A.4: 1 fragment(s) read from local" in capsys.readouterr().out


def test_run_without_release_notes_sets_an_empty_output(action_module, repository):
    (repository / "changelog.d" / "ACS-10-x.md").write_text(fragment_text())
    output = repository / "github_output"

    action_module.run({"VERSION": "27.1.0-A.4", "GITHUB_OUTPUT": str(output)})

    assert output.read_text() == "changelog-file=CHANGELOG.md\nrelease-notes-file=\n"


def test_run_works_without_github_output(action_module, repository):
    assert action_module.run({"VERSION": "27.1.0-A.4"}) == 0


def test_run_reports_errors_as_annotations(action_module, repository, capsys):
    (repository / "changelog.d" / "ACS-11-bad.md").write_text("no front matter")

    code = action_module.run({"VERSION": "27.1.0-A.4"})

    assert code == 1
    assert capsys.readouterr().out.startswith("::error::local/changelog.d/ACS-11-bad.md: no front matter")
    assert not (repository / "CHANGELOG.md").exists()


def test_run_escapes_multiline_errors(action_module, repository, capsys):
    (repository / "changelog.d" / "ACS-11-bad.md").write_text("---\n[unclosed\n---\n")

    action_module.run({"VERSION": "27.1.0-A.4"})

    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert "%0A" in out


def test_main_exits_with_the_run_result(action_module, repository, monkeypatch):
    monkeypatch.delenv("VERSION", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        action_module.main()
    assert exit_info.value.code == 1
