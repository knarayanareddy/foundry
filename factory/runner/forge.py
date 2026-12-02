"""Forge adapters — everything visible on the Git provider (issues, labels, PRs, CI, reviews).

Two implementations:
- `StubForge`: in-memory, scripted; powers tests and `--simulate` runs. No network.
- `GhForge`:   real GitHub via the `gh` CLI. Issue/label/PR/CI operations are complete;
  Qodo review parsing (`qodo.py`) is fixture-tested and fails loud on unknown shapes.

NOTE: there is deliberately NO merge method on this interface. The runner can
open PRs and comment; merging is a human act enforced server-side (branch
rulesets). See docs/factory/governance.md.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol


class ForgeIntegrationError(RuntimeError):
    """A real-forge operation is not wired yet (staged build honesty)."""


@dataclass
class Finding:
    id: int
    severity: str  # High | Medium | Low
    ftype: str  # Bug | Rule violation | Requirement gap
    title: str
    body: str = ""
    disposition: str | None = None  # fixed | disputed | needs-info | None
    #: Inline code the reviewer proposed. Populated only when the review actually
    #: carried it (R8): the strongest single predictor that a finding is
    #: resolvable, and the reason `resolve-findings.md` triages it first.
    suggested_code: str = ""


@dataclass
class Review:
    sha: str
    status: str  # completed | skipped | pending | timeout | failed
    findings: list[Finding] = field(default_factory=list)
    notes: str = ""  # parse notes / failure detail for the escalation message


@dataclass
class Ticket:
    number: int
    title: str
    body: str
    author: str
    labels: list[str] = field(default_factory=list)
    state: str = "OPEN"
    updated_epoch: float = 0.0  # last forge activity (sweep staleness)


@dataclass
class PullRequest:
    number: int
    branch: str
    title: str
    body: str
    head_sha: str
    state: str = "OPEN"


class Forge(Protocol):
    def list_ready_tickets(self) -> list[Ticket]: ...
    def list_tickets_with_label(self, label: str) -> list[Ticket]: ...
    def get_ticket(self, number: int) -> Ticket | None: ...
    def set_labels(self, number: int, add: list[str], remove: list[str]) -> None: ...
    def comment(self, number: int, body: str) -> None: ...
    def head_sha(self, ref: str) -> str: ...
    def create_pr(self, branch: str, title: str, body: str, head_sha: str) -> PullRequest: ...
    def ci_status(self, pr_number: int) -> str: ...  # green | red | pending
    def review_for(self, pr_number: int, sha: str) -> Review | None: ...


# --------------------------------------------------------------------------
# StubForge — deterministic, scripted, offline
# --------------------------------------------------------------------------
class StubForge:
    """In-memory forge. Script scenarios via the seed/script helpers."""

    def __init__(self) -> None:
        self.tickets: dict[int, Ticket] = {}
        self.prs: dict[int, PullRequest] = {}
        self.comments: dict[int, list[str]] = {}
        self.labels_log: list[tuple[int, str, str]] = []  # (ticket, +label, -label)
        self._ci: dict[str, str] = {}  # branch -> status
        self._reviews: dict[str, list[Review]] = {}  # branch -> queued reviews (FIFO)
        self._heads: dict[str, str] = {"main": "sha-main-0"}
        self._next_pr = 100
        self._pr_lock = threading.Lock()  # R-025: atomic PR numbering under fan-out
        self.merge_attempts = 0  # trips any attempt to add merge behavior
        # Hook flag: when True, queued reviews model "the next review event"
        # and apply to whatever head is under test (fix rounds advance the
        # head; strict sha-matching stays the default for stale-review tests).
        self.rekey_reviews = False

    # -- seeding helpers (tests/simulate) --
    def seed_ticket(self, number: int, author: str, title: str, body: str,
                    labels: list[str] | None = None,
                    updated_epoch: float | None = None) -> Ticket:
        t = Ticket(number=number, title=title, body=body, author=author,
                   labels=list(labels or []),
                   updated_epoch=updated_epoch if updated_epoch is not None else time.time())
        self.tickets[number] = t
        self.comments[number] = []
        return t

    def script_ci(self, branch: str, status: str) -> None:
        self._ci[branch] = status

    def script_reviews(self, branch: str, reviews: list[Review]) -> None:
        self._reviews[branch] = list(reviews)

    def set_head(self, ref: str, sha: str) -> None:
        self._heads[ref] = sha

    # -- Forge interface --
    def list_ready_tickets(self) -> list[Ticket]:
        return sorted(
            (t for t in self.tickets.values()
             if "ready-for-agent" in t.labels and t.state == "OPEN"),
            key=lambda t: t.number,
        )

    def list_tickets_with_label(self, label: str) -> list[Ticket]:
        return sorted(
            (t for t in self.tickets.values() if label in t.labels and t.state == "OPEN"),
            key=lambda t: t.number,
        )

    def get_ticket(self, number: int) -> Ticket | None:
        return self.tickets.get(number)

    def set_labels(self, number: int, add: list[str], remove: list[str]) -> None:
        t = self.tickets.get(number)
        if t is None:
            raise KeyError(f"ticket #{number} not found")
        for label in remove:
            if label in t.labels:
                t.labels.remove(label)
        for label in add:
            if label not in t.labels:
                t.labels.append(label)
        self.labels_log.append((number, ",".join(add), ",".join(remove)))

    def comment(self, number: int, body: str) -> None:
        self.comments.setdefault(number, []).append(body)

    def head_sha(self, ref: str) -> str:
        if ref not in self._heads:
            raise KeyError(f"ref {ref} not found")
        return self._heads[ref]

    def create_pr(self, branch: str, title: str, body: str, head_sha: str) -> PullRequest:
        # R-025 (plan G3a): fan-out runs share one forge from several threads;
        # the PR counter is a read-modify-write, so it is atomic. The rest of
        # StubForge is dict/list appends — GIL-atomic, and the real forge is
        # an HTTP API with its own serialisation.
        with self._pr_lock:
            pr = PullRequest(number=self._next_pr, branch=branch, title=title,
                             body=body, head_sha=head_sha)
            self._next_pr += 1
            self.prs[pr.number] = pr
        return pr

    def ci_status(self, pr_number: int) -> str:
        pr = self.prs[pr_number]
        return self._ci.get(pr.branch, "green")

    def review_for(self, pr_number: int, sha: str) -> Review | None:
        pr = self.prs[pr_number]
        queue = self._reviews.get(pr.branch, [])
        if not queue:
            return None
        review = queue.pop(0)
        if self.rekey_reviews:
            # Each push triggers a fresh review of the *current* head, so the
            # queued review models that event rather than a stale artifact.
            return Review(sha=sha, status=review.status, findings=review.findings)
        # A review is only usable if it covers the head under test.
        if review.sha != sha:
            return Review(sha=sha, status="pending", findings=[])
        return review

    # -- safety tripwire --
    def merge_pr(self, *args, **kwargs):  # pragma: no cover - must never be called
        self.merge_attempts += 1
        raise AssertionError("runner must never merge PRs")


# --------------------------------------------------------------------------
# CI verdicts
# --------------------------------------------------------------------------
#: Conclusions/states that mean the check did not pass, grouped so an unknown
#: value can never be read as green (F8 in the 2026-12-01 review: CANCELLED used
#: to fall through to "green", so an aborted run could open the gate).
CI_RED = frozenset({"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED",
                    "ACTION_REQUIRED", "STARTUP_FAILURE", "FAILED"})
CI_PENDING = frozenset({"PENDING", "IN_PROGRESS", "QUEUED", "WAITING",
                        "REQUESTED", "EXPECTED", "STALE", ""})
CI_GREEN = frozenset({"SUCCESS", "PASSED", "NEUTRAL", "SKIPPED", "COMPLETED"})


def classify_ci_checks(checks: list[dict]) -> str:
    """Reduce a `statusCheckRollup` payload to `green | red | pending`.

    Fails closed: an empty rollup and any unrecognized conclusion are `pending`,
    which escalates to a human rather than claiming a pass.
    """
    if not checks:
        return "pending"  # nothing reported yet is not a pass
    verdicts: set[str] = set()
    for check in checks:
        if not isinstance(check, dict):
            return "pending"
        conclusion = check.get("conclusion")
        if conclusion:
            verdicts.add(str(conclusion).upper())
            continue
        state = check.get("state") or check.get("status") or ""
        verdicts.add(str(state).upper())
    if verdicts & CI_RED:
        return "red"
    if verdicts & CI_PENDING:
        return "pending"
    if verdicts <= CI_GREEN:
        return "green"
    return "pending"  # unrecognized conclusion — never assume it passed


# --------------------------------------------------------------------------
# GhForge — real GitHub via `gh` CLI
# --------------------------------------------------------------------------
class GhForge:
    """Real GitHub operations. Requires an authenticated `gh` and repo access.

    Qodo review parsing (`qodo.py`) is fixture-tested and fails loud on
    unknown shapes — it is verified against the live review format on the
    first real connection; until then a parse mismatch escalates, never guesses.
    """

    def __init__(self, repo: str) -> None:
        self.repo = repo
        if shutil.which("gh") is None:
            raise ForgeIntegrationError("`gh` CLI not found — install it or run --simulate")

    def _gh(self, *args: str, stdin: str | None = None) -> str:
        proc = subprocess.run(
            ["gh", *args], capture_output=True, text=True, input=stdin, timeout=120
        )
        if proc.returncode != 0:
            raise RuntimeError(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()[:400]}")
        return proc.stdout

    def list_ready_tickets(self) -> list[Ticket]:
        out = self._gh(
            "issue", "list", "--repo", self.repo, "--label", "ready-for-agent",
            "--state", "open", "--limit", "50",
            "--json", "number,title,body,author,labels,state,updatedAt",
        )
        rows = json.loads(out or "[]")
        return [self._ticket(r) for r in rows]

    def list_tickets_with_label(self, label: str) -> list[Ticket]:
        out = self._gh(
            "issue", "list", "--repo", self.repo, "--label", label,
            "--state", "open", "--limit", "50",
            "--json", "number,title,body,author,labels,state,updatedAt",
        )
        rows = json.loads(out or "[]")
        return [self._ticket(r) for r in rows]

    @staticmethod
    def _ticket(r: dict) -> Ticket:
        updated = 0.0
        raw = r.get("updatedAt") or ""
        if raw:
            try:
                from datetime import datetime
                updated = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            except ValueError:
                updated = 0.0
        return Ticket(
            number=r["number"], title=r["title"], body=r.get("body") or "",
            author=(r.get("author") or {}).get("login", ""),
            labels=[l["name"] for l in r.get("labels", [])], state=r.get("state", "OPEN"),
            updated_epoch=updated,
        )

    def get_ticket(self, number: int) -> Ticket | None:
        out = self._gh(
            "issue", "view", str(number), "--repo", self.repo,
            "--json", "number,title,body,author,labels,state,updatedAt",
        )
        return self._ticket(json.loads(out))

    def set_labels(self, number: int, add: list[str], remove: list[str]) -> None:
        args = ["issue", "edit", str(number), "--repo", self.repo]
        if add:
            args += ["--add-label", ",".join(add)]
        if remove:
            args += ["--remove-label", ",".join(remove)]
        self._gh(*args)

    def comment(self, number: int, body: str) -> None:
        self._gh("issue", "comment", str(number), "--repo", self.repo, "--body-file", "-",
                 stdin=body)

    def head_sha(self, ref: str) -> str:
        out = self._gh("api", f"repos/{self.repo}/commits/{ref}", "--jq", ".sha")
        return out.strip()

    def create_pr(self, branch: str, title: str, body: str, head_sha: str) -> PullRequest:
        out = self._gh(
            "pr", "create", "--repo", self.repo, "--head", branch,
            "--title", title, "--body-file", "-", stdin=body,
        )
        url = out.strip().split("/")[-1]
        return PullRequest(number=int(url), branch=branch, title=title, body=body,
                           head_sha=head_sha)

    def ci_status(self, pr_number: int) -> str:
        out = self._gh(
            "pr", "view", str(pr_number), "--repo", self.repo,
            "--json", "statusCheckRollup", "--jq", ".statusCheckRollup",
        )
        try:
            checks = json.loads(out or "[]")
        except json.JSONDecodeError:
            return "pending"
        if not isinstance(checks, list):
            return "pending"
        return classify_ci_checks(checks)

    def _api_json(self, path: str) -> list:
        return json.loads(self._gh("api", path) or "[]")

    def review_for(self, pr_number: int, sha: str) -> Review | None:
        """Review evidence from all three places bots publish it.

        `/reviews` and `/comments` are where Qodo works; `issues/{n}/comments`
        is where Codex and CodeRabbit put theirs (see `reviews.py`). Any payload
        that cannot be read makes the review `failed` — an unread payload must
        never be mistaken for a clean one.
        """
        from .reviews import review_for_head
        try:
            reviews = self._api_json(f"repos/{self.repo}/pulls/{pr_number}/reviews")
            inline = self._api_json(f"repos/{self.repo}/pulls/{pr_number}/comments")
            issue_comments = self._api_json(f"repos/{self.repo}/issues/{pr_number}/comments")
        except (RuntimeError, json.JSONDecodeError) as exc:
            return Review(sha=sha, status="failed",
                          notes=(f"could not read the review payloads ({exc}); "
                                 f"an unread review is not a clean review"))
        return review_for_head(reviews, inline, issue_comments, sha)
