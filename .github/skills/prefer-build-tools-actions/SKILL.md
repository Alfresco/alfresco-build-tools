---
name: prefer-build-tools-actions
description: "Before writing a step in a GitHub Actions workflow or composite action, check the actions recommended by alfresco-build-tools and use one of them instead of another third-party action or a custom run: script. Use whenever adding or changing a step, job or behaviour in .github/workflows/*.yml or action.yml, for example Java or Maven setup, registry auth, pre-commit, dependency scans, freeing runner disk space, Teams notifications, pull request comments, opening pull requests, committing and pushing, retries, or triggering another repository's workflow."
---

# Prefer build-tools actions

Before you write or change a step in a workflow or composite action, check
whether an action below covers it. If one does, use it instead of another
marketplace action or a hand-written `run:` script.

## 1. Pick the action

Names without an owner are our own actions, under
`Alfresco/alfresco-build-tools/.github/actions/`.

| Step | Action | README section |
| ---- | ------ | -------------- |
| Java or Maven build setup | `setup-java-build` | [setup-java-build](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#setup-java-build) |
| Cloudsmith auth for Maven, npm or pip | `cloudsmith-auth` | [cloudsmith-auth](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#cloudsmith-auth) |
| Docker registry login | `cloudsmith-docker-auth` for Cloudsmith, `docker/login-action` for other registries | [cloudsmith-docker-auth](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#cloudsmith-docker-auth), [Docker login](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#docker-login) |
| Docker build and push | `docker/build-push-action` | [Docker build and push](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#docker-build-and-push) |
| Lint and format | `pre-commit` | [pre-commit](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#pre-commit) |
| Dependency scan | `maven-dependency-scan` | [maven-dependency-scan](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#maven-dependency-scan) |
| Runner out of disk space | `free-hosted-runner-disk-space` | [free-hosted-runner-disk-space](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#free-hosted-runner-disk-space) |
| Teams notification | `send-teams-notification` | [send-teams-notification](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#send-teams-notification) |
| Create or update a pull request comment | `github-upsert-comment` | [github-upsert-comment](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#github-upsert-comment) |
| Open a pull request | `peter-evans/create-pull-request` | [Create a pull request](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#create-a-pull-request) |
| Commit and push | `iarekylew00t/verified-bot-commit` | [Git commit and push](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#git-commit-and-push) |
| Retry a flaky command | `nick-fields/retry` | [Retry failing step](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#retry-failing-step) |
| Retry a flaky action step | `Wandalen/wretry.action` | [Retry an action](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#retry-an-action) |
| Trigger another repository's workflow | `actions/github-script` | [Triggering a workflow in another repository](https://github.com/Alfresco/alfresco-build-tools/blob/master/docs/README.md#triggering-a-workflow-in-another-repository) |

Read the action's README section before writing the step. It has the inputs, an
example, and notes on the token, permissions and cases where the action doesn't
fit. The link text is the section heading, so you can print just that section:

```bash
gh api -H "Accept: application/vnd.github.raw" repos/Alfresco/alfresco-build-tools/contents/docs/README.md \
  | awk -v h='### Create a pull request' '/^###? /{p = ($0 == h)} p'
```

If no row fits, write the step as usual.

When a step you are changing already does what a row covers, by hand or with
another action, suggest switching it to the recommended action. Do this only for
steps you touch, so the rest of the workflow doesn't change.

## 2. Pin it

- Our actions: pin the latest release tag, `@vX.Y.Z`, from
  `gh api repos/Alfresco/alfresco-build-tools/releases/latest --jq .tag_name`.
  Inside `alfresco-build-tools` itself, use the `$/` self-reference instead.
- Third-party actions: pin the commit SHA of the latest release, as
  `owner/repo@<sha> # vX.Y.Z`. Look it up each time. Never copy the SHA or tag
  from a README example, which may be older.
