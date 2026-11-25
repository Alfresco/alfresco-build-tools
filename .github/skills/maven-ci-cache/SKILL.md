---
name: maven-ci-cache
description: "Fix GitHub Actions Maven caching in a repo whose CI pulls far more from the artifact repository (Cloudsmith, Nexus) than it should: one job saves a complete ~/.m2 cache, every other job restores it with setup-java-build cache-mode: restore. Use when: Cloudsmith or Nexus admins complain about bandwidth or a repo gets HTTP 402/429 from them; job logs show 'Unable to reserve cache ... another job may be creating this cache'; many parallel Maven jobs (TAS or integration matrices) each run the full build; the repo's Actions cache sits at the 10 GB limit; a cleanup script deletes parts of ~/.m2/repository at the end of jobs."
---

# Make one job save the Maven cache

`setup-java-build` (and plain `actions/cache` on `~/.m2/repository`) restores
the cache at the start of a job and saves it at the end. Cache entries are
immutable, so in a workflow with many parallel Maven jobs **whichever job
finishes first saves**. That is usually a short job (pre-commit, lint) that
never resolved the build's dependencies. Every other job then downloads them
again, on every run.

The fix: every job restores only, and one job that runs the full build saves.

Worked example: Alfresco/acs-packaging#3730 (1.7 TB/week from Cloudsmith,
about 48 build jobs per run), built on Alfresco/alfresco-build-tools#1662,
which added `cache-mode` to `setup-java-build`.

## Step 0: Survey the repo

```bash
# Jobs that touch the Maven cache, and cleanup scripts that delete from it
git grep -n -E "setup-java-build|actions/cache|\.m2/repository" -- '.github/workflows/*.yml' '.github/actions/**' 'scripts/**'
# Cache entries and usage (limit is 10 GB per repo)
gh cache list --limit 50 --json key,ref,sizeInBytes,createdAt,lastAccessedAt \
  --jq '.[] | "\(.sizeInBytes/1048576|floor)MB \(.ref) \(.key) \(.createdAt)"'
gh api "repos/{owner}/{repo}/actions/cache/usage"
# Run volume over the last week
gh run list --limit 300 --created ">=$(date -d '7 days ago' +%F)" --json workflowName,event \
  --jq 'group_by(.workflowName+" "+.event) | .[] | "\(length) \(.[0].workflowName) \(.[0].event)"'
```

Then read the logs of one recent default-branch run. `gh run view --log` fails
on big runs, so fetch a few jobs with `gh run view --job <id> --log` and grep:

```bash
grep -E "Cache restored from key|Cache not found|Cache saved with key|Unable to reserve cache|Cache Size"
```

Note which job saved (`Cache saved with key`) and when, and how many failed
to save (`Unable to reserve cache`). `-ntp` hides Maven download lines, so
estimate per-job traffic as reported bandwidth divided by build jobs per week.

## Diagnose

Look for each of these. acs-packaging had all four:

1. **Wrong saver:** the job that saves finishes long before the build jobs and
   doesn't run the full build.
2. **Cleanup that defeats the cache:** a script deletes current, released
   artifacts from `~/.m2/repository` before the save (often left over from
   Travis), so every job downloads them again.
3. **PR entries evicting the default branch's:** every PR run saves its own
   entry. Those entries are visible only to that PR, yet they count towards the
   10 GB limit and push the default branch's entry out.
4. **Key churn:** a key on `hashFiles('**/pom.xml')` changes on every version
   bump. That is fine with one saver, but with eviction on top, jobs start
   with no cache at all.

## Refactor

Use a `setup-java-build` release that has `cache-mode` (check
`docs/README.md`), SHA-pinned like every other action.

### 1. Every job restores only

```yaml
      - uses: Alfresco/alfresco-build-tools/.github/actions/setup-java-build@<sha> # vX.Y.Z
        with:
          java-version: "21"
          cache-mode: restore
```

Apply it in every workflow that uses the same key prefix (CI, release,
scheduled, formatter), not only the busy one. Any job left on
`restore-save` can win the race again.

If a job calls `setup-java-build` twice to switch JDK, replace the second call
with `actions/setup-java` (`overwrite-settings: false`) so it doesn't restore
the cache again.

### 2. One job saves, after a full build

Add a dedicated job, or pick one that already runs the whole build, and keep
the default `restore-save`:

```yaml
  maven_cache:
    name: "Save Maven cache"
    needs: [commit_parser]
    if: github.event_name == 'push' && (github.ref_name == 'master' || startsWith(github.ref_name, 'release/'))
    steps:
      - uses: actions/checkout@<sha> # vX.Y.Z
      - uses: Alfresco/alfresco-build-tools/.github/actions/setup-java-build@<sha> # vX.Y.Z
        id: setup-java-build
        with:
          java-version: "21"
      - name: "Build"
        if: steps.setup-java-build.outputs.cache-hit != 'true'
        run: <the same build the test jobs run>
      - name: "Resolve the test modules dependencies"
        if: steps.setup-java-build.outputs.cache-hit != 'true'
        run: mvn -B -ntp -q install -f tests/pom.xml -DskipTests -P<test profiles>
      # Keep this the last step: setup-java-build saves the repository right after it, at the end of the job.
      - name: "Prune the Maven repository"
        if: steps.setup-java-build.outputs.cache-hit != 'true'
        run: bash ./scripts/ci/cleanup_cache.sh
```

- Save only on default and release branch pushes. Those entries are the only
  ones every PR and branch can restore. Check whether runs started from a
  release workflow through `workflow_call` keep `github.event_name == 'push'`.
- Resolve the dependencies of the test modules too, otherwise each test job
  still downloads its own. Check that their poms bind nothing heavy (docker
  builds, WAR assembly) outside opt-in profiles.
- The `cache-hit` check skips everything on re-runs, because the entry already
  exists and can't be overwritten.

### 3. Prune old versions, keep current ones

Keep the cache bounded without deleting what the next run needs: for the
artifacts that get a new version on every bump, delete version folders that
don't match the versions the build uses now, plus SNAPSHOTs. Leave everything
else alone. Run it only in the saving job, as its last step.

acs-packaging's `scripts/ci/cleanup_cache.sh` reads the versions from the poms
(including an upstream clone the build leaves behind) and prunes
`~/.m2/repository/org/alfresco/<artifact>/<version>/`. Test it against a fake
tree before pushing: build a temp dir with current, old and SNAPSHOT version
folders, point the script at it, and list what survives.

### 4. Make the test jobs wait, when bumps are frequent

If most default-branch pushes change the poms (bump bots), parallel test jobs
restore the previous entry and each downloads the bumped artifacts. Make them
wait for the saver:

```yaml
    needs:
      - test_run_check
      - maven_cache
    if: ${{ !cancelled() && needs.test_run_check.outputs.tests == 'true' }}
```

- `!cancelled()` keeps them running when the saver is skipped (PRs) or fails.
  Without it GitHub skips every dependent job on PRs.
- An `if:` that starts with `!` needs `${{ }}`, otherwise YAML reads it as a
  tag.
- It costs the saver's duration on default-branch runs that change the poms.
  Skip this step when pom changes are rare.

### 5. GitHub App tokens

While editing these jobs, check the app tokens: scope them to the private
repos the build clones, with `permission-contents: read`. Check public repos
out with the default `GITHUB_TOKEN`.

## Verify

- `actionlint` on the changed workflows.
- PR run: every job logs `Cache restored from key`, and none logs
  `Cache saved` or `Unable to reserve cache`.
- First default-branch run after merging: only the saver saves.
- `gh api "repos/{owner}/{repo}/actions/cache/usage"` drops below the limit
  as old PR entries age out (unused entries expire after 7 days).
- Ask the artifact repository admins for the repo's traffic a week later.

## Gotchas

- **Don't wipe the cache.** With no entry at all, every parallel job of the
  next run starts empty, which is the worst traffic spike you can cause. If
  the entry for the current poms was saved by the wrong job, delete just that
  one entry before merging (`gh cache delete <id>`). The saver then restores
  an older entry by prefix and saves a complete one.
- **The same pom hash means an exact hit.** If the PR changes no `pom.xml`,
  the merge commit has the same key as the default branch head, and the saver
  skips on `cache-hit`. That is why the entry above needs deleting.
- **`actions/cache` only saves when the job succeeds.** A failing step in the
  saver means no entry for that run.
- **Restore is by prefix, one entry, whole.** On a miss, `restore-keys`
  restores the newest entry starting with the prefix, searching the current
  ref, then the base branch, then the default branch. It never restores
  another PR's entry.
- **Keep the key format.** Changing `cache-key-prefix` orphans every existing
  entry and forces a cold start.
- **A warning on a cold start is expected.** In `restore` mode
  `setup-java-build` warns when no entry matches the prefix. That is normal on
  the first run, and a misconfiguration only if it repeats on every run.
- **Bigger win, bigger change.** Jobs that each run the full build still
  download whatever the cache lacks. Building once and sharing the result
  (docker images and `~/.m2` changes as a run artifact) removes that too, but
  it is a separate, larger refactor. Offer it as a follow-up, don't fold it in.
