"""Hash-chained audit ledger (G10) — decision evidence that is verifiable
and anchored, not just recorded.

The journal (`factory/runner/journal.py`) records *everything* a run did. The
ledger records the entries a human or an auditor must be able to trust:
admission verdicts, gate decisions, scope violations, budget exhaustion,
pushes, PR opening, dispositions, label changes, and the finish outcome. Same
chain primitive (seq + prev_hash + sha256 over canonical JSON), plus two
things an audit trail needs and a journal does not:

1. **A head file** (`ledger.head`: entry count + last hash), written after
   every append via temp-file + `os.replace` (atomic on POSIX). Truncating the
   JSONL and re-chaining it is then detectable: the head still names the old
   count/hash. The honest claim is *tamper-evident*, not tamper-proof — an
   attacker who can write the ledger can write the head too. What makes
   tampering costly and visible is the anchor: the head hash is mirrored into
   the finishing ticket comment (the forge is the durable copy; the CI
   workspace is ephemeral) and into the evidence commit.
2. **A verifier + CLI**: `verify_ledger()` recomputes the whole chain and
   reports the first divergences with line numbers; `python3 -m
   factory.runner.ledger verify <path>` turns that into an exit code, so CI
   and the KPI pass can gate on evidence integrity the same way they gate on
   tests.

Ported from the OpenJCockpit+ simulation's ledger fix (G10). Stdlib only.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

from .journal import GENESIS, canonical_json, event_hash

#: Ledger file names (next to journal.jsonl, run-log.md, state.json).
LEDGER_NAME = "ledger.jsonl"
HEAD_NAME = "ledger.head"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


# ----------------------------------------------------------------------
# writing
# ----------------------------------------------------------------------
class Ledger:
    """Append-only, hash-chained decision ledger for one run.

    Usage mirrors the journal: `ledger.append(kind, ...)` with the decision's
    facts as payload. Every append updates the head file atomically. Like the
    journal, the ledger is additive evidence: callers that must not die with
    the run catch `OSError` and log a warning instead.
    """

    def __init__(self, run_dir: str, run_id: str) -> None:
        self.run_id = run_id
        self.dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self.path = os.path.join(run_dir, LEDGER_NAME)
        self.head_path = os.path.join(run_dir, HEAD_NAME)
        self._count = 0
        self._prev = GENESIS
        self._resume_existing()

    def _resume_existing(self) -> None:
        """Continue an existing chain (same run_id reused) if it is intact."""
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                lines = [ln for ln in (raw.strip() for raw in fh) if ln]
        except OSError:
            return
        for raw in reversed(lines):
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                return  # torn tail: start a fresh chain rather than extend garbage
            self._count = int(ev.get("seq", -1)) + 1
            self._prev = str(ev.get("hash") or GENESIS)
            return

    def append(self, kind: str, stage: str | None = None,
               actor: str = "runner", outcome: str | None = None,
               **payload) -> dict:
        """Append one decision entry; returns the entry (with hash)."""
        entry = {
            "seq": self._count,
            "ts": _now(),
            "run_id": self.run_id,
            "kind": kind,
            "stage": stage,
            "actor": actor,
            "outcome": outcome,
            "payload": payload,
            "prev_hash": self._prev,
        }
        entry["hash"] = event_hash(entry)
        line = json.dumps(entry, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._count += 1
        self._prev = entry["hash"]
        self._write_head()
        return entry

    def _write_head(self) -> None:
        """Atomic head update: temp file + os.replace (POSIX-atomic)."""
        head = {"count": self._count, "head": self._prev, "updated_at": _now()}
        tmp = self.head_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(head, fh, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.head_path)

    @property
    def head_hash(self) -> str:
        return self._prev

    @property
    def count(self) -> int:
        return self._count


# ----------------------------------------------------------------------
# verifying
# ----------------------------------------------------------------------
def verify_ledger(path: str, head_path: str | None = None) -> tuple[bool, list[str], int]:
    """Verify a ledger file's chain. Returns `(ok, problems, entries)`.

    Checks (same dialect as `journal.verify_chain`, plus ledger-specific):
      - every line parses as a JSON object (a torn line is a problem — this
        is the audit read, not the resume read);
      - the first entry links to genesis;
      - seq continuity, prev_hash linkage, per-entry hash recomputation;
      - when a head file exists: entry count and head hash must match it
        (truncation-then-rechain detection).
    """
    problems: list[str] = []
    entries: list[dict] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for ln, raw in enumerate(fh, 1):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entries.append(json.loads(raw))
                except json.JSONDecodeError:
                    problems.append(f"line {ln}: torn or malformed JSON "
                                    f"(crash mid-append, or tampering)")
    except OSError as exc:
        return False, [f"cannot read ledger: {exc!r}"], 0

    prev_hash = GENESIS
    for idx, ev in enumerate(entries, 1):
        where = f"line {idx}"
        if not isinstance(ev, dict):
            problems.append(f"{where}: not a JSON object")
            continue
        if ev.get("prev_hash") != prev_hash:
            problems.append(f"{where}: prev_hash does not match the previous entry's hash")
        seq = ev.get("seq")
        if not isinstance(seq, int):
            problems.append(f"{where}: missing/invalid seq")
        elif idx > 1 and seq != entries[idx - 2].get("seq", -1) + 1:
            problems.append(f"{where}: seq gap (expected {entries[idx-2].get('seq', -1) + 1}, got {seq})")
        expected = event_hash(ev)
        if ev.get("hash") != expected:
            problems.append(f"{where}: hash mismatch (recomputed {expected}, recorded {ev.get('hash')})")
        prev_hash = str(ev.get("hash") or "")

    head_path = head_path or os.path.join(os.path.dirname(path), HEAD_NAME)
    if os.path.exists(head_path):
        try:
            with open(head_path, encoding="utf-8") as fh:
                head = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"head file unreadable: {exc!r}")
            head = None
        if head is not None:
            if head.get("count") != len(entries):
                problems.append(f"truncation detected: head names {head.get('count')} "
                                f"entries, file holds {len(entries)}")
            if head.get("head") != prev_hash:
                problems.append("truncation/rechain detected: head hash does not "
                                "match the last entry's hash")
    ok = not problems
    return ok, problems, len(entries)


def read_head(path: str) -> dict | None:
    """The head file beside a ledger (count + last hash), or None."""
    head_path = os.path.join(os.path.dirname(path), HEAD_NAME)
    try:
        with open(head_path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


# ----------------------------------------------------------------------
# CLI — `python3 -m factory.runner.ledger verify|head <path>`
# ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("verify", "head"):
        print("usage: python3 -m factory.runner.ledger "
              "verify|head <ledger.jsonl> [--head <ledger.head>]", file=sys.stderr)
        return 2
    command, path = argv[0], argv[1]
    head_path = None
    if "--head" in argv:
        i = argv.index("--head")
        if i + 1 < len(argv):
            head_path = argv[i + 1]
    if command == "head":
        head = read_head(path)
        if head is None:
            print("no head file (ledger empty or never appended)")
            return 1
        print(json.dumps(head, indent=2))
        return 0
    ok, problems, entries = verify_ledger(path, head_path)
    if ok:
        print(f"ledger OK: {entries} entries, chain intact, head matches")
        return 0
    print(f"ledger FAILED: {len(problems)} problem(s) in {entries} entries:")
    for p in problems[:20]:
        print(f"  - {p}")
    if len(problems) > 20:
        print(f"  … and {len(problems) - 20} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
