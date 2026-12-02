"""KPI extraction from `evidence/runs/` — the factory observes itself.

Frontier gap #2 (nobody monitors the *factory*): this module turns run
artifacts into the KPI table — gate pass rate, human-intervention rate, fix-round
distribution, findings per run, and cost. Read-only over evidence; writes
nothing but its own output.

Cost comes from `state.json`'s budget snapshot, not from `telemetry`: telemetry
is the agent's last reported usage (it was overwritten per stage, so summing it
undercounted every multi-stage run), while the budget meter accumulates every
charge and marks how each was priced. `cost_per_done_run` is the honest
denominator: a run that reached `agent-done` opened a PR — whether a human
merged it is a forge fact this module cannot see, so it is not called
"cost per merged PR".

Usage:
    python3 -m factory.kpi                       # markdown table from evidence/runs
    python3 -m factory.kpi --json                # machine-readable (status page input)
    python3 -m factory.kpi --evidence-dir <dir>
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
from typing import Any

OUTCOME_DONE = "agent-done"
OUTCOME_HELP = "agent-needs-help"
OUTCOME_STUCK = "agent-stuck"

_FIX_ROUND_RE = re.compile(r"\*\*fix_round_(\d+)\*\*")
_FINDINGS_RE = re.compile(r"findings=(\d+)")
_BLOCKERS_RE = re.compile(r"open High/Medium blockers=(\d+)")


def collect(evidence_dir: str = "evidence/runs") -> dict[str, Any]:
    runs: list[dict] = []
    for state_path in sorted(glob.glob(os.path.join(evidence_dir, "*", "state.json"))):
        run_dir = os.path.dirname(state_path)
        try:
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue  # unreadable evidence is recorded as absent, never guessed
        log_path = os.path.join(run_dir, "run-log.md")
        log_text = ""
        try:
            with open(log_path, encoding="utf-8") as fh:
                log_text = fh.read()
        except OSError:
            pass
        fix_rounds = sorted({int(m) for m in _FIX_ROUND_RE.findall(log_text)})
        findings = [int(m) for m in _FINDINGS_RE.findall(log_text)]
        blockers = [int(m) for m in _BLOCKERS_RE.findall(log_text)]
        budget = state.get("budget") or {}
        telemetry = state.get("telemetry") or {}
        try:
            cost = float(budget.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            cost = 0.0
        if not cost:  # older evidence, or a profile with no rate table
            try:
                cost = float(telemetry.get("cost_usd") or 0.0)
            except (TypeError, ValueError):
                cost = 0.0
        try:
            estimated = float(budget.get("cost_usd_estimated") or 0.0)
        except (TypeError, ValueError):
            estimated = 0.0
        runs.append({
            "run_id": state.get("run_id", os.path.basename(run_dir)),
            "outcome": state.get("outcome", "unknown"),
            "cost_usd": round(cost, 6),
            "cost_usd_estimated": round(min(estimated, cost), 6),
            "spent_tokens": int(budget.get("spent_tokens") or 0),
            "stages": sorted(state.get("stages", {})),
            "fix_rounds": fix_rounds,
            "max_findings_seen": max(findings) if findings else 0,
            "max_open_blockers": max(blockers) if blockers else 0,
            "telemetry": telemetry,
        })

    total = len(runs)
    done = sum(1 for r in runs if r["outcome"] == OUTCOME_DONE)
    help_ = sum(1 for r in runs if r["outcome"] == OUTCOME_HELP)
    stuck = sum(1 for r in runs if r["outcome"] == OUTCOME_STUCK)
    decided = done + help_ + stuck
    fix_round_hist: dict[int, int] = {}
    for r in runs:
        if r["fix_rounds"]:
            fix_round_hist[max(r["fix_rounds"])] = fix_round_hist.get(max(r["fix_rounds"]), 0) + 1
    tokens_in = sum(int(r["telemetry"].get("input_tokens", 0) or 0) for r in runs)
    tokens_out = sum(int(r["telemetry"].get("output_tokens", 0) or 0) for r in runs)
    cost = sum(float(r["cost_usd"]) for r in runs)
    estimated = sum(float(r["cost_usd_estimated"]) for r in runs)
    spent_tokens = sum(int(r["spent_tokens"]) for r in runs)

    return {
        "total_runs": total,
        "by_outcome": {OUTCOME_DONE: done, OUTCOME_HELP: help_, OUTCOME_STUCK: stuck},
        "gate_pass_rate": round(done / decided, 3) if decided else None,
        "human_intervention_rate": round((help_ + stuck) / decided, 3) if decided else None,
        "fix_round_distribution": {str(k): v for k, v in sorted(fix_round_hist.items())},
        "findings_total": sum(r["max_findings_seen"] for r in runs),
        "cost": {
            "total_usd": round(cost, 4),
            # the portion that is a rate-table estimate rather than a number the
            # agent reported — stated separately so a priced run is not read as
            # a measured one
            "estimated_usd": round(estimated, 4),
            "measured_usd": round(cost - estimated, 4),
            "per_run_usd": round(cost / total, 4) if total else None,
            "per_done_run_usd": round(cost / done, 4) if done else None,
            "spent_tokens": spent_tokens,
        },
        "telemetry": {"input_tokens": tokens_in, "output_tokens": tokens_out,
                      "cost_usd": round(cost, 4)},
        "runs": runs,
    }


def format_markdown(k: dict[str, Any]) -> str:
    def pct(x: float | None) -> str:
        return f"{x * 100:.0f}%" if x is not None else "n/a"

    def usd(x: float | None) -> str:
        return f"${x:.2f}" if x is not None else "n/a"
    lines = [
        "# Factory KPIs",
        "",
        f"- Runs: **{k['total_runs']}**  "
        f"(done {k['by_outcome']['agent-done']} · needs-help {k['by_outcome']['agent-needs-help']} "
        f"· stuck {k['by_outcome']['agent-stuck']})",
        f"- Gate pass rate: **{pct(k['gate_pass_rate'])}**",
        f"- Human-intervention rate: **{pct(k['human_intervention_rate'])}** "
        "(escalations are the system working, not failing)",
        f"- Findings seen (max per run, summed): **{k['findings_total']}**",
        f"- Fix-round distribution: "
        + (", ".join(f"{v} run(s) peaked at round {r}" for r, v in k["fix_round_distribution"].items())
           or "none"),
        f"- Telemetry: {k['telemetry']['input_tokens']} in / "
        f"{k['telemetry']['output_tokens']} out tokens, ${k['telemetry']['cost_usd']}",
        f"- Cost: **${k['cost']['total_usd']}** total "
        f"(measured ${k['cost']['measured_usd']} + estimated ${k['cost']['estimated_usd']}) · "
        f"per run {usd(k['cost']['per_run_usd'])} · "
        f"per opened PR {usd(k['cost']['per_done_run_usd'])}",
        "",
        "| run | outcome | fix rounds | max findings | tokens | cost |",
        "|---|---|---|---|---|---|",
    ]
    for r in k["runs"]:
        lines.append(f"| `{r['run_id']}` | {r['outcome']} | "
                     f"{','.join(map(str, r['fix_rounds'])) or '—'} | {r['max_findings_seen']} | "
                     f"{r['spent_tokens']} | {usd(r['cost_usd'])} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory.kpi", description=__doc__)
    parser.add_argument("--evidence-dir", default="evidence/runs")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    k = collect(args.evidence_dir)
    print(json.dumps(k, indent=2) if args.json else format_markdown(k))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
