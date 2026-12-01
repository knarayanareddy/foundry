"""Qodo review parsing — turn a Qodo PR review into `Review`/`Finding` objects.

Design rule (never guess): a review that exists but cannot be parsed is
reported `failed`, which the runner escalates to a human. An *empty* review
body (approve-without-comments) is `completed` with no findings. We do not
invent findings, and we do not treat a parse failure as clean.

Severity mapping: Qodo's Critical maps to our High (both block the gate).
The gate only knows High | Medium | Low.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .forge import Finding, Review

QODO_REVIEWER_RE = re.compile(r"qodo", re.IGNORECASE)

SEVERITY_MAP = {
    "critical": "High",
    "high": "High",
    "major": "Medium",
    "medium": "Medium",
    "minor": "Low",
    "low": "Low",
    "p0": "High",
    "p1": "High",
    "p2": "Medium",
    "p3": "Low",
}

# Qodo markdown shapes we recognize (extend deliberately, with a fixture):
#   #### 1. [High] [Bug] Title
#   **High** · Bug · Title
#   - **High** — Title: body...
_FINDING_HEADING = re.compile(
    r"^#{3,5}\s*(?:\d+[.)]\s*)?\[?(critical|high|major|medium|minor|low|p[0-3])\]?"
    r"(?:\s*\[([^\]]+)\])?\s*[:\-·]?\s*(.*)$",
    re.IGNORECASE | re.MULTILINE,
)
_FINDING_BOLD = re.compile(
    r"^\s*[-*]?\s*\*\*(critical|high|major|medium|minor|low|p[0-3])\*\*\s*"
    r"(?:[·\-—:]\s*(?P<rest>.*))?$",
    re.IGNORECASE | re.MULTILINE,
)
_KNOWN_TYPES = ("bug", "rule violation", "requirement gap", "security",
                "performance", "style", "typo", "potential issue")
_FENCED_CODE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_FILE_LINE = re.compile(r"(?:file|path)\s*[:：]\s*`?([^\s`]+)`?(?:[,:]\s*line\s*`?(\d+)`?)?",
                        re.IGNORECASE)
_REVIEW_MARKERS = ("review", "finding", "issue", "severity", "problem", "suggestion")


def is_qodo_reviewer(login: str) -> bool:
    return bool(QODO_REVIEWER_RE.search(login or ""))


@dataclass
class ParseOutcome:
    status: str  # completed | failed
    findings: list[Finding] = field(default_factory=list)
    notes: str = ""


def parse_qodo_review(body: str) -> ParseOutcome:
    """Parse a Qodo review body. Loud on unknown shapes; never silent."""
    text = (body or "").strip()
    if not text:
        return ParseOutcome(status="completed", notes="empty review body (approve)")

    findings: list[Finding] = []
    # Strategy 1: heading-style findings ("#### 1. [High] [Bug] Title")
    for m in _FINDING_HEADING.finditer(text):
        severity = SEVERITY_MAP[m.group(1).lower()]
        ftype = (m.group(2) or "").strip() or "Potential issue"
        title = (m.group(3) or "").strip()
        if not title:
            continue
        findings.append(_finding(len(findings) + 1, severity, ftype, title, text, m.end()))

    # Strategy 2: bold-list findings ("**High** · Bug · Title" or "- **High** — Title")
    if not findings:
        for m in _FINDING_BOLD.finditer(text):
            severity = SEVERITY_MAP[m.group(1).lower()]
            rest = (m.group("rest") or "").strip()
            ftype, title = _split_type_title(rest)
            if not title:
                continue
            findings.append(_finding(len(findings) + 1, severity, ftype, title, text, m.end()))

    if findings:
        return ParseOutcome(status="completed", findings=findings)

    # Non-empty review with no recognizable finding structure: if it at least
    # looks like a review, report `failed` so a human sees the raw shape.
    lowered = text.lower()
    if any(marker in lowered for marker in _REVIEW_MARKERS):
        return ParseOutcome(
            status="failed",
            notes=("Qodo review present but no recognized finding structure; "
                   "raw shape needs a parser fixture. First 400 chars:\n" + text[:400]),
        )
    # Short non-review text (e.g. "Looks good to me.") -> approve.
    return ParseOutcome(status="completed", notes=text[:200])


_CANONICAL_TYPES = {
    "bug": "Bug",
    "rule violation": "Rule violation",
    "requirement gap": "Requirement gap",
    "security": "Security",
    "performance": "Performance",
    "style": "Style",
    "typo": "Typo",
}


def _split_type_title(rest: str) -> tuple[str, str]:
    """Split 'Bug · Off-by-one in blocker count' into (ftype, title).

    Splits only on explicit separators (· |), never on bare hyphens —
    hyphenated titles must survive intact."""
    parts = [p.strip().strip("[]") for p in re.split(r"[·|]", rest)]
    parts = [p for p in parts if p]
    if not parts:
        return "Potential issue", ""
    if parts[0].lower() in _KNOWN_TYPES:
        ftype = _classify_type(parts[0])
        parts = parts[1:]
    else:
        ftype = "Potential issue"
    return ftype, (parts[0] if parts else "")


def _classify_type(segment: str) -> str:
    low = segment.lower()
    for known, canonical in _CANONICAL_TYPES.items():
        if known in low:
            return canonical
    return "Potential issue"


def _suggested_code(text: str) -> str:
    """First fenced code block in a finding, or "" (R8 suggested-code signal).

    Only a fenced block counts: inline backticks are usually identifiers, and
    guessing that `foo.py` is a proposed fix would inflate the very signal this
    exists to measure. Truncated because the fix prompt carries it verbatim.
    """
    m = _FENCED_CODE.search(text or "")
    return (m.group(1).strip()[:1200] if m else "")


def _finding(fid: int, severity: str, ftype: str, title: str,
             full_text: str, start: int) -> Finding:
    """Extract the finding's body + file/line reference from the text after its heading."""
    tail = full_text[start:start + 1200]
    # body = until the next finding heading or end
    nxt = _FINDING_HEADING.search(tail) or _FINDING_BOLD.search(tail)
    body = (tail[: nxt.start()] if nxt else tail).strip()
    m = _FILE_LINE.search(body)
    if m:
        loc = f"{m.group(1)}" + (f":{m.group(2)}" if m.group(2) else "")
        body = f"[{loc}] {body}".strip()
    return Finding(id=fid, severity=severity, ftype=ftype, title=title[:120],
                   body=body[:600], suggested_code=_suggested_code(body))


def _reviewer_login(r: dict) -> str:
    user = r.get("user")
    return user.get("login", "") if isinstance(user, dict) else ""


#: Severity to assume for an inline comment that carries no explicit label.
#: Deliberately the blocking band: an unlabelled Qodo line comment is still a
#: finding, and silently treating it as a nit is the failure this guards against.
#: One constant, so the first live review can tune it from evidence.
INLINE_DEFAULT_SEVERITY = "Medium"

_SEVERITY_TOKEN = re.compile(
    r"\b(critical|high|major|medium|minor|low|p[0-3])\b", re.IGNORECASE
)


def _severity_from_text(text: str) -> str | None:
    """Map an explicit severity label in free text, or None when there is none."""
    match = _SEVERITY_TOKEN.search(text[:300])
    return SEVERITY_MAP[match.group(1).lower()] if match else None


def parse_inline_comments(comments: list[dict], head_sha: str) -> ParseOutcome:
    """Qodo findings that live in inline review comments, not in the review body.

    This is the endpoint that decides whether "done" is honest: a review whose
    body is empty (or says "no issues in the summary") can still carry line
    comments with real defects. Reading only the body is how a run reports green
    on unfixed issues (F4 in the 2026-12-01 review).
    """
    findings: list[Finding] = []
    defaulted = 0
    for comment in comments:
        if not is_qodo_reviewer(_reviewer_login(comment)):
            continue
        commit_id = str(comment.get("commit_id") or "").strip()
        if commit_id and head_sha and commit_id != head_sha:
            continue  # comment on an older commit is not evidence about this head
        body = (comment.get("body") or "").strip()
        if len(body) < 10:
            continue  # empty or emoji-level chatter, not a finding
        severity = _severity_from_text(body)
        if severity is None:
            severity = INLINE_DEFAULT_SEVERITY
            defaulted += 1
        path = str(comment.get("path") or "")
        line = comment.get("line") or comment.get("original_line")
        loc = f"{path}:{line}" if path and line else path
        first_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
        ftype, title = _split_type_title(first_line.lstrip("*#- "))
        findings.append(Finding(
            id=len(findings) + 1, severity=severity, ftype=ftype,
            title=(title or first_line)[:120],
            body=(f"[{loc}] {body}" if loc else body)[:600],
            suggested_code=_suggested_code(body),
        ))
    notes = ""
    if findings:
        notes = f"{len(findings)} inline review comment(s)"
        if defaulted:
            notes += (f" ({defaulted} carried no severity label; treated as "
                      f"{INLINE_DEFAULT_SEVERITY})")
    return ParseOutcome(status="completed", findings=findings, notes=notes)


def review_from_gh(reviews: list[dict], head_sha: str,
                   inline_comments: list[dict] | None = None) -> Review | None:
    """Newest Qodo review covering `head_sha`, or None.

    A review of an older commit is not evidence about the current head
    (lesson #6): reviews whose `commit_id` doesn't match are skipped. If a
    review carries no commit_id at all it is accepted with a note (coverage
    unverified) rather than blocking forever on an API quirk.

    `inline_comments` is the `pulls/{n}/comments` payload: findings there count
    the same as findings in the body, so a body-only "clean" review cannot pass
    a run that has unaddressed line comments.
    """
    for r in reversed(reviews):
        if not is_qodo_reviewer(_reviewer_login(r)):
            continue
        commit_id = str(r.get("commit_id") or "").strip()
        if commit_id and head_sha and commit_id != head_sha:
            continue  # stale review — keep looking for one covering the head
        state = (r.get("state") or "").upper()
        body = r.get("body") or ""
        if state == "PENDING":
            return Review(sha=commit_id or head_sha, status="pending")
        outcome = parse_qodo_review(body)
        inline = parse_inline_comments(list(inline_comments or []),
                                       head_sha or commit_id)
        notes = outcome.notes
        if not commit_id:
            notes = (notes + " | " if notes else "") + "review lacks commit_id; coverage unverified"
        notes = " | ".join(part for part in (notes, inline.notes) if part)
        return Review(sha=commit_id or head_sha, status=outcome.status,
                      findings=outcome.findings + inline.findings,
                      notes=notes.strip(" |"))
    return None
