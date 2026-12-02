"""G4b shadow-period auditor — `python3 -m factory.shadowaudit` (plan-06 §5).

During G4b's shadow week the vm/k8s profiles run `policy_backend: shadow`:
the JSON engine decides, the real `opa` is asked, and every disagreement is
evidence (R-021). The cutover gate is two artifacts — the equivalence
matrix at 100% (`make policy-equivalence`) AND a zero-disagreement window
(this tool).

What it scans: every run dir under the evidence dir, for the disagreement
ledger events `runner._drain_policy_disagreements` writes (kind=policy,
outcome=disagreement, backend=shadow), and the run window from each
`state.json` (`started_at`, with the run-dir timestamp as fallback).

Verdicts:
  READY-FOR-CUTOVER  zero disagreements, and the observed window spans
                     `--days` (default 7) — the calendar gate is met
  DISAGREEMENTS-FOUND  named in the artifact, each with run/stage/effects
  TOO-EARLY          zero disagreements so far, window still short (days left)
  NO-RUNS            the window holds no runs — nothing was proven either way

Honest limits, named in the artifact itself:
- The tool proves zero disagreement EVENTS in the evidence. That the
  profiles actually ran `policy_backend: shadow` during the window is the
  operator's attestation — commit the flipped profiles so the git history
  carries it.
- Agreement records nothing (by design), so runs are the denominator: a
  window with no runs proves nothing (NO-RUNS), never READY.
- The window is measured oldest->newest run start; sparse runs are reported
  as-is (the timestamps are the evidence, the span is the claim).

Artifact: `evidence/live/g4b-shadow-audit-<UTC>.json` (atomic write).
Exit codes: 0 = READY-FOR-CUTOVER; 1 = anything else (the board stays open).

Usage:
    python3 -m factory.shadowaudit                     # last 7 days
    python3 -m factory.shadowaudit --days 7 --evidence-dir evidence/runs
    python3 -m factory.shadowaudit --json              # machine-readable
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

#: The ledger event shape `_drain_policy_disagreements` writes.
DISAGREEMENT_KIND = "policy"
DISAGREEMENT_OUTCOME = "disagreement"

_DIR_TS_RE = re.compile(r"-(\d{8})-(\d{6})(?:-[0-9a-f]{6})?$")

VERDICT_READY = "READY-FOR-CUTOVER"
VERDICT_DISAGREEMENTS = "DISAGREEMENTS-FOUND"
VERDICT_TOO_EARLY = "TOO-EARLY"
VERDICT_NO_RUNS = "NO-RUNS"


def _parse_started(run_dir: str) -> datetime | None:
    """The run's start time: state.json first, the run-dir timestamp second
    (run ids embed UTC), never guessed beyond those two."""
    state_path = os.path.join(run_dir, "state.json")
    try:
        with open(state_path, encoding="utf-8") as fh:
            raw = json.load(fh).get("started_at")
        if raw:
            dt = datetime.fromisoformat(str(raw))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        pass
    m = _DIR_TS_RE.search(os.path.basename(run_dir))
    if m:
        try:
            return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S") \
                .replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _disagreements(run_dir: str) -> list[dict]:
    """The disagreement ledger entries of one run (torn tail ends the read —
    the chain's own rule)."""
    out: list[dict] = []
    path = os.path.join(run_dir, "ledger.jsonl")
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    break
                if (isinstance(ev, dict)
                        and ev.get("kind") == DISAGREEMENT_KIND
                        and ev.get("outcome") == DISAGREEMENT_OUTCOME):
                    payload = ev.get("payload") or {}
                    out.append({
                        "run_id": ev.get("run_id"),
                        "stage": ev.get("stage"),
                        "json_effect": payload.get("json_effect"),
                        "opa_effect": payload.get("opa_effect"),
                    })
    except OSError:
        pass
    return out


def audit(evidence_dir: str, days: int = 7,
          now: datetime | None = None) -> dict:
    """The audit as a pure function (tests inject `now`; main writes the
    artifact). Returns the artifact payload."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    if not os.path.isdir(evidence_dir):
        runs: list[tuple[str, datetime]] = []
    else:
        runs = []
        for name in sorted(os.listdir(evidence_dir)):
            run_dir = os.path.join(evidence_dir, name)
            if not os.path.isdir(run_dir) or not name.startswith("run-"):
                continue
            started = _parse_started(run_dir)
            if started is not None:
                runs.append((name, started))
    in_window = [(n, t) for n, t in runs if t >= cutoff]
    detail: list[dict] = []
    for name, _t in in_window:
        for ev in _disagreements(os.path.join(evidence_dir, name)):
            detail.append({"run_dir": name, **ev})

    if not in_window:
        verdict = VERDICT_NO_RUNS
        period_days = 0.0
        oldest = newest = None
    else:
        oldest = min(t for _n, t in in_window)
        newest = max(t for _n, t in in_window)
        period_days = (newest - oldest).total_seconds() / 86400.0
        if detail:
            verdict = VERDICT_DISAGREEMENTS
        elif period_days >= days:
            verdict = VERDICT_READY
        else:
            verdict = VERDICT_TOO_EARLY

    payload = {
        "artifact": "g4b-shadow-audit",
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "evidence_dir": evidence_dir,
        "window_days": days,
        "runs_total": len(runs),
        "runs_scanned": len(in_window),
        "disagreements": len(detail),
        "detail": detail,
        "oldest_run": oldest.isoformat() if oldest else None,
        "newest_run": newest.isoformat() if newest else None,
        "period_days": round(period_days, 2),
        "days_remaining": (max(0.0, days - period_days)
                           if in_window and not detail else 0.0),
        "verdict": verdict,
        "attestation": (
            "this tool proves zero disagreement EVENTS in the evidence; that "
            "the profiles ran policy_backend=shadow during the window is the "
            "operator's attestation — commit the flipped profiles so the git "
            "history carries it"),
        "precondition": (
            "cutover ALSO requires the equivalence artifact at 100%: run "
            "`make policy-equivalence` (factory.g4verify checks both)"),
    }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shadow-audit",
        description="G4b: audit the shadow period for zero disagreements "
                    "over the cutover window; writes an evidence/live "
                    "artifact.")
    parser.add_argument("--evidence-dir", default="evidence/runs")
    parser.add_argument("--days", type=int, default=7,
                        help="cutover window in days (default 7)")
    parser.add_argument("--out-dir", default=os.path.join("evidence", "live"))
    parser.add_argument("--json", action="store_true",
                        help="print the artifact JSON to stdout as well")
    args = parser.parse_args(argv)

    payload = audit(args.evidence_dir, days=args.days)
    generated = datetime.now(timezone.utc)
    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(
        args.out_dir,
        f"g4b-shadow-audit-{generated.strftime('%Y%m%d-%H%M%S')}.json")
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, out_path)

    print(f"shadow-audit: {payload['verdict']} — "
          f"{payload['runs_scanned']} run(s) in the {args.days}-day window, "
          f"{payload['disagreements']} disagreement(s), "
          f"window spans {payload['period_days']} day(s)")
    if payload["detail"]:
        for d in payload["detail"][:10]:
            print(f"  {d['run_dir']} [{d.get('stage')}] "
                  f"json={d.get('json_effect')} opa={d.get('opa_effect')}",
                  file=sys.stderr)
    print(f"artifact: {out_path}")
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload["verdict"] == VERDICT_READY else 1


if __name__ == "__main__":
    sys.exit(main())