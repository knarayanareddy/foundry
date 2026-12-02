"""Offline replay of a finished run — the journal turned into a decision trace.

`state.json` says how a run ended; the run log says what the agent printed; the
ledger says which decisions were taken. None of them answers the question a
post-mortem, an audit or an eval case actually asks: *in what order did this
happen, and why did it stop here?* — offline, without paying for another run.

This module rebuilds that sequence from the artifacts a run already left
behind and **verifies them while doing it**. It is not a re-execution: no agent,
no model, no forge, no network, no clock. Two runs of `replay` over the same
directory produce byte-identical output, which is what makes it usable as an
eval fixture rather than a debugging toy.

Honesty rules:

- **Integrity first.** The journal and ledger are hash-chained; replay verifies
  both and says `ok`, `absent` (older evidence, before the chain existed) or
  `broken` (tampering or a torn write). A broken chain is reported at the top
  and still traced — hiding the evidence would be the one unforgivable option —
  and exits non-zero so CI can gate on it.
- **Absent is not broken.** A run that predates the journal replays from
  `state.json` + run log with `journal: absent`. Calling that a failure would
  punish old evidence for being old.
- **No invention.** Fields the artifacts do not carry are reported as absent,
  never reconstructed from what "usually happens".

Stdlib only.

Usage:
    python3 -m factory.runner.replay <run-id>            # trace a run
    python3 -m factory.runner.replay --list              # what can be replayed
    python3 -m factory.runner.replay <run-id> --json     # machine-readable
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from dataclasses import dataclass, field

from .journal import JOURNAL_NAME, read_journal, verify_chain
from .ledger import HEAD_NAME, LEDGER_NAME, read_head, verify_ledger

#: Integrity verdicts (see the module docstring).
OK = "ok"
ABSENT = "absent"
BROKEN = "broken"

#: One-line descriptions for the journal kinds the runner emits. Unknown kinds
#: fall back to a compact payload dump — a new event type shows up in the trace
#: without this list being edited first, and without being silently dropped.
_KIND_TEXT = {
    "claim": "claimed the ticket",
    "budget": "charged the run's budget meter",
    "research": "assembled research context for the agent",
    "state": "state transition",
    "memory": "consulted cross-run memory",
    "mcp_snapshot": "wrote the ready-queue snapshot for the MCP server",
    "log": "run-log line mirrored into the journal",
    "gate": "gate verdict",
    "scan": "security scan verdict",
    "push": "pushed the agent branch",
    "pr": "opened the pull request",
    "finish": "finished the run",
}

#: Phrases that mean "a human should look here" when they appear anywhere in a
#: decision's text. Used only to mark the trace, never to filter it.
_ATTENTION = ("deny", "denied", "exceeded", "exhausted", "escalat",
              "needs-help", "stuck", "no rate", "failed")


class ReplayError(ValueError):
    """The run cannot be replayed at all (missing artifacts, bad run id)."""


@dataclass
class RunEvidence:
    """Everything a finished run left behind, already verified."""
    run_id: str
    run_dir: str
    events: list[dict] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    log_text: str = ""
    journal: str = ABSENT
    journal_problems: list[str] = field(default_factory=list)
    ledger: str = ABSENT
    ledger_problems: list[str] = field(default_factory=list)
    ledger_entries: list[dict] = field(default_factory=list)
    ledger_head: dict | None = None


# ----------------------------------------------------------------------
# loading + verifying
# ----------------------------------------------------------------------
def _read_state(run_dir: str) -> dict:
    path = os.path.join(run_dir, "state.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_log(run_dir: str) -> str:
    try:
        with open(os.path.join(run_dir, "run-log.md"), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def load(run_id: str, evidence_dir: str = "evidence/runs") -> RunEvidence:
    """Load and verify one run's artifacts. Raises `ReplayError` if unusable."""
    run_dir = os.path.join(evidence_dir, run_id)
    if not os.path.isdir(run_dir):
        known = sorted(os.path.basename(p) for p in
                       glob.glob(os.path.join(evidence_dir, "*")) if os.path.isdir(p))
        hint = f" (known runs: {', '.join(known[:5])}{'…' if len(known) > 5 else ''})" if known else ""
        raise ReplayError(f"no such run {run_id!r} under {evidence_dir}/{hint}")
    ev = RunEvidence(run_id=run_id, run_dir=run_dir, state=_read_state(run_dir),
                     log_text=_read_log(run_dir))

    journal_path = os.path.join(run_dir, JOURNAL_NAME)
    if os.path.exists(journal_path):
        # strict read: replay is an audit tool, so a torn line is a finding,
        # not something to skip past
        try:
            ev.events = read_journal(journal_path, strict=True)
        except (OSError, ValueError) as exc:  # pragma: no cover - defensive
            ev.journal = BROKEN
            ev.journal_problems = [f"unreadable journal: {exc}"]
        else:
            ev.journal_problems = verify_chain(ev.events)
            ev.journal = BROKEN if ev.journal_problems else OK

    ledger_path = os.path.join(run_dir, LEDGER_NAME)
    if os.path.exists(ledger_path):
        head_path = os.path.join(run_dir, HEAD_NAME)
        ok, problems, entries = verify_ledger(
            ledger_path, head_path if os.path.exists(head_path) else None)
        ev.ledger_problems = problems
        ev.ledger = OK if ok else BROKEN
        ev.ledger_entries = _read_entries(ledger_path)
        ev.ledger_head = read_head(head_path) if os.path.exists(head_path) else None

    if not ev.events and not ev.state and not ev.ledger_entries:
        raise ReplayError(f"{run_dir} has no journal, state.json or ledger — nothing to replay")
    return ev


def _read_entries(path: str) -> list[dict]:
    entries: list[dict] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue  # the verifier already reported the torn line
                if isinstance(entry, dict):
                    entries.append(entry)
    except OSError:  # pragma: no cover - defensive
        return []
    return entries


# ----------------------------------------------------------------------
# the trace
# ----------------------------------------------------------------------
def _brief(payload: object, limit: int = 120) -> str:
    """A compact, stable rendering of an event payload (truncated, no prose)."""
    if not payload:
        return ""
    if isinstance(payload, dict):
        parts = []
        for key in sorted(payload):
            value = payload[key]
            if value in (None, "", [], {}):
                continue
            if isinstance(value, (dict, list)):
                value = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
            parts.append(f"{key}={value}")
        text = " ".join(parts)
    else:
        text = str(payload)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _needs_attention(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _ATTENTION)


def describe(event: dict) -> str:
    """One sentence for one journal event. Never raises on an unknown kind."""
    kind = str(event.get("kind") or "?")
    payload = event.get("payload") or {}
    if kind == "budget":
        tokens = payload.get("spent_tokens")
        status = payload.get("status")
        return f"budget charged: {tokens} tokens spent, status {status}"
    if kind == "finish":
        outcome = payload.get("outcome") or payload.get("label")
        return f"run finished: {outcome}"
    if kind == "state":
        # state.json keys are anchored, not copied: the journal proves the value
        # existed at this moment without duplicating it
        key = payload.get("key")
        sha = payload.get("value_sha")
        if key:
            return f"state anchored: {key}" + (f" (value sha {str(sha)[:8]})" if sha else "")
        outcome = payload.get("outcome") or payload.get("label")
        return f"state recorded: {outcome}" if outcome else "state recorded"
    if kind == "log":
        message = payload.get("message")
        if message:
            return str(message)
    head = _KIND_TEXT.get(kind, f"{kind} event")
    detail = _brief(payload)
    return f"{head}: {detail}" if detail else head


def steps(ev: RunEvidence) -> list[dict]:
    """The journal as an ordered decision trace (verifiable, no invention)."""
    out: list[dict] = []
    for event in ev.events:
        text = describe(event)
        out.append({
            "seq": event.get("seq"),
            "ts": event.get("ts"),
            "kind": event.get("kind"),
            "stage": event.get("stage"),
            "actor": event.get("actor"),
            "what": text,
            "attention": _needs_attention(text),
        })
    return out


def _span(ev: RunEvidence) -> tuple[str, str, float | None]:
    """(first_ts, last_ts, seconds) from the journal, else the ledger."""
    stamps: list[str] = []
    for source in (ev.events, ev.ledger_entries):
        for entry in source:
            ts = entry.get("ts")
            if isinstance(ts, str) and ts:
                stamps.append(ts)
    if not stamps:
        return "", "", None
    stamps.sort()
    first, last = stamps[0], stamps[-1]
    seconds = None
    try:
        from datetime import datetime
        seconds = round((datetime.fromisoformat(last) - datetime.fromisoformat(first))
                        .total_seconds(), 1)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        pass
    return first, last, seconds


def summary(ev: RunEvidence) -> dict:
    """Everything worth knowing about the run, as data (stable key order)."""
    budget = ev.state.get("budget") or {}
    first, last, seconds = _span(ev)
    ledger_kinds: dict[str, int] = {}
    denials = 0
    for entry in ev.ledger_entries:
        kind = str(entry.get("kind") or "?")
        ledger_kinds[kind] = ledger_kinds.get(kind, 0) + 1
        if str(entry.get("outcome") or "").lower() in ("deny", "denied"):
            denials += 1
    outcome = ev.state.get("outcome")
    if not outcome:
        finishes = [e for e in ev.ledger_entries if e.get("kind") == "finish"]
        outcome = (finishes[-1].get("outcome") if finishes else None) or "unknown"
    return {
        "run_id": ev.run_id,
        "run_dir": ev.run_dir,
        "outcome": outcome,
        "ticket": ev.state.get("ticket"),
        "stages": sorted(ev.state.get("stages") or {}),
        "started": first,
        "ended": last,
        "duration_seconds": seconds,
        "integrity": {
            "journal": ev.journal,
            "journal_events": len(ev.events),
            "journal_problems": ev.journal_problems,
            "ledger": ev.ledger,
            "ledger_entries": len(ev.ledger_entries),
            "ledger_problems": ev.ledger_problems,
            "ledger_head": (ev.ledger_head or {}).get("head"),
        },
        "budget": {
            "spent_tokens": budget.get("spent_tokens"),
            "limit_tokens": budget.get("limit_tokens"),
            "cost_usd": budget.get("cost_usd"),
            "cost_usd_estimated": budget.get("cost_usd_estimated"),
            "status": budget.get("status"),
        },
        "decisions": {"kinds": dict(sorted(ledger_kinds.items())), "denials": denials},
        "attention": [s["what"] for s in steps(ev) if s["attention"]],
    }


def render(ev: RunEvidence) -> str:
    """The human-readable replay: banner, facts, trace, decisions."""
    s = summary(ev)
    problems = s["integrity"]["journal_problems"] + s["integrity"]["ledger_problems"]
    lines = [f"replay: {s['run_id']}  ({s['run_dir']})"]
    if problems:
        lines.append("")
        lines.append(f"!! INTEGRITY: {len(problems)} problem(s) — this evidence has been "
                     "altered or torn; treat every line below as unproven")
        lines += [f"   - {p}" for p in problems]
    lines.append("")
    ticket = f"#{s['ticket']}" if s["ticket"] is not None else "—"
    lines.append(f"  outcome   {s['outcome']}   ticket {ticket}   "
                 f"stages {', '.join(s['stages']) or '—'}")
    if s["duration_seconds"] is not None:
        lines.append(f"  window    {s['started']} → {s['ended']}  ({s['duration_seconds']}s)")
    budget = s["budget"]
    if budget["spent_tokens"] is not None:
        limit = budget["limit_tokens"]
        ceiling = f" of {limit:,}" if limit else " (no ceiling)"
        cost = budget["cost_usd"] or 0.0
        estimated = budget["cost_usd_estimated"] or 0.0
        if estimated:
            priced = f"${cost:.4f} (${estimated:.4f} of it estimated from rates)"
        elif cost:
            priced = f"${cost:.4f} (reported by the agent)"
        else:
            priced = "no cost recorded (unpriced, or nothing charged)"
        lines.append(f"  budget    {budget['spent_tokens']:,} tokens{ceiling} · {priced} · "
                     f"{budget['status']}")
    integrity = s["integrity"]
    lines.append(f"  integrity journal {integrity['journal']} "
                 f"({integrity['journal_events']} events) · ledger {integrity['ledger']} "
                 f"({integrity['ledger_entries']} entries)")
    if s["attention"]:
        lines.append("")
        lines.append(f"  {len(s['attention'])} decision(s) a human should read:")
        lines += [f"   ! {text}" for text in s["attention"]]

    trace = steps(ev)
    if trace:
        lines += ["", "  decision trace (journal, in order)"]
        for step in trace:
            stage = (step["stage"] or "—")[:12]
            clock = (step["ts"] or "")[11:19]
            marker = "!" if step["attention"] else " "
            lines.append(f"  {marker}{step['seq']:>3}  {clock}  {stage:<12} {step['what']}")
    elif ev.log_text:
        lines += ["", "  no journal (evidence predates the chain) — run-log tail:"]
        lines += [f"   {ln}" for ln in ev.log_text.strip().splitlines()[-12:]]

    if ev.ledger_entries:
        lines += ["", "  decision ledger (what was decided, and by whom)"]
        for entry in ev.ledger_entries:
            stage = (entry.get("stage") or "—")[:12]
            outcome = entry.get("outcome") or ""
            detail = _brief(entry.get("payload"), 90)
            lines.append(f"   {entry.get('kind'):<8} {stage:<12} {outcome:<14} {detail}".rstrip())
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def list_runs(evidence_dir: str = "evidence/runs") -> list[dict]:
    """What can be replayed, newest state first. Read-only; no verification."""
    out: list[dict] = []
    for state_path in sorted(glob.glob(os.path.join(evidence_dir, "*", "state.json")),
                             reverse=True):
        run_dir = os.path.dirname(state_path)
        try:
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, json.JSONDecodeError):
            state = {}
        out.append({
            "run_id": state.get("run_id") or os.path.basename(run_dir),
            "outcome": state.get("outcome", "unknown"),
            "journal": os.path.exists(os.path.join(run_dir, JOURNAL_NAME)),
            "ledger": os.path.exists(os.path.join(run_dir, LEDGER_NAME)),
        })
    return out


def replay_cli(run_id: str | None = None, evidence_dir: str = "evidence/runs",
               as_json: bool = False, do_list: bool = False) -> int:
    """Entry point shared by the module and `runner replay`.

    Exit codes: 0 replayed (or listed) · 1 integrity problem found · 2 unusable
    run. `1` is deliberately distinct: CI can gate on evidence integrity
    without conflating it with "the run id was wrong".
    """
    if do_list:
        runs = list_runs(evidence_dir)
        if as_json:
            print(json.dumps(runs, indent=2))
            return 0
        if not runs:
            print(f"replay: no runs under {evidence_dir}/")
            return 0
        print(f"replay: {len(runs)} run(s) under {evidence_dir}/")
        for run in runs:
            marks = ("journal" if run["journal"] else "no-journal")
            print(f"  {run['run_id']:<52} {run['outcome']:<18} {marks}")
        return 0
    if not run_id:
        print("replay: needs a run id (or --list)", file=sys.stderr)
        return 2
    try:
        ev = load(run_id, evidence_dir=evidence_dir)
    except ReplayError as exc:
        print(f"replay: {exc}", file=sys.stderr)
        return 2
    if as_json:
        payload = summary(ev)
        payload["trace"] = steps(ev)
        payload["ledger"] = ev.ledger_entries
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        sys.stdout.write(render(ev))
    return 0 if ev.journal != BROKEN and ev.ledger != BROKEN else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory.runner.replay",
                                     description="Offline decision trace of a finished run.")
    parser.add_argument("run_id", nargs="?", default=None,
                        help="run id, i.e. a directory name under evidence/runs/")
    parser.add_argument("--dir", dest="evidence_dir", default="evidence/runs")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--list", action="store_true", help="list replayable runs")
    args = parser.parse_args(argv)
    return replay_cli(args.run_id, evidence_dir=args.evidence_dir,
                      as_json=args.json, do_list=args.list)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
