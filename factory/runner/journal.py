"""Durable run journal (G1) — the append-only, hash-chained event trail of a run.

`state.json` is a snapshot: last-write-wins, rewritten in full. It cannot
answer "what did the run do between the two writes?" — the exact question the
stuck-run sweep, the KPI pass, and a post-mortem ask. This module adds the
missing artifact: a per-run JSONL journal where every event is appended,
flushed, and chained to its predecessor, so a crash leaves a readable,
verifiable trail instead of a half-written state file.

Ported from the OpenJCockpit+ simulation's durable-journal fix (G1): events
carry `seq` + `prev_hash`, and `hash` covers the canonical JSON of the whole
event (minus the hash field). Editing or dropping a middle event breaks the
chain — see `factory/runner/ledger.py` for the decision-ledger built on the
same primitive and the verifier/CLI.

Honesty rules (same as governance §2b — a tier claimed but not built is the
failure mode this exists to prevent):

- The journal is ADDITIVE evidence. It is never a new source of truth: if it
  cannot be written, the run logs a warning and continues. Evidence integrity
  must not become a new way for runs to die.
- Chaining makes tampering *detectable and costly*, not impossible: on a
  writable filesystem someone who can rewrite the journal can rewrite the
  chain. The anchor is the ticket mirror + the evidence commit.
- A crash mid-append can leave one torn line. Readers distinguish
  `strict` (audit: a torn line is a problem) from tolerant reads (resume:
  skip the torn tail, continue from the last complete event).

Stdlib only. Pure functions are unit-testable; no forge, no network, no git.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone

#: The genesis link: no predecessor before the first event.
GENESIS = "0" * 64

#: Journal file names (kept next to run-log.md and state.json).
JOURNAL_NAME = "journal.jsonl"
CORRUPT_SUFFIX = ".corrupt"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def canonical_json(obj) -> bytes:
    """Deterministic bytes for hashing: sorted keys, compact, ASCII-only.

    Two events that mean the same thing must hash the same, and an event must
    not hash differently because a dict happened to be built in another order.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("utf-8")


def event_hash(event: dict) -> str:
    """sha256 over the event with the `hash` field excluded."""
    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(canonical_json(body)).hexdigest()


def verify_chain(events: list[dict]) -> list[str]:
    """Problems found in a read event list; empty means the chain is intact.

    Checks, in order: genesis link, seq monotonicity (+1 continuity),
    prev_hash linkage, and per-event hash recomputation. Returns human-readable
    problem strings with 1-based line numbers — the same dialect the ledger
    verifier uses, so one tool can report on both.
    """
    problems: list[str] = []
    prev_hash = GENESIS
    for idx, ev in enumerate(events, 1):
        where = f"line {idx}"
        if not isinstance(ev, dict):
            problems.append(f"{where}: not a JSON object")
            continue
        if ev.get("prev_hash") != prev_hash:
            problems.append(f"{where}: prev_hash does not match the previous event's hash")
        seq = ev.get("seq")
        if not isinstance(seq, int) or seq < 0:
            problems.append(f"{where}: missing/invalid seq")
        elif idx > 1 and seq != events[idx - 2].get("seq", -1) + 1:
            problems.append(f"{where}: seq gap (expected {events[idx-2].get('seq', -1) + 1}, got {seq})")
        expected = event_hash(ev)
        if ev.get("hash") != expected:
            problems.append(f"{where}: hash mismatch (recomputed {expected}, recorded {ev.get('hash')})")
        prev_hash = str(ev.get("hash") or "")
    return problems


def read_journal(path: str, strict: bool = True) -> list[dict]:
    """Read a journal file into events.

    `strict=True` (audit): a torn or malformed line is a problem — callers use
    `verify_chain` on the result and report. `strict=False` (resume): stop at
    the last complete event so a crash mid-append does not lose the trail.
    """
    events: list[dict] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for ln, raw in enumerate(fh, 1):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    events.append(json.loads(raw))
                except json.JSONDecodeError:
                    if strict:
                        events.append({"__torn_line__": ln, "__raw__": raw[:200]})
                        break
                    break  # tolerant: the tail after a torn line is not ours to guess
    except OSError:
        if strict:
            raise
    return events


class Journal:
    """Append-only chained event log for one run.

    Appends are write+flush+fsync per line: a crash loses at most the
    in-flight event, and `resume_point()` reports the last complete one. If
    the journal file already exists (same run_id reused, or a resumed run),
    the chain continues from its last valid event; a torn tail is moved aside
    to `journal.jsonl.corrupt` rather than silently dropped — evidence of the
    crash, preserved.
    """

    def __init__(self, run_dir: str, run_id: str) -> None:
        self.run_id = run_id
        self.dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self.path = os.path.join(run_dir, JOURNAL_NAME)
        self._seq = -1
        self._prev = GENESIS
        self._resume_existing()

    # ------------------------------------------------------------------
    def _resume_existing(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw_lines = [ln.strip() for ln in fh if ln.strip()]
        except OSError:
            return
        last_valid = None
        torn = False
        for raw in raw_lines:
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                torn = True
                break
            if not isinstance(ev, dict) or "hash" not in ev:
                torn = True
                break
            last_valid = ev
        if torn:
            # A torn tail is evidence of a crash, not garbage to sweep away:
            # preserve the file, start an honest fresh chain.
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            try:
                os.replace(self.path, f"{self.path}{CORRUPT_SUFFIX}-{stamp}")
            except OSError:
                pass  # cannot preserve it; a fresh chain is still honest
            return
        if last_valid is not None:
            self._seq = int(last_valid.get("seq", -1))
            self._prev = str(last_valid.get("hash") or GENESIS)

    def append(self, kind: str, stage: str | None = None,
               actor: str = "runner", **payload) -> dict:
        """Append one event; returns the event (with hash). Raises OSError on
        write failure — callers that treat the journal as additive catch it."""
        event = {
            "seq": self._seq + 1,
            "ts": _now(),
            "run_id": self.run_id,
            "kind": kind,
            "stage": stage,
            "actor": actor,
            "payload": payload,
            "prev_hash": self._prev,
        }
        event["hash"] = event_hash(event)
        line = json.dumps(event, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._seq = event["seq"]
        self._prev = event["hash"]
        return event

    # ------------------------------------------------------------------
    def events(self) -> list[dict]:
        """All valid events (tolerant read — for resume/KPI, not audit)."""
        return read_journal(self.path, strict=False)

    def resume_point(self) -> dict | None:
        """The last complete event, or None for a fresh journal.

        A resumed run reads this to know what already happened: the last
        stage completed, the last gate verdict, the last budget charge.
        """
        events = self.events()
        return events[-1] if events else None

    def last_hash(self) -> str:
        return self._prev

    @staticmethod
    def count_events(path: str) -> int:
        return len(read_journal(path, strict=False))


def now_epoch() -> float:
    """Monotonic-ish wall clock for callers that timestamp outside events."""
    return time.time()
