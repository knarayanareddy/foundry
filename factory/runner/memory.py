"""Cross-run organizational memory (R-024, plan G2d) — `factory/memory/`.

One run's findings are the next run's head start — *if* they are kept as
data, never as instructions. This module is the store: an append-only,
hash-chained JSONL (`decisions.jsonl`, the journal discipline) holding
dispositions, loop profiles, scan findings, gate refusals, and rule-mining
output. Every entry carries `run_id` and the run's `ledger_head`, so any
memory the runner injects into a prompt is traceable to the evidence that
produced it.

The injection posture is the teams.py lesson applied to memory: entries
are model-generated prose from *previous* runs, so rendering them into a
prompt MUST go through `wrap_untrusted` — one run's memory is not an
injection vector into the next. `render()` below produces the payload;
the runner wraps it (and the test suite proves a poisoned summary stays
between the markers).

**What this is NOT:** embeddings/vector memory, and not org memory beyond
the repo (Slack/Jira/Notion — that is org-scale, §7). Recall is keyword
overlap + recency, deterministic, stdlib-only. The quality ceiling is
named in R-024 like the index's: it is a shortlist, not semantic search.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Iterable

from .journal import GENESIS, _now, canonical_json, event_hash, read_journal
from .index import tokenize

MEMORY_DIR = os.path.join("factory", "memory")
DECISIONS_NAME = "decisions.jsonl"
DEFAULT_PATH = os.path.join(MEMORY_DIR, DECISIONS_NAME)

#: The entry kinds the schema knows. A writer outside this set is a bug,
#: not an extension point — add the kind here (and the docs) first.
KINDS = ("disposition", "loop", "scan", "gate", "rule-mining")

#: Fields every entry owns; payloads may not collide with them.
_RESERVED = frozenset({"seq", "ts", "run_id", "kind", "ticket",
                       "ledger_head", "summary", "prev_hash", "hash"})

SUMMARY_LIMIT = 400


class MemoryError(ValueError):
    """A malformed entry or an illegal write (named, never silent)."""


class MemoryLog:
    """Append-only, hash-chained decision memory. Torn-line tolerant reads.

    Single writer per process by construction (the runner appends at
    finish); reads use the journal's tolerant parser, so a crash mid-write
    truncates the tail instead of poisoning the file.
    """

    def __init__(self, path: str = DEFAULT_PATH) -> None:
        self.path = path
        self._seq = 0
        self._prev = GENESIS
        if os.path.exists(path):
            real = [e for e in read_journal(path, strict=False)
                    if isinstance(e, dict) and "hash" in e]
            if real:
                self._seq = int(real[-1].get("seq", -1)) + 1
                self._prev = str(real[-1]["hash"] or GENESIS)

    # -- writing ----------------------------------------------------------
    def append(self, kind: str, *, run_id: str, summary: str,
               ticket: int | None = None, ledger_head: str = "",
               **payload) -> dict:
        """One memory entry. `run_id` + `ledger_head` are the traceability
        contract: every injected memory names the run and the chain head
        that evidenced it."""
        if kind not in KINDS:
            raise MemoryError(f"unknown memory kind {kind!r} — the schema is "
                              f"{KINDS}")
        if not isinstance(run_id, str) or not run_id:
            raise MemoryError("memory entries require a run_id")
        clash = _RESERVED & set(payload)
        if clash:
            raise MemoryError(f"payload collides with reserved fields: "
                              f"{sorted(clash)}")
        event = {
            "seq": self._seq,
            "ts": _now(),
            "run_id": run_id,
            "kind": kind,
            "ticket": ticket,
            "ledger_head": ledger_head,
            "summary": str(summary)[:SUMMARY_LIMIT],
            **payload,
            "prev_hash": self._prev,
        }
        event["hash"] = event_hash(event)
        line = json.dumps(event, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._seq += 1
        self._prev = event["hash"]
        return event

    # -- reading ----------------------------------------------------------
    def read(self) -> list[dict]:
        """All valid entries, oldest first (torn tail tolerated)."""
        if not os.path.exists(self.path):
            return []
        return [e for e in read_journal(self.path, strict=False)
                if isinstance(e, dict) and "hash" in e]

    def recall(self, query: str = "", limit: int = 10,
               kinds: Iterable[str] | None = None) -> list[dict]:
        """Newest-first recall, optionally ranked by keyword overlap.

        With a query: entries score on token overlap with their summary
        (ticket number matched exactly), newest breaks ties. Without: pure
        recency. Deterministic either way — same file, same order.
        """
        kinds = set(kinds) if kinds else None
        entries = [e for e in self.read()
                   if kinds is None or e.get("kind") in kinds]
        tokens = set(tokenize(query)) if query else set()
        if not tokens:
            return sorted(entries, key=lambda e: -int(e.get("seq", 0)))[:limit]

        def score(entry: dict) -> tuple[float, int]:
            text = f"{entry.get('summary', '')} {entry.get('ticket', '')}"
            overlap = len(tokens & set(tokenize(str(text))))
            return (overlap, int(entry.get("seq", 0)))

        ranked = [e for e in entries if score(e)[0] > 0]
        ranked.sort(key=score, reverse=True)
        return ranked[:limit]

    # -- rendering ---------------------------------------------------------
    @staticmethod
    def render(entries: list[dict]) -> str:
        """Prompt-facing payload: one line per entry, provenance inline.

        The runner wraps THIS string in `wrap_untrusted` — the entries are
        previous runs' model-generated prose, i.e. untrusted by discipline,
        not by inspection.
        """
        if not entries:
            return ""
        lines = []
        for e in entries:
            head = str(e.get("ledger_head") or "")[:8] or "unanchored"
            ticket = e.get("ticket")
            ticket_part = f"ticket=#{ticket} " if ticket is not None else ""
            lines.append(f"- [{e.get('kind')}] {ticket_part}"
                         f"(run {e.get('run_id')}, ledger {head}): "
                         f"{str(e.get('summary', ''))[:240]}")
        return "\n".join(lines)


def memory_digest(entries: list[dict]) -> str:
    """Short stable digest of a recalled set — for provenance lines."""
    payload = "\n".join(str(e.get("hash", "")) for e in entries)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
