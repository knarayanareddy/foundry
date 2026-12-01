"""Review adapters — normalise the bots that actually review a repo.

Live evidence (knarayanareddy/foundry, PRs #1/#5, 2026-12-01):

- **Qodo** publishes PR *reviews* plus *inline comments* — `qodo.py` owns those
  shapes, and they are the ones the fixtures cover.
- **OpenAI Codex** (`chatgpt-codex-connector[bot]`) publishes a single **issue
  comment** whose state is machine-readable::

      <!-- codex-review-state:v1 {"code_review":{"commit_sha":"...",
           "has_any_findings":false,"has_unresolved_findings":false,
           "status":"completed"},"security_review":{...}} -->

- **CodeRabbit** publishes an issue comment that, on a repo with fewer than ten
  stars, is a *skip notice* ("This repository does not receive automatic
  reviews"). A skip is not a pass — mapping it to `completed` would open the gate
  on code nobody reviewed.
- **Devin** publishes a check run only: there are no findings to read, so it
  contributes no verdict.

The lesson is that review evidence lives in three places, not one. Reading only
`/pulls/{n}/reviews` (the Qodo assumption) finds *nothing* on this repo, so every
run would escalate forever with "no completed review".

Priority when several bots have something to say: Qodo → Codex → CodeRabbit.
The first adapter with a verdict for the head wins, and the note records which.
"""
from __future__ import annotations

import json
import re

from .forge import Review
from .qodo import review_from_gh as qodo_review_from_gh

#: Recognised review bots, by login substring (case-insensitive).
REVIEW_BOTS: tuple[tuple[str, re.Pattern], ...] = (
    ("qodo", re.compile(r"qodo", re.IGNORECASE)),
    ("codex", re.compile(r"codex", re.IGNORECASE)),
    ("coderabbit", re.compile(r"coderabbit", re.IGNORECASE)),
    ("devin", re.compile(r"devin", re.IGNORECASE)),
)

_CODEX_STATE = re.compile(r"<!--\s*codex-review-state:v1\s*(\{.*?\})\s*-->", re.DOTALL)

#: CodeRabbit's "I am not reviewing this" notice, in its own words.
_CODERABBIT_SKIP = re.compile(
    r"does not receive automatic reviews|skip review by coderabbit", re.IGNORECASE
)

_PENDING_STATES = frozenset({"running", "pending", "queued", "in_progress", "requested"})


def _login(item: dict) -> str:
    user = item.get("user")
    return user.get("login", "") if isinstance(user, dict) else ""


def reviewer_name(login: str) -> str | None:
    """Which known review bot `login` is, or None."""
    for name, pattern in REVIEW_BOTS:
        if pattern.search(login or ""):
            return name
    return None


def parse_codex_state(body: str) -> dict | None:
    """The JSON state Codex embeds in an HTML comment, or None."""
    match = _CODEX_STATE.search(body or "")
    if not match:
        return None
    try:
        state = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return state if isinstance(state, dict) else None


def _same_commit(a: str, b: str) -> bool:
    if not a or not b:
        return True  # nothing to contradict: treat as covering the head
    return a == b or a.startswith(b) or b.startswith(a)


def _codex_review(issue_comments: list[dict], head_sha: str) -> Review | None:
    """Codex's verdict, from its state comment on the head commit."""
    for comment in reversed(issue_comments):
        if reviewer_name(_login(comment)) != "codex":
            continue
        state = parse_codex_state(comment.get("body") or "")
        if not state:
            continue
        code = state.get("code_review") or {}
        sha = str(code.get("commit_sha") or "")
        if not _same_commit(sha, head_sha):
            continue  # this state describes an older head
        status = str(code.get("status") or "").lower()
        if status in _PENDING_STATES:
            return Review(sha=sha or head_sha, status="pending",
                          notes="Codex review still running")
        any_findings = code.get("has_any_findings")
        unresolved = code.get("has_unresolved_findings")
        if any_findings is False and unresolved in (False, None):
            return Review(sha=sha or head_sha, status="completed", findings=[],
                          notes="Codex: completed, no findings reported")
        if any_findings is True or unresolved is True:
            # Loud, never clean: we know there are findings but this adapter
            # cannot enumerate them. A human reads the thread.
            return Review(sha=sha or head_sha, status="failed",
                          notes=("Codex reports findings on this head but this adapter "
                                 "cannot enumerate them yet — read the PR thread "
                                 "(add the shape as a fixture in test_reviews.py)"))
        return Review(sha=sha or head_sha, status="failed",
                      notes=(f"Codex finished (status={status or 'unknown'}) without "
                             f"reporting has_any_findings — not treated as clean"))
    return None


def _coderabbit_review(issue_comments: list[dict], head_sha: str) -> Review | None:
    """CodeRabbit's verdict: usually a skip notice, which is never a pass."""
    for comment in reversed(issue_comments):
        if reviewer_name(_login(comment)) != "coderabbit":
            continue
        body = comment.get("body") or ""
        if _CODERABBIT_SKIP.search(body):
            return Review(sha=head_sha, status="skipped",
                          notes=("CodeRabbit is not reviewing this repository (skip "
                                 "notice: e.g. fewer than 10 stars) — a skip is not a pass"))
        return Review(sha=head_sha, status="failed",
                      notes=("CodeRabbit posted a review body this adapter cannot parse yet "
                             "— add the shape as a fixture in test_reviews.py"))
    return None


def review_for_head(reviews: list[dict], inline_comments: list[dict],
                    issue_comments: list[dict], head_sha: str) -> Review | None:
    """First verdict for `head_sha` across the adapters, in priority order."""
    qodo = qodo_review_from_gh(reviews, head_sha, inline_comments)
    if qodo is not None:
        return qodo
    codex = _codex_review(list(issue_comments or []), head_sha)
    if codex is not None:
        return codex
    return _coderabbit_review(list(issue_comments or []), head_sha)
