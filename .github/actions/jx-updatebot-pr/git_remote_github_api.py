#!/usr/bin/env python3
"""Git remote helper that pushes commits through the GitHub Git Data API.

Installed as ``git-remote-github-api`` and reached through
``url.github-api::https://.pushInsteadOf=https://``, it turns every
``git push`` into API calls: one blob per changed file, one tree and one
commit per local commit, then a ref update. GitHub signs a commit created this
way when the request authenticates as a GitHub App and sets no author,
committer or signature, so the commit shows as Verified without a GPG key.

Only pushes go through this helper: clones and fetches keep using git over
HTTPS. The token comes from GIT_TOKEN (or GITHUB_TOKEN), the API from
GITHUB_API_URL and the expected host from GITHUB_SERVER_URL.

See https://git-scm.com/docs/gitremote-helpers for the protocol.
"""

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ZERO_SHA = "0" * 40
MAX_COMMITS = 100
RETRY_STATUSES = {500, 502, 503, 504}


class PushError(Exception):
    """A push failure reported to git for a single ref."""


def log(message: str) -> None:
    print(f"github-api: {message}", file=sys.stderr, flush=True)


def git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=data, check=True, capture_output=True).stdout


def git_text(*args: str) -> str:
    return git(*args).decode().strip()


def parse_repo(url: str, server_url: str) -> str:
    """Return ``owner/repo`` for a GitHub HTTPS URL, credentials stripped."""
    parsed = urllib.parse.urlsplit(url)
    expected = urllib.parse.urlsplit(server_url)
    if parsed.scheme != "https" or parsed.hostname != expected.hostname:
        raise PushError(f"only pushes to {expected.hostname} over https are supported")
    path = parsed.path.strip("/")
    path = path.removesuffix(".git")
    parts = path.split("/")
    if len(parts) != 2 or not all(parts):
        raise PushError(f"cannot read owner/repo from the remote URL path {parsed.path!r}")
    return "/".join(parts)


class GitHub:
    """Minimal GitHub REST client for the Git Data API."""

    def __init__(self, api_url: str, token: str, repo: str, retries: int = 3, backoff: float = 2.0):
        self.base = f"{api_url.rstrip('/')}/repos/{repo}"
        self.token = token
        self.retries = retries
        self.backoff = backoff

    def request(self, method: str, path: str, body: dict | None = None) -> dict | None:
        """Send a request; return the JSON body, or None for a 404."""
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(self.retries):
            req = urllib.request.Request(f"{self.base}{path}", data=data, method=method)
            req.add_header("Authorization", f"Bearer {self.token}")
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("X-GitHub-Api-Version", "2022-11-28")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    return None
                detail = err.read().decode(errors="replace")
                if err.code in RETRY_STATUSES and attempt + 1 < self.retries:
                    time.sleep(self.backoff * (attempt + 1))
                    continue
                raise PushError(f"{method} {path} failed with HTTP {err.code}: {detail}") from err
        raise AssertionError("unreachable")  # pragma: no cover

    def require(self, method: str, path: str, body: dict | None = None) -> dict:
        result = self.request(method, path, body)
        if result is None:
            raise PushError(f"{method} {path} returned 404: check the token can write to the repository")
        return result

    def has_commit(self, sha: str) -> bool:
        return self.request("GET", f"/git/commits/{sha}") is not None

    def create_blob(self, content: bytes) -> str:
        body = {"content": base64.b64encode(content).decode(), "encoding": "base64"}
        return self.require("POST", "/git/blobs", body)["sha"]

    def create_tree(self, base_tree: str, entries: list) -> str:
        return self.require("POST", "/git/trees", {"base_tree": base_tree, "tree": entries})["sha"]

    def create_commit(self, message: str, tree: str, parents: list) -> dict:
        # No author, committer or signature: GitHub signs the commit as the App.
        return self.require("POST", "/git/commits", {"message": message, "tree": tree, "parents": parents})

    def get_ref(self, branch: str) -> str | None:
        ref = self.request("GET", f"/git/ref/heads/{urllib.parse.quote(branch)}")
        return ref["object"]["sha"] if ref else None

    def set_ref(self, branch: str, sha: str, force: bool) -> None:
        if self.get_ref(branch) is None:
            self.require("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
        else:
            self.require("PATCH", f"/git/refs/heads/{urllib.parse.quote(branch)}", {"sha": sha, "force": force})

    def delete_ref(self, branch: str) -> None:
        self.request("DELETE", f"/git/refs/heads/{urllib.parse.quote(branch)}")


def commit_parents(sha: str) -> list:
    return git_text("rev-list", "--parents", "-n", "1", sha).split()[1:]


def commit_message(sha: str) -> str:
    raw = git("cat-file", "commit", sha)
    _, _, message = raw.partition(b"\n\n")
    return message.decode()


def commits_to_replay(gh: GitHub, sha: str) -> list:
    """Local commits missing on GitHub, oldest first, stopping at a commit GitHub has."""
    missing = []
    current = sha
    while not gh.has_commit(current):
        if len(missing) >= MAX_COMMITS:
            raise PushError(f"more than {MAX_COMMITS} commits to push; refusing")
        parents = commit_parents(current)
        if len(parents) != 1:
            raise PushError(f"commit {current} has {len(parents)} parents; only linear history can be pushed")
        missing.append(current)
        current = parents[0]
    missing.reverse()
    return missing


def tree_entries(gh: GitHub, parent: str, sha: str) -> list:
    """Tree entries that turn the parent's tree into this commit's tree."""
    raw = git("diff-tree", "-r", "-z", "--no-renames", "--raw", parent, sha)
    fields = raw.split(b"\0")
    entries = []
    for i in range(0, len(fields) - 1, 2):
        old_mode, new_mode, _, new_sha, status = fields[i].decode().lstrip(":").split(" ")
        path = fields[i + 1].decode()
        if status == "D":
            kind = "commit" if old_mode == "160000" else "blob"
            entries.append({"path": path, "mode": old_mode, "type": kind, "sha": None})
        elif new_mode == "160000":
            entries.append({"path": path, "mode": new_mode, "type": "commit", "sha": new_sha})
        else:
            blob = gh.create_blob(git("cat-file", "blob", new_sha))
            if blob != new_sha:
                raise PushError(f"GitHub stored {path} as blob {blob}, expected {new_sha}")
            entries.append({"path": path, "mode": new_mode, "type": "blob", "sha": new_sha})
    return entries


def replay(gh: GitHub, sha: str) -> str:
    """Recreate the local commits behind ``sha`` on GitHub; return the new head."""
    mapping = {}
    for commit in commits_to_replay(gh, sha):
        parent = commit_parents(commit)[0]
        new_parent = mapping.get(parent, parent)
        expected_tree = git_text("rev-parse", f"{commit}^{{tree}}")
        entries = tree_entries(gh, parent, commit)
        tree = gh.create_tree(git_text("rev-parse", f"{parent}^{{tree}}"), entries) if entries else expected_tree
        if tree != expected_tree:
            raise PushError(f"GitHub built tree {tree} for {commit}, expected {expected_tree}")
        created = gh.create_commit(commit_message(commit), tree, [new_parent])
        verification = created.get("verification") or {}
        if not verification.get("verified"):
            # Fail before any ref moves: an unverified commit would be rejected by
            # targets that require signed commits, so never leave one on a branch.
            reason = verification.get("reason", "unknown")
            raise PushError(
                f"GitHub did not verify commit {created['sha']} for {commit} ({reason}): "
                "git-token must be a GitHub App installation token"
            )
        log(f"created verified commit {created['sha']} for {commit}")
        mapping[commit] = created["sha"]
    return mapping.get(sha, sha)


def push_ref(gh: GitHub, spec: str) -> None:
    force = spec.startswith("+")
    src, _, dst = spec.lstrip("+").partition(":")
    if not dst.startswith("refs/heads/"):
        raise PushError("only branches can be pushed")
    branch = dst.removeprefix("refs/heads/")
    if not src:
        gh.delete_ref(branch)
        log(f"deleted {branch}")
        return
    head = replay(gh, git_text("rev-parse", f"{src}^{{commit}}"))
    gh.set_ref(branch, head, force)
    log(f"{branch} -> {head}")


def run(stdin, stdout, gh_factory) -> None:
    """Serve git's remote-helper commands from stdin."""
    pushes = []
    for line in stdin:
        line = line.rstrip("\n")
        if line == "capabilities":
            stdout.write("push\n\n")
        elif line.startswith("list"):
            # Report no remote refs: git then sends every ref as a create or forced update,
            # and replay() finds the commits GitHub already has by asking the API.
            stdout.write("\n")
        elif line.startswith("push "):
            pushes.append(line.removeprefix("push "))
            continue
        elif line == "":
            if not pushes:
                return
            gh = None
            for spec in pushes:
                dst = spec.partition(":")[2]
                try:
                    gh = gh or gh_factory()
                    push_ref(gh, spec)
                    stdout.write(f"ok {dst}\n")
                except (PushError, subprocess.CalledProcessError) as err:
                    log(f"error: {err}")
                    reason = str(err).splitlines()[0] if str(err) else "push failed"
                    stdout.write(f"error {dst} {reason}\n")
            stdout.write("\n")
            pushes = []
        else:
            raise SystemExit(f"github-api: unsupported command {line!r}")
        stdout.flush()


def main(argv: list) -> None:
    if len(argv) < 3:
        raise SystemExit("usage: git-remote-github-api <remote> <url>")
    url = argv[2]
    token = os.environ.get("GIT_TOKEN") or os.environ.get("GITHUB_TOKEN")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com")

    def gh_factory() -> GitHub:
        if not token:
            raise PushError("GIT_TOKEN is not set")
        return GitHub(api_url, token, parse_repo(url, server_url))

    run(sys.stdin, sys.stdout, gh_factory)


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv)
