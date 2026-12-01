"""Git adapters — the runner owns ALL git writes; the agent only commits.

Safety invariants enforced here (and unit-tested):
- `push` refuses protected refs (main/master) and any branch outside the
  runner's computed prefix (`agent/issue-`).
- No force-push path exists.
- `RealGit` never rewrites history; `SimGit` mirrors the same rules in memory.
"""
from __future__ import annotations

import re
import subprocess
from typing import Protocol

PROTECTED_REFS = {"main", "master", "HEAD"}
BRANCH_RE = re.compile(r"^agent/issue-\d+-[a-z0-9\-]+$")


class GitError(RuntimeError):
    pass


class GitOps(Protocol):
    def head(self, ref: str) -> str: ...
    def create_branch(self, name: str, from_ref: str) -> None: ...
    def commit_all(self, message: str) -> str: ...
    def changed_files(self, base_sha: str) -> list[str]: ...
    def push(self, branch: str) -> str: ...


def check_push_target(branch: str, allowed_prefix: str = "agent/issue-") -> None:
    """The single push-safety rule, shared by both adapters."""
    if branch in PROTECTED_REFS:
        raise GitError(f"refusing to push protected ref {branch!r}")
    if not branch.startswith(allowed_prefix) or not BRANCH_RE.match(branch):
        raise GitError(f"refusing to push branch {branch!r} outside {allowed_prefix}<issue>-<slug>")


def branch_name(issue_number: int, title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "work"
    return f"agent/issue-{issue_number}-{slug}"


class SimGit:
    """In-memory git for tests and simulation runs."""

    def __init__(self) -> None:
        self.refs: dict[str, str] = {"main": "sha-main-0"}
        self.branch_files: dict[str, set[str]] = {}
        self.commits: list[tuple[str, str, str]] = []  # (branch, sha, message)
        self.pushes: list[str] = []
        self.current_branch: str | None = None
        self._counter = 0

    def _next_sha(self) -> str:
        self._counter += 1
        return f"sha-{self._counter}"

    def head(self, ref: str) -> str:
        if ref not in self.refs:
            raise GitError(f"unknown ref {ref!r}")
        return self.refs[ref]

    def create_branch(self, name: str, from_ref: str) -> None:
        if name in self.refs:
            raise GitError(f"branch {name!r} already exists")
        self.refs[name] = self.refs[from_ref]
        self.branch_files[name] = set()

    def commit_all(self, message: str) -> str:
        if self.current_branch is None:
            raise GitError("no branch checked out")
        sha = self._next_sha()
        self.refs[self.current_branch] = sha
        self.commits.append((self.current_branch, sha, message))
        return sha

    def record_agent_commit(self, branch: str, files: list[str], message: str) -> str:
        """Materialize an agent-created commit (simulation only).

        In the real flow the agent commits in the worktree itself and
        RealGit has no such method — there the runner only *verifies* that
        the head moved. The stub agent has no git access, so the runner calls
        this to model the agent's commit; the head-move verification then
        applies uniformly to both paths."""
        if branch not in self.refs:
            raise GitError(f"unknown branch {branch!r}")
        sha = self._next_sha()
        self.refs[branch] = sha
        self.branch_files.setdefault(branch, set()).update(files)
        self.commits.append((branch, sha, message))
        return sha

    def changed_files(self, base_sha: str) -> list[str]:
        if self.current_branch is None:
            return []
        # base comparison is modeled by the caller (the stub agent reports files);
        # SimGit records what was touched via touch()
        return sorted(self.branch_files.get(self.current_branch, set()))

    def touch(self, branch: str, files: list[str]) -> None:
        self.branch_files.setdefault(branch, set()).update(files)

    def checkout(self, branch: str) -> None:
        if branch not in self.refs:
            raise GitError(f"unknown branch {branch!r}")
        self.current_branch = branch

    def push(self, branch: str) -> str:
        check_push_target(branch)
        if branch not in self.refs:
            raise GitError(f"cannot push unknown branch {branch!r}")
        self.pushes.append(branch)
        return self.refs[branch]


class RealGit:
    """Subprocess git in a real checkout. Pushes go to `origin` only."""

    def __init__(self, repo_dir: str, remote: str = "origin") -> None:
        self.repo_dir = repo_dir
        self.remote = remote
        self.current_branch: str | None = None

    def _git(self, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", self.repo_dir, *args],
            capture_output=True, text=True, timeout=300,
        )
        if proc.returncode != 0:
            raise GitError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip()[:300]}")
        return proc.stdout.strip()

    def head(self, ref: str) -> str:
        return self._git("rev-parse", f"{ref}^{commit}" if ref.endswith("^commit") else ref)

    def create_branch(self, name: str, from_ref: str) -> None:
        check_push_target(name) if name.startswith("agent/") else None
        self._git("branch", name, from_ref)

    def commit_all(self, message: str) -> str:
        self._git("add", "-A")
        self._git("commit", "-m", message)
        return self._git("rev-parse", "HEAD")

    def changed_files(self, base_sha: str) -> list[str]:
        out = self._git("diff", "--name-only", base_sha, "HEAD")
        return [line for line in out.splitlines() if line]

    def checkout(self, branch: str) -> None:
        self._git("checkout", branch)
        self.current_branch = branch

    def push(self, branch: str) -> str:
        check_push_target(branch)
        self._git("push", self.remote, branch)  # plain push; no --force anywhere
        return self.head(branch)
