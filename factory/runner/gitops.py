"""Git adapters — the runner owns ALL git writes; the agent only commits.

Safety invariants enforced here (and unit-tested):
- `push` refuses protected refs (main/master) and any branch outside the
  runner's computed prefix (`agent/issue-`).
- No force-push path exists.
- `RealGit` never rewrites history; `SimGit` mirrors the same rules in memory.
- `PushLock` serialises push+PR across concurrent runs (R-025/G3a): two
  parallel fan-out runs never push simultaneously; a stale lock (a runner
  that died holding it) is detected and taken over, the same discipline as
  the runner lock.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from typing import Protocol

PROTECTED_REFS = {"main", "master", "HEAD"}
BRANCH_RE = re.compile(r"^agent/issue-\d+-[a-z0-9\-]+$")

#: Default staleness horizon for the push lock, in seconds. A holder that
#: is younger than this blocks; older means the holder died — take over.
PUSH_LOCK_STALE_SEC = 3600.0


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


class PushLock:
    """Repo-level lock around `git push` + PR creation (R-025/G3a).

    Two layers, two failure modes:

    - an in-process `threading.Lock` serialises the threads of ONE fan-out
      sweep — the common case, and the one the offline tests exercise;
    - a lock FILE (derived from the evidence dir, so it spans the worktrees
      of one repo) serialises processes and detects the dead: a holder
      younger than `stale_after_sec` blocks, an older one is taken over —
      the same stale-detection discipline as the runner lock, and the same
      honesty: a lock that cannot be taken is a push that is refused, named
      in the run log, never a silent double-push.

    `acquire` returns an opaque token; `release(token)` drops the lock ONLY
    for its holder (the token matches the file, so a thread can never
    release another thread's lock — same pid, different owner).
    """

    def __init__(self, path: str, stale_after_sec: float = PUSH_LOCK_STALE_SEC,
                 now=None) -> None:
        self.path = path
        self.stale_after_sec = stale_after_sec
        self._now = now or time.time
        self._mem = threading.Lock()  # threads of one process

    def _holder(self) -> dict | None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                holder = json.load(fh)
            return holder if isinstance(holder, dict) else None
        except (OSError, json.JSONDecodeError, ValueError):
            return None  # missing or corrupt -> nobody holds it

    def is_fresh(self) -> bool:
        holder = self._holder()
        if holder is None:
            return False
        try:
            age = self._now() - float(holder.get("started_epoch", 0))
        except (TypeError, ValueError):
            return False
        return 0 <= age < self.stale_after_sec

    def acquire(self, run_id: str = "", timeout: float = 30.0,
                poll: float = 0.05) -> str | None:
        """Take the lock; returns the release token, or None on timeout."""
        if not self._mem.acquire(timeout=timeout):
            return None  # a thread of this process held it past the timeout
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        deadline = self._now() + timeout
        while True:
            holder = self._holder()
            if holder is None or not self.is_fresh():
                token = uuid.uuid4().hex
                with open(self.path, "w", encoding="utf-8") as fh:
                    json.dump({"run_id": run_id, "pid": os.getpid(),
                               "token": token, "started_epoch": self._now()},
                              fh)
                return token
            if self._now() >= deadline:
                self._mem.release()
                return None
            time.sleep(min(poll, max(0.0, deadline - self._now())))

    def release(self, token: str | None) -> None:
        """Drop the lock — but only the one this token took. Never deletes a
        lock held by someone else (no token match, no delete)."""
        if token is None:
            return
        holder = self._holder()
        if holder is not None and holder.get("token") == token:
            try:
                os.remove(self.path)
            except OSError:
                pass
        try:
            self._mem.release()
        except RuntimeError:  # not held here -> nothing to release
            pass


class SimGit:
    """In-memory git for tests and simulation runs."""

    def __init__(self) -> None:
        self.refs: dict[str, str] = {"main": "sha-main-0"}
        self.branch_files: dict[str, set[str]] = {}
        self.commits: list[tuple[str, str, str]] = []  # (branch, sha, message)
        self.pushes: list[str] = []
        self.current_branch: str | None = None
        self.worktrees: list[tuple[str, str | None]] = []
        self._counter = 0
        # R-025: fan-out runs share one SimGit from several threads; the sha
        # counter is a read-modify-write, so it is atomic.
        self._lock = threading.Lock()

    def _next_sha(self) -> str:
        with self._lock:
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

    # -- fan-out seams (R-025/G3a): the in-memory model has no directories,
    # so worktrees are recorded, not created — the duck-typed fan-out path
    # treats both adapters alike.
    def worktree_add(self, path: str, base: str = "main",
                     new_branch: str | None = None) -> str:
        self.worktrees.append((path, new_branch))
        return path

    def worktree_remove(self, path: str) -> None:
        self.worktrees = [(p, b) for p, b in self.worktrees if p != path]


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

    def diff(self, base_sha: str, ref: str = "HEAD") -> str:
        """Unified diff base..ref — the R-019 scan gate's input. Adapters
        without it degrade to a NAMED skip event in the runner, never a
        silent pass (R-019)."""
        return self._git("diff", f"{base_sha}..{ref}")

    def push(self, branch: str) -> str:
        check_push_target(branch)
        self._git("push", self.remote, branch)  # plain push; no --force anywhere
        return self.head(branch)

    # -- fan-out seams (R-025/G3a): one git worktree per concurrent run, so
    # N tickets build in N directories off ONE repo — the branch is created
    # by the runner's normal path inside the worktree, and `git push` from
    # any worktree updates the shared repo.
    def worktree_add(self, path: str, base: str = "main",
                     new_branch: str | None = None) -> str:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        args = ["worktree", "add"]
        if new_branch:
            args += ["-b", new_branch]
        args += [path, base]
        self._git(*args)
        return path

    def worktree_remove(self, path: str) -> None:
        self._git("worktree", "remove", "--force", path)
