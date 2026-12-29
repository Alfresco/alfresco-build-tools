"""Tests for the git-remote-github-api helper.

A fake GitHub Git Data API backed by a bare repository stands in for GitHub, so
real ``git push`` runs exercise the helper end to end and the trees GitHub would
build can be checked against the local ones.
"""

import base64
import io
import json
import os
import re
import subprocess
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import git_remote_github_api as helper
import pytest

HELPER = Path(helper.__file__).resolve()
REMOTE_URL = "https://github.com/acme/target.git"
BOT_ENV = {
    "GIT_AUTHOR_NAME": "acme-app[bot]",
    "GIT_AUTHOR_EMAIL": "1+acme-app[bot]@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "GitHub",
    "GIT_COMMITTER_EMAIL": "noreply@github.com",
}


def git(cwd: Path, *args: str, env: dict | None = None, data: bytes | None = None) -> str:
    full_env = {**os.environ, **(env or {})}
    result = subprocess.run(["git", *args], cwd=cwd, env=full_env, input=data, check=True, capture_output=True)
    return result.stdout.decode().strip()


class FakeGitHub:
    """Serves the Git Data API endpoints the helper uses, backed by a bare repo."""

    def __init__(self, bare: Path):
        self.bare = bare
        self.calls = []
        self.verified = True
        self.fail = {}  # (method, path regex) -> list of statuses to return first
        self.blob_override = None
        self.tree_override = None

    def g(self, *args, env=None, data=None):
        return git(self.bare, *args, env=env, data=data)

    def has(self, sha: str) -> bool:
        return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=self.bare).returncode == 0

    def handle(self, method: str, path: str, body: dict | None):
        self.calls.append((method, path, body))
        for (fail_method, pattern), statuses in self.fail.items():
            if fail_method == method and re.search(pattern, path) and statuses:
                return statuses.pop(0), {"message": "injected"}
        prefix = "/repos/acme/target"
        assert path.startswith(prefix), path
        path = path.removeprefix(prefix)
        if method == "GET" and path.startswith("/git/commits/"):
            sha = path.rsplit("/", 1)[1]
            return (200, {"sha": sha}) if self.has(sha) else (404, {})
        if method == "POST" and path == "/git/blobs":
            sha = self.g("hash-object", "-w", "--stdin", data=base64.b64decode(body["content"]))
            return 201, {"sha": self.blob_override or sha}
        if method == "POST" and path == "/git/trees":
            index = self.bare / "fake-index"
            env = {"GIT_INDEX_FILE": str(index)}
            self.g("read-tree", body["base_tree"], env=env)
            lines = []
            for entry in body["tree"]:
                if entry["sha"] is None:
                    lines.append(f"0 {'0' * 40}\t{entry['path']}")
                else:
                    lines.append(f"{entry['mode']} {entry['sha']}\t{entry['path']}")
            self.g("update-index", "--index-info", env=env, data=("\n".join(lines) + "\n").encode())
            tree = self.g("write-tree", env=env)
            index.unlink()
            return 201, {"sha": self.tree_override or tree}
        if method == "POST" and path == "/git/commits":
            assert set(body) == {"message", "tree", "parents"}, "author/committer would stop GitHub signing"
            args = ["commit-tree", body["tree"]]
            for parent in body["parents"]:
                args += ["-p", parent]
            # A distinct committer keeps the fake's commit apart from the local one
            # even when both are made within the same second.
            env = {**BOT_ENV, "GIT_COMMITTER_NAME": "fake-github", "GIT_COMMITTER_EMAIL": "fake@github.invalid"}
            sha = self.g(*args, env=env, data=body["message"].encode())
            verification = {"verified": self.verified, "reason": "valid" if self.verified else "unsigned"}
            return 201, {"sha": sha, "verification": verification}
        if method == "GET" and path.startswith("/git/ref/heads/"):
            branch = path.removeprefix("/git/ref/heads/")
            try:
                sha = self.g("rev-parse", "--verify", f"refs/heads/{branch}")
            except subprocess.CalledProcessError:
                return 404, {}
            return 200, {"object": {"sha": sha}}
        if method == "POST" and path == "/git/refs":
            self.g("update-ref", body["ref"], body["sha"])
            return 201, {}
        if method == "PATCH" and path.startswith("/git/refs/heads/"):
            ref = "refs/heads/" + path.removeprefix("/git/refs/heads/")
            old = self.g("rev-parse", ref)
            ff = subprocess.run(["git", "merge-base", "--is-ancestor", old, body["sha"]], cwd=self.bare).returncode == 0
            if not ff and not body["force"]:
                return 422, {"message": "Update is not a fast forward"}
            self.g("update-ref", ref, body["sha"])
            return 200, {}
        if method == "DELETE" and path.startswith("/git/refs/heads/"):
            ref = "refs/heads/" + path.removeprefix("/git/refs/heads/")
            try:
                self.g("rev-parse", "--verify", ref)
            except subprocess.CalledProcessError:
                return 404, {}
            self.g("update-ref", "-d", ref)
            return 204, None
        return 500, {"message": f"unexpected {method} {path}"}


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    """Keep the developer's git config (signing, hooks, identity) out of the tests."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key, value in BOT_ENV.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def fake(tmp_path):
    bare = tmp_path / "target.git"
    seed = tmp_path / "seed"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=develop", str(bare))
    git(tmp_path, "init", "--quiet", "--initial-branch=develop", str(seed))
    (seed / "pom.xml").write_text("<version>1.0.0</version>\n")
    (seed / "old.txt").write_text("remove me\n")
    (seed / "docs").mkdir()
    (seed / "docs" / "readme.md").write_text("docs\n")
    git(seed, "add", "--all")
    git(seed, "commit", "--quiet", "-m", "seed", env=BOT_ENV)
    git(seed, "push", "--quiet", str(bare), "develop")

    github = FakeGitHub(bare)

    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            assert self.headers["Authorization"] == "Bearer test-token"
            status, payload = github.handle(self.command, self.path, body)
            raw = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PATCH = do_DELETE = _serve

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    github.api_url = f"http://127.0.0.1:{server.server_port}"
    yield github
    server.shutdown()


@pytest.fixture
def env(fake, tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git-remote-github-api").symlink_to(HELPER)
    values = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "url.github-api::https://.pushInsteadOf",
        "GIT_CONFIG_VALUE_0": "https://",
        "GIT_TOKEN": "test-token",
        "GITHUB_API_URL": fake.api_url,
        "GITHUB_SERVER_URL": "https://github.com",
        **BOT_ENV,
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return values


@pytest.fixture
def clone(fake, tmp_path, env):
    """A clone of the target whose origin is the GitHub URL, like jx-updatebot's."""
    work = tmp_path / "work"
    git(tmp_path, "clone", "--quiet", str(fake.bare), str(work))
    git(work, "remote", "set-url", "origin", REMOTE_URL)
    return work


def remote(fake, *args):
    return fake.g(*args)


def test_new_branch_is_recreated_through_the_api(fake, clone):
    base = git(clone, "rev-parse", "HEAD")
    (clone / "pom.xml").write_text("<version>1.2.3</version>\n")
    (clone / "old.txt").unlink()
    (clone / "run.sh").write_text("#!/bin/sh\n")
    (clone / "run.sh").chmod(0o755)
    (clone / "link").symlink_to("pom.xml")
    git(clone, "checkout", "--quiet", "-b", "pr-1")
    git(clone, "add", "--all")
    git(clone, "commit", "--quiet", "-m", "chore(deps): upgrade\n\nfrom: https://github.com/acme/source")
    local = git(clone, "rev-parse", "HEAD")

    git(clone, "push", "origin", "--force", "pr-1:pr-1")

    pushed = remote(fake, "rev-parse", "refs/heads/pr-1")
    assert pushed != local, "the commit must be recreated by the API, not pushed"
    assert remote(fake, "rev-parse", f"{pushed}^{{tree}}") == git(clone, "rev-parse", "HEAD^{tree}")
    assert remote(fake, "rev-parse", f"{pushed}^") == base
    assert remote(fake, "log", "-1", "--format=%B", pushed) == git(clone, "log", "-1", "--format=%B")
    assert remote(fake, "log", "-1", "--format=%an", pushed) == "acme-app[bot]"


def test_reused_pull_request_branch_gets_a_new_commit_on_top(fake, clone):
    git(clone, "checkout", "--quiet", "-b", "pr-2")
    (clone / "pom.xml").write_text("<version>2.0.0</version>\n")
    git(clone, "commit", "--quiet", "-am", "first")
    git(clone, "push", "origin", "--force", "pr-2:pr-2")
    first = remote(fake, "rev-parse", "refs/heads/pr-2")

    # jx-updatebot clones again and checks out the existing PR branch.
    again = clone.parent / "again"
    git(clone.parent, "clone", "--quiet", str(fake.bare), str(again))
    git(again, "remote", "set-url", "origin", REMOTE_URL)
    git(again, "checkout", "--quiet", "-b", "pr-2", "origin/pr-2")
    (again / "pom.xml").write_text("<version>2.0.1</version>\n")
    git(again, "commit", "--quiet", "-am", "second")
    git(again, "push", "origin", "--force", "pr-2:pr-2")

    second = remote(fake, "rev-parse", "refs/heads/pr-2")
    assert remote(fake, "rev-parse", f"{second}^") == first
    assert remote(fake, "show", f"{second}:pom.xml") == "<version>2.0.1</version>"


def test_empty_commit_and_commit_chain(fake, clone):
    git(clone, "checkout", "--quiet", "-b", "pr-3")
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "empty")
    (clone / "docs" / "readme.md").write_text("changed\n")
    git(clone, "commit", "--quiet", "-am", "change")
    git(clone, "push", "origin", "pr-3:pr-3")

    head = remote(fake, "rev-parse", "refs/heads/pr-3")
    assert remote(fake, "log", "--format=%s", "develop..pr-3").splitlines() == ["change", "empty"]
    assert remote(fake, "rev-parse", f"{head}^{{tree}}") == git(clone, "rev-parse", "HEAD^{tree}")


def test_non_fast_forward_without_force_is_rejected(fake, clone):
    git(clone, "checkout", "--quiet", "-b", "pr-4")
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "one")
    git(clone, "push", "origin", "pr-4:pr-4")
    git(clone, "reset", "--quiet", "--hard", "origin/develop")
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "other")
    with pytest.raises(subprocess.CalledProcessError) as err:
        git(clone, "push", "origin", "pr-4:pr-4")
    assert b"not a fast forward" in err.value.stderr


def test_merge_commits_are_refused(fake, clone):
    git(clone, "checkout", "--quiet", "-b", "side")
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "side")
    git(clone, "checkout", "--quiet", "develop")
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "main")
    git(clone, "merge", "--quiet", "--no-edit", "side")
    with pytest.raises(subprocess.CalledProcessError) as err:
        git(clone, "push", "origin", "develop:refs/heads/merged")
    assert b"only linear history" in err.value.stderr


def test_tags_are_refused_and_branches_can_be_deleted(fake, clone):
    git(clone, "tag", "v1")
    with pytest.raises(subprocess.CalledProcessError) as err:
        git(clone, "push", "origin", "refs/tags/v1:refs/tags/v1")
    assert b"only branches" in err.value.stderr

    git(clone, "push", "origin", "develop:refs/heads/doomed")
    git(clone, "push", "origin", ":refs/heads/doomed")
    with pytest.raises(subprocess.CalledProcessError):
        remote(fake, "rev-parse", "--verify", "refs/heads/doomed")


def run_helper(fake, clone, monkeypatch, lines, url=REMOTE_URL):
    """Run the helper in-process (for coverage) from the clone directory."""
    monkeypatch.chdir(clone)
    monkeypatch.setattr(helper.sys, "stdin", io.StringIO("".join(f"{line}\n" for line in lines)))
    out = io.StringIO()
    monkeypatch.setattr(helper.sys, "stdout", out)
    helper.main(["git-remote-github-api", "origin", url])
    return out.getvalue()


def test_protocol_in_process(fake, clone, monkeypatch, capsys):
    (clone / "pom.xml").write_text("<version>9</version>\n")
    git(clone, "commit", "--quiet", "-am", "bump")
    out = run_helper(fake, clone, monkeypatch, ["capabilities", "list for-push", "push +HEAD:refs/heads/pr-5", ""])
    assert out == "push\n\n\nok refs/heads/pr-5\n\n"
    assert "created verified commit" in capsys.readouterr().err


def test_unverified_commit_fails_before_the_ref_moves(fake, clone, monkeypatch):
    (clone / "pom.xml").write_text("<version>10</version>\n")
    git(clone, "commit", "--quiet", "-am", "bump")
    fake.verified = False
    out = run_helper(fake, clone, monkeypatch, ["push +HEAD:refs/heads/pr-6", ""])
    assert out.startswith("error refs/heads/pr-6 GitHub did not verify commit")
    assert "(unsigned)" in out
    assert not any(method in ("POST", "PATCH") and "/git/refs" in path for method, path, _ in fake.calls)
    with pytest.raises(subprocess.CalledProcessError):
        remote(fake, "rev-parse", "--verify", "refs/heads/pr-6")


def test_end_of_input_without_pushes(fake, clone, monkeypatch):
    assert run_helper(fake, clone, monkeypatch, ["capabilities", ""]) == "push\n\n"


def test_unknown_command(fake, clone, monkeypatch):
    with pytest.raises(SystemExit, match="unsupported command"):
        run_helper(fake, clone, monkeypatch, ["fetch abc refs/heads/x"])


def test_usage(monkeypatch):
    with pytest.raises(SystemExit, match="usage"):
        helper.main(["git-remote-github-api"])


def test_missing_token_and_wrong_host_are_reported(fake, clone, monkeypatch):
    monkeypatch.delenv("GIT_TOKEN")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    out = run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/x", ""])
    assert out == "error refs/heads/x GIT_TOKEN is not set\n\n"
    monkeypatch.setenv("GIT_TOKEN", "test-token")
    out = run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/x", ""], url="https://gitlab.com/a/b")
    assert out == "error refs/heads/x only pushes to github.com over https are supported\n\n"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/acme/target.git", "acme/target"),
        ("https://x-access-token:secret@github.com/acme/target", "acme/target"),
        ("https://github.com/acme/target/", "acme/target"),
    ],
)
def test_parse_repo(url, expected):
    assert helper.parse_repo(url, "https://github.com") == expected


@pytest.mark.parametrize("url", ["http://github.com/a/b", "https://example.com/a/b", "https://github.com/a"])
def test_parse_repo_rejects(url):
    with pytest.raises(helper.PushError):
        helper.parse_repo(url, "https://github.com")


def test_mismatched_blob_or_tree_is_refused(fake, clone, monkeypatch):
    (clone / "pom.xml").write_text("<version>7</version>\n")
    git(clone, "commit", "--quiet", "-am", "bump")
    fake.blob_override = "f" * 40
    out = run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/x", ""])
    assert out.startswith("error refs/heads/x GitHub stored pom.xml as blob")
    fake.blob_override = None
    fake.tree_override = "e" * 40
    out = run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/x", ""])
    assert out.startswith("error refs/heads/x GitHub built tree")


def test_submodule_entries(fake, clone, monkeypatch):
    sub_sha = "a" * 40
    git(clone, "update-index", "--add", "--cacheinfo", f"160000,{sub_sha},vendor/lib")
    git(clone, "commit", "--quiet", "-m", "add submodule")
    gh = helper.GitHub(fake.api_url, "test-token", "acme/target")
    monkeypatch.chdir(clone)
    entries = helper.tree_entries(gh, "HEAD^", "HEAD")
    assert entries == [{"path": "vendor/lib", "mode": "160000", "type": "commit", "sha": sub_sha}]
    git(clone, "rm", "--quiet", "--cached", "vendor/lib")
    git(clone, "commit", "--quiet", "-m", "drop submodule")
    entries = helper.tree_entries(gh, "HEAD^", "HEAD")
    assert entries == [{"path": "vendor/lib", "mode": "160000", "type": "commit", "sha": None}]


def test_too_many_commits(fake, clone, monkeypatch):
    monkeypatch.setattr(helper, "MAX_COMMITS", 2)
    for i in range(3):
        git(clone, "commit", "--quiet", "--allow-empty", "-m", f"c{i}")
    out = run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/x", ""])
    assert out == "error refs/heads/x more than 2 commits to push; refusing\n\n"


def test_retries_server_errors_then_fails(fake, monkeypatch):
    monkeypatch.setattr(helper.time, "sleep", lambda _: None)
    gh = helper.GitHub(fake.api_url, "test-token", "acme/target")
    fake.fail[("POST", r"/git/blobs$")] = [503]
    assert len(gh.create_blob(b"x")) == 40
    fake.fail[("POST", r"/git/blobs$")] = [502, 502, 502]
    with pytest.raises(helper.PushError, match="HTTP 502"):
        gh.create_blob(b"x")


def test_require_reports_404(fake):
    gh = helper.GitHub(fake.api_url, "test-token", "acme/target")
    fake.fail[("POST", r"/git/blobs$")] = [404]
    with pytest.raises(helper.PushError, match="returned 404"):
        gh.create_blob(b"x")


def test_empty_response_body(fake):
    gh = helper.GitHub(fake.api_url, "test-token", "acme/target")
    git(fake.bare, "update-ref", "refs/heads/tmp", "develop")
    assert gh.request("DELETE", "/git/refs/heads/tmp") == {}


def test_network_errors_propagate(monkeypatch):
    gh = helper.GitHub("http://127.0.0.1:9", "t", "a/b", retries=1)
    with pytest.raises(urllib.error.URLError):
        gh.request("GET", "/git/commits/abc")


def test_update_delete_and_refusals_in_process(fake, clone, monkeypatch):
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "one")
    assert run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/y", ""]) == "ok refs/heads/y\n\n"
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "two")
    lines = ["push +HEAD:refs/heads/y", "push HEAD:refs/tags/t", "push :refs/heads/y", ""]
    out = run_helper(fake, clone, monkeypatch, lines)
    assert out == "ok refs/heads/y\nerror refs/tags/t only branches can be pushed\nok refs/heads/y\n\n"
    with pytest.raises(subprocess.CalledProcessError):
        remote(fake, "rev-parse", "--verify", "refs/heads/y")
    git(clone, "checkout", "--quiet", "-b", "side", "HEAD~1")
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "side")
    git(clone, "checkout", "--quiet", "-")
    git(clone, "merge", "--quiet", "--no-edit", "side")
    out = run_helper(fake, clone, monkeypatch, ["push HEAD:refs/heads/z", ""])
    assert "only linear history can be pushed" in out
