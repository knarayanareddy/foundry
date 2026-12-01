"""Digest generation — pure functions over Entry data (AGENTS.md rule 1: empty input handled)."""
from __future__ import annotations

from pulse.store import Entry


def build_digest(entries: list[Entry], digest_date: str) -> str:
    """Render one team digest for `digest_date`.

    Deterministic contract (tests pin this):
    - Entries are grouped by author; groups sorted by author name.
    - Within a group: blockers first, then did, then will — only non-empty fields.
    - Empty input does NOT raise: it returns an explicit empty-digest note.
    """
    header = f"# Pulse digest — {digest_date}"

    if not entries:
        return f"{header}\n\nNo standup entries were recorded for this date.\n"

    by_author: dict[str, list[Entry]] = {}
    for e in entries:
        by_author.setdefault(e.author, []).append(e)

    lines = [header, ""]
    for author in sorted(by_author):
        lines.append(f"## {author}")
        for e in by_author[author]:
            if e.blockers.strip():
                lines.append(f"- BLOCKED: {e.blockers.strip()}")
            if e.did.strip():
                lines.append(f"- Did: {e.did.strip()}")
            if e.will.strip():
                lines.append(f"- Will: {e.will.strip()}")
            if not (e.blockers.strip() or e.did.strip() or e.will.strip()):
                lines.append("- (no details recorded)")
        lines.append("")

    blocked = sum(1 for e in entries if e.blockers.strip())
    lines.append(f"---\n{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}, {blocked} blocked.")
    return "\n".join(lines)
