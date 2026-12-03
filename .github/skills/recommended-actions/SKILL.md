---
name: recommended-actions
description: "Pick the recommended GitHub Action for a workflow step from the alfresco-build-tools docs, pinned to its latest release, and choose the right token for it. Use when adding or changing a workflow step that opens or comments on a pull request, commits and pushes, logs in to a container registry, builds and pushes an image, retries a flaky step, triggers a workflow in another repository, or mints a GitHub App token, instead of hand-writing the step with git, gh or curl."
---

# Recommended actions

The list of recommended actions is `docs/README.md` in
`Alfresco/alfresco-build-tools`: "GitHub Actions provided by us" for the
organization's own actions, and "GitHub Actions provided by community" for
third-party ones. It changes, so read it from `master` every time rather than
from memory:

```bash
gh api -H "Accept: application/vnd.github.raw" repos/Alfresco/alfresco-build-tools/contents/docs/README.md
```

## 1. Pick the action

Find the section that covers the step. Prefer an action from "provided by us",
then one from "provided by community". Follow that section's notes on tokens,
permissions and when not to use the action.

If no section covers the step, write it by hand and tell the user, so the
action can be added to the docs.

## 2. Pin it

- A third-party action: pin the commit SHA of its latest release, with the tag
  as a comment: `uses: owner/repo@<sha> # vX.Y.Z`. Look both up every time.
  Never copy the SHA or the tag from a docs example, which may be older:

  ```bash
  tag=$(gh api repos/<owner>/<repo>/releases/latest --jq .tag_name)
  gh api repos/<owner>/<repo>/commits/"$tag" --jq .sha
  ```

  If the action publishes no releases, take its newest version tag from
  `gh api repos/<owner>/<repo>/tags` instead.

- An `Alfresco/alfresco-build-tools` action: pin the latest release tag,
  `@vX.Y.Z`, from
  `gh api repos/Alfresco/alfresco-build-tools/releases/latest --jq .tag_name`.
  Inside `alfresco-build-tools` itself, use the `$/` self-reference instead.

## 3. Choose the token

- Events caused by `GITHUB_TOKEN` start no new workflow runs, except
  `workflow_dispatch` and `repository_dispatch`. A pull request opened or
  updated with it never starts its required checks, and a push made with it
  runs no CI.
- Use a GitHub App token when the step must trigger further workflows or write
  to another repository. Mint it with `actions/create-github-app-token`. Reuse
  the App client ID variable and private key secret that the repository's
  workflows already pass to that action. If none do, ask the user which App to
  use. Check with the user that the App is installed on every repository the
  step writes to.
- Scope the App token. With neither `owner` nor `repositories` set, it covers
  only the current repository. For another repository, list it in
  `repositories`: `owner` without `repositories` gives the token every
  repository the App is installed on.
- Otherwise keep `GITHUB_TOKEN`, with the narrowest `permissions:` the step
  needs.

## 4. Commit through the API

Create commits with an action that commits through the GitHub API, such as
`create-pull-request` with `sign-commits: true` or the one under "Git commit and
push". Those commits are verified, so they pass rulesets that require signed
commits. A `git commit` and `git push` in a `run:` step creates unsigned
commits.
