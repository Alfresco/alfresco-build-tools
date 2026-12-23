# Changelog fragment format

A changelog fragment is a small Markdown file that describes one change. Each
pull request adds its fragments to the fragments directory (`changelog.d/` by
default), and a release job later assembles them into the changelog. The
`check-changelog-fragments` action validates every fragment a pull request adds
or changes against the format below. To add the action to a workflow, see
[docs/README.md](../../../docs/README.md#check-changelog-fragments).

## Anatomy of a fragment

```markdown
---
type: added
audience: public
related: [ACS-13001]
---
Add the `system.cleanup.maxAge` property to configure how long content stays in the trash

Content older than the configured age is purged by the nightly cleanup job. The
default is 30 days, which matches the previous hard-coded value.
```

A fragment has three parts:

1. YAML front matter between two `---` lines.
2. The title, on the first line after the front matter. It becomes the
   changelog entry, so write it as one complete sentence that makes sense
   without the rest of the file.
3. An optional description after the title. Use it for details, configuration
   steps or migration instructions.

## File name

Name the file `<JIRA-KEY>-<slug>.md`, where the slug is lowercase kebab case:
`ACS-12345-short-description.md`. Put it directly in the fragments directory,
not in a subdirectory. One Jira work item can have several fragments if it
makes more than one user-visible change; give each a different slug.

## Front matter fields

| Field      | Required | Values                                                                |
|------------|----------|-----------------------------------------------------------------------|
| `type`     | yes      | `added`, `changed`, `deprecated`, `removed`, `fixed` or `security`    |
| `audience` | yes      | `public` or `internal`                                                |
| `related`  | no       | a list of Jira work item keys, e.g. `[MNT-24567, ACS-13002]`          |
| `breaking` | no       | `true` or `false`; required when `type` is `removed`                  |

Any other field fails the check. This catches typos such as `breakng: true`,
which would otherwise be ignored silently.

### type

The type decides which section of the changelog the entry goes to.

`added` is for new functionality, such as a new feature, endpoint or
configuration property.

```markdown
---
type: added
audience: public
---
Add the `system.cleanup.maxAge` property to configure how long content stays in the trash
```

`changed` is for changes to existing behavior, including library and
dependency upgrades.

```markdown
---
type: changed
audience: public
---
Upgrade Spring Framework to 6.2.3
```

`deprecated` marks functionality that still works but will be removed in a
future release. Name what to use instead.

```markdown
---
type: deprecated
audience: public
---
Deprecate the `system.cleanup.legacyMode` property; use `system.cleanup.maxAge` instead
```

`removed` is for functionality that has been taken out. A removal must set
`breaking` explicitly, so that the author decides whether callers need to act.

```markdown
---
type: removed
audience: public
breaking: true
---
Remove the deprecated `/api/legacy/search` endpoint

Use `/api/-default-/public/search/versions/1/search` instead. The request body
uses the same query syntax.
```

`fixed` is for bug fixes.

```markdown
---
type: fixed
audience: public
---
Folder listings return the correct totalItems for non-admin users
```

`security` is for fixes to security vulnerabilities, including dependency
upgrades made for a CVE. Name the CVE when there is one, but leave exploit
details out of the fragment.

```markdown
---
type: security
audience: public
---
Fix stored cross-site scripting in folder descriptions
```

### audience

`public` fragments go into the changelog published to customers. Write them for
someone who runs or integrates with the product and does not know the code.

`internal` fragments are left out of the published changelog entirely. They stay
in the repository and its git history, so the team can still trace the change.
Use `internal` for changes that no customer can observe:

- refactoring with no change in behavior
- build, CI and test changes
- upgrades of test-only or build-only dependencies

If a pull request needs no record at all, add the skip label (`no-changelog` by
default) instead of an internal fragment.

### breaking

Set `breaking: true` when the change breaks backward compatibility: an
existing configuration, API call, integration or stored data stops working, or
behaves differently, unless the user takes action. Typical cases are a removed
or renamed endpoint, property or method, a changed default value, and a
required data migration.

A breaking change must have a description after the title that tells users how
to migrate. The check fails if the description is missing.

`breaking` defaults to `false`, so you can leave it out for most changes. It
must be set explicitly, to either value, when `type` is `removed`.

### related

`related` lists other Jira work items connected to the change, such as the
customer support ticket that reported a bug or the epic it belongs to. Each
entry must be a Jira key in uppercase, like `MNT-24567`. Leave the field out
when there is nothing to list; an empty list fails the check.

## Full example

`changelog.d/ACS-13428-sharedlink-expiry-default.md`:

```markdown
---
type: changed
audience: public
breaking: true
related: [MNT-24567, ACS-13400]
---
Shared links now expire after 30 days by default

Shared links created before the upgrade keep their current expiry date. To
restore the previous behavior, where links never expire, set
`system.sharedlink.defaultExpiryDays=0` in `alfresco-global.properties`.
```

The `README.md` in the fragments directory is not a fragment and is never
checked.
