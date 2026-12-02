"""`python3 -m factory.evals` — score the frozen case set, A/B two revisions.

The honest framing, printed with the results because it is the whole point:

- A case is a **frozen run** plus checks that run never saw. Scoring it answers
  "does this evidence still satisfy the contract?" — the regression gate for a
  harness change.
- It does **not** answer "is the model better?" That needs fresh runs per case,
  which need an API key and money. `--candidate` is the door for that: point it
  at a directory holding new evidence for the same cases and both are compared
  check by check, with token/cost/round deltas reported and never folded into
  the verdict. A case directory holding several attempts gives a distribution
  (`pass@1`, `pass@k`, spread) rather than one sample.
- `--compare A B` does that for two *revisions* at once, over the whole set.

Exit codes: 0 every case passed (and the baseline matched), 1 a case failed,
drifted from the baseline, or regressed, 2 the run itself was unusable (bad case
file, no such directory).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

from ..runner import replay
from .case import SPEC_VERSION, CaseError, digest_run, load_cases
from .score import (AttemptSet, aggregate, aggregate_attempts, delta, score_case,
                    strict)

DEFAULT_CASES = "evals/cases"
DEFAULT_BASELINE = "evals/baseline.json"
DEFAULT_EVIDENCE = "evidence/runs"


# ----------------------------------------------------------------------
# evidence resolution: one run dir, or several attempts of one case
# ----------------------------------------------------------------------
def attempt_dirs(root: str, case_id: str, run_id: str) -> list[str]:
    """Every attempt directory for a case under `root`.

    Accepted layouts, in order:

    - `<root>/<case-id>/` (a run dir, or a directory of attempt dirs)
    - `<root>/<run-id>/` (evidence named the way the case names it)

    Anything else is "not run", which fails — a case that passes because nothing
    was executed is the one result this harness must be unable to produce.
    """
    for name in (case_id, run_id):
        base = os.path.join(root, name)
        if not os.path.isdir(base):
            continue
        if os.path.exists(os.path.join(base, "state.json")):
            return [base]
        attempts = sorted(path for path in glob.glob(os.path.join(base, "*"))
                          if os.path.isdir(path)
                          and os.path.exists(os.path.join(path, "state.json")))
        if attempts:
            return attempts
    return []


def score_group(case, root: str | None) -> AttemptSet:
    """Score one case against its frozen run, or against attempts under `root`."""
    if root is None:
        return AttemptSet(case.case_id, [score_case(case)])
    dirs = attempt_dirs(root, case.case_id, case.run_id)
    return AttemptSet(case.case_id, [score_case(case, run_dir=path) for path in dirs])


# ----------------------------------------------------------------------
# baseline
# ----------------------------------------------------------------------
def _baseline_from(groups: list[AttemptSet], totals: dict) -> dict:
    cases = {}
    for group in groups:
        frozen = group.attempts[0] if group.attempts else None
        if frozen is None:
            continue
        cases[group.case_id] = {
            "run_id": frozen.run_id,
            "passed": frozen.passed,
            "skipped": frozen.skipped,
            "checks": {c.name: c.status for c in frozen.checks},
            "metrics": {k: v for k, v in frozen.metrics.items() if k != "stages"},
        }
    return {"spec_version": SPEC_VERSION, "totals": totals, "cases": cases}


def _drift(baseline: dict, groups: list[AttemptSet]) -> list[str]:
    """Where the current scoring disagrees with the recorded baseline.

    Split into kinds because they mean different things: a spec change is
    expected work, an evidence change means the fixture moved, a verdict change
    means the harness judges differently — and none of them is allowed to be a
    quiet green.
    """
    problems: list[str] = []
    if baseline.get("spec_version") != SPEC_VERSION:
        problems.append(f"spec version {baseline.get('spec_version')} on disk, "
                        f"{SPEC_VERSION} in code — re-record the baseline")
    recorded = baseline.get("cases") or {}
    current = {g.case_id: (g.attempts[0] if g.attempts else None) for g in groups}
    for case_id in sorted(set(recorded) - set(current)):
        problems.append(f"{case_id}: in the baseline, no longer a case")
    for case_id in sorted(set(current) - set(recorded)):
        problems.append(f"{case_id}: new case, not in the baseline")
    for case_id in sorted(set(current) & set(recorded)):
        was, now = recorded[case_id], current[case_id]
        if now is None:
            problems.append(f"{case_id}: no evidence to score")
            continue
        if was.get("run_id") != now.run_id:
            problems.append(f"{case_id}: run {was.get('run_id')} → {now.run_id}")
            continue
        checks_now = {c.name: c.status for c in now.checks}
        for name in sorted(set(was.get("checks") or {}) | set(checks_now)):
            if (was.get("checks") or {}).get(name) != checks_now.get(name):
                problems.append(f"{case_id}: check {name} "
                                f"{(was.get('checks') or {}).get(name)} → {checks_now.get(name)}")
        for key, value in (was.get("metrics") or {}).items():
            if key in ("duration_seconds", "cost_usd_estimated", "budget_status"):
                continue      # wall clock, rate-table and meter drift are not judgements
            if now.metrics.get(key) != value:
                problems.append(f"{case_id}: {key} {value} → {now.metrics.get(key)}")
    return problems


# ----------------------------------------------------------------------
# rendering
# ----------------------------------------------------------------------
def _money(value) -> str:
    return "—" if value is None else f"${value:.4f}"


def _signed(before, after, unit: str = "") -> str:
    if before is None or after is None:
        return "—"
    change = after - before
    sign = "+" if change > 0 else ""
    if unit == "$":
        return f"{sign}{change:.4f}"
    if isinstance(change, float):
        return f"{sign}{change:,.1f}"
    return f"{sign}{change:,}"


def _table(groups: list[AttemptSet], strict_skips: bool) -> list[str]:
    lines = ["| case | run | k | pass | tokens | cost | rounds | failed checks |",
             "|---|---|---|---|---|---|---|---|"]
    for group in groups:
        frozen = group.attempts[0] if group.attempts else None
        if frozen is None:
            lines.append(f"| `{group.case_id}` | — | 0 | not run | — | — | — | no evidence |")
            continue
        verdict = ("pass" if frozen.passed else ("error" if frozen.error else "FAIL"))
        if group.k > 1:
            verdict = f"{group.passes}/{group.k}"
        elif frozen.passed and strict_skips and frozen.skipped:
            verdict = "FAIL (skip)"
        failed = ", ".join(c.name for c in frozen.failures) or ("—" if not frozen.error else "unusable")
        tokens = frozen.metrics.get("tokens")
        lines.append(
            f"| `{group.case_id}` | `{frozen.run_id}` | {group.k} | {verdict} | "
            f"{'—' if tokens is None else f'{tokens:,}'} | "
            f"{_money(frozen.metrics.get('cost_usd'))} | "
            f"{frozen.metrics.get('fix_rounds', '—')} | {failed} |")
    return lines


def _problems(groups: list[AttemptSet]) -> list[str]:
    out: list[str] = []
    for group in groups:
        for attempt in group.attempts:
            if attempt.error:
                out.append(f"- `{group.case_id}` ({attempt.run_id}) — {attempt.error}")
            for check in attempt.failures:
                out.append(f"- `{group.case_id}` ({attempt.run_id}) — {check.name}: {check.detail}")
    return out


def _skips(groups: list[AttemptSet]) -> list[str]:
    """Skips, grouped by reason.

    Listing the same "no ceiling in the case" eleven times buries the two skips
    that mean something (a simulated clock, a missing digest), so identical
    reasons collapse to one line naming the cases.
    """
    buckets: dict[tuple[str, str], list[str]] = {}
    for group in groups:
        seen: set[str] = set()
        for attempt in group.attempts:
            for check in attempt.checks:
                if check.status != "skip" or check.name in seen:
                    continue
                seen.add(check.name)
                buckets.setdefault((check.name, check.detail), []).append(group.case_id)
    out: list[str] = []
    for (name, detail), case_ids in sorted(buckets.items()):
        cases = sorted(set(case_ids))
        if len(cases) == 1:
            out.append(f"- `{cases[0]}` — {name}: {detail}")
        else:
            shown = ", ".join(f"`{c}`" for c in cases[:3])
            more = f" (+{len(cases) - 3} more)" if len(cases) > 3 else ""
            out.append(f"- {name}: {detail} — {len(cases)} case(s): {shown}{more}")
    return out


def _render(groups: list[AttemptSet], totals: dict, drift: list[str], baseline_state: str,
            strict_skips: bool) -> str:
    head = (f"evals: {totals['cases']} case(s) · {totals['attempts']} attempt(s) · "
            f"pass@1 {totals['passes']}/{totals['attempts']} "
            f"({totals['pass_at_1'] * 100:.0f}%) · pass@k {totals['solved']}/{totals['cases']} "
            f"({totals['pass_at_k'] * 100:.0f}%) · {totals['tokens']:,} tokens · "
            f"${totals['cost_usd']:.4f}")
    if totals["cost_usd_estimated"]:
        head += f" (${totals['cost_usd_estimated']:.4f} estimated)"
    lines = [head, ""] + _table(groups, strict_skips)
    problems = _problems(groups)
    if problems:
        lines += ["", "what failed:"] + problems
    skips = _skips(groups)
    if skips:
        lines += ["", "skipped (not counted as passes" + (", and failing this run)" if strict_skips else ")")] + skips
    lines += ["", f"baseline: {baseline_state}"]
    lines += [f"  !! {problem}" for problem in drift]
    lines += ["", "scored from recorded evidence: this measures the harness against its own "
                  "contract, not a model's skill. Fresh evidence per case is what --candidate "
                  "is for."]
    return "\n".join(lines)


def _render_candidate(groups: list[AttemptSet], cand_groups: list[AttemptSet]) -> list[str]:
    lines = ["", "| case | frozen | candidates | k | pass@1 | pass@k | ↑ tokens | ↑ cost | ↑ rounds | verdict |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for frozen_group, cand in zip(groups, cand_groups):
        frozen = frozen_group.attempts[0] if frozen_group.attempts else None
        first = cand.attempts[0] if cand.attempts else None
        before = "pass" if frozen and frozen.passed else ("FAIL" if frozen else "—")
        if not cand.attempts:
            after = "not run"
        elif cand.k > 1:
            after = f"{cand.passes}/{cand.k}"
        else:
            after = "pass" if cand.attempts[0].passed else "FAIL"
        verdict = "—"
        if first is not None and frozen is not None:
            diff = delta(frozen, first)
            verdict = diff["verdict"]
        lines.append(
            f"| `{cand.case_id}` | {before} | {after} | {cand.k} | "
            f"{cand.passes}/{cand.k} | {'yes' if cand.pass_at_k else 'no'} | "
            f"{_signed(frozen.metrics.get('tokens') if frozen else None, first.metrics.get('tokens') if first else None)} | "
            f"{_signed(frozen.metrics.get('cost_usd') if frozen else None, first.metrics.get('cost_usd') if first else None, '$')} | "
            f"{_signed(frozen.metrics.get('fix_rounds') if frozen else None, first.metrics.get('fix_rounds') if first else None)} | "
            f"{verdict} |")
    return lines


def _render_compare(label_a: str, a_groups: list[AttemptSet], label_b: str,
                    b_groups: list[AttemptSet], totals: dict) -> str:
    lines = [f"compare: {label_a} vs {label_b} over {totals['a']['cases']} case(s)", "",
             "| case | A | B | A tokens | B tokens | A cost | B cost | A rounds | B rounds |",
             "|---|---|---|---|---|---|---|---|---|"]
    for a_group, b_group in zip(a_groups, b_groups):
        a_first = a_group.attempts[0] if a_group.attempts else None
        b_first = b_group.attempts[0] if b_group.attempts else None

        def verdict(attempt) -> str:
            return "not run" if attempt is None else ("pass" if attempt.passed else "FAIL")

        def cell(group, key, fmt) -> str:
            """Mean over attempts, labelled when k > 1: the mean of one sample is
            just that sample, and pretending otherwise would hide variance."""
            values = [a.metrics.get(key) for a in group.attempts]
            numbers = [v for v in values if isinstance(v, (int, float))]
            if not numbers:
                return "—"
            mean = sum(numbers) / len(numbers)
            shown = fmt(mean)
            return f"{shown} (k={group.k})" if group.k > 1 else shown

        lines.append(
            f"| `{a_group.case_id}` | {verdict(a_first)} | {verdict(b_first)} | "
            f"{cell(a_group, 'tokens', lambda v: f'{v:,.0f}')} | "
            f"{cell(b_group, 'tokens', lambda v: f'{v:,.0f}')} | "
            f"{cell(a_group, 'cost_usd', _money)} | {cell(b_group, 'cost_usd', _money)} | "
            f"{cell(a_group, 'fix_rounds', lambda v: f'{v:.1f}')} | "
            f"{cell(b_group, 'fix_rounds', lambda v: f'{v:.1f}')} |")
    a, b = totals["a"], totals["b"]
    lines += ["",
              f"- {label_a}: pass@1 {a['pass_at_1'] * 100:.0f}% · pass@k {a['pass_at_k'] * 100:.0f}% · "
              f"{a['tokens']:,} tokens · ${a['cost_usd']:.4f} · per solved case "
              f"{_money(a['cost_per_solved_case_usd'])}",
              f"- {label_b}: pass@1 {b['pass_at_1'] * 100:.0f}% · pass@k {b['pass_at_k'] * 100:.0f}% · "
              f"{b['tokens']:,} tokens · ${b['cost_usd']:.4f} · per solved case "
              f"{_money(b['cost_per_solved_case_usd'])}",
              "",
              "Deltas are reported, never scored: cheaper is not better unless it still passes."]
    return "\n".join(lines)


def _render_coverage(groups: list[AttemptSet], evidence_dir: str) -> str:
    """What the case set covers, and what evidence exists unclaimed."""
    behaviours: dict[str, list[str]] = {}
    covered_runs: set[str] = set()
    for group in groups:
        attempt = group.attempts[0] if group.attempts else None
        if attempt is None:
            continue
        covered_runs.add(attempt.run_id)
        metrics = attempt.metrics
        key = (f"{metrics.get('outcome')} · "
               f"{'pr' if metrics.get('pr') is not None else 'no-pr'} · "
               f"{str(metrics.get('integrity', '')).split(' / ')[0].replace('journal ', '')}")
        behaviours.setdefault(key, []).append(group.case_id)

    unclaimed: dict[str, list[str]] = {}
    total = 0
    for run_id, summary, error in _evidence_summaries(evidence_dir):
        total += 1
        if run_id in covered_runs:
            continue
        if error:
            unclaimed.setdefault("unusable evidence", []).append(run_id)
            continue
        key = (f"{summary['outcome']} · "
               f"{'pr' if summary['pr'] else 'no-pr'} · "
               f"{summary['integrity']}")
        unclaimed.setdefault(key, []).append(run_id)

    lines = [f"coverage: {len(groups)} case(s) over {len(behaviours)} behaviour(s) · "
             f"{total} run(s) in {evidence_dir}, {sum(len(v) for v in unclaimed.values())} unclaimed",
             "", "| behaviour | cases |", "|---|---|"]
    for key in sorted(behaviours):
        lines.append(f"| {key} | {', '.join('`' + c + '`' for c in sorted(behaviours[key]))} |")
    if unclaimed:
        lines += ["", "unclaimed evidence (a case is cheap; here is what has none):"]
        for key in sorted(unclaimed):
            runs = sorted(unclaimed[key])
            shown = ", ".join(f"`{r}`" for r in runs[:4])
            more = f" (+{len(runs) - 4} more)" if len(runs) > 4 else ""
            lines.append(f"- {key} — {len(runs)} run(s): {shown}{more}")
    else:
        lines += ["", "every run in the evidence directory is claimed by a case"]
    return "\n".join(lines)


def _evidence_summaries(evidence_dir: str):
    for state_path in sorted(glob.glob(os.path.join(evidence_dir, "*", "state.json"))):
        run_dir = os.path.dirname(state_path)
        run_id = os.path.basename(run_dir)
        try:
            summary = replay.summary(replay.load(run_id, evidence_dir))
        except replay.ReplayError as exc:
            yield run_id, None, str(exc)
            continue
        yield run_id, {"outcome": summary["outcome"],
                       "pr": summary["ticket"] is not None and bool(
                           json.load(open(os.path.join(run_dir, "state.json"),
                                          encoding="utf-8")).get("pr")),
                       "integrity": summary["integrity"]["journal"]}, None


# ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory.evals", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", default=DEFAULT_CASES, help=f"case directory (default {DEFAULT_CASES})")
    parser.add_argument("--case", default=None, help="score one case id only")
    parser.add_argument("--json", action="store_true", help="machine-readable (stable keys)")
    parser.add_argument("--strict-skips", action="store_true",
                        help="a skipped check fails its case (no-excuses green)")
    parser.add_argument("--baseline", default=DEFAULT_BASELINE,
                        help=f"recorded baseline to compare against (default {DEFAULT_BASELINE})")
    parser.add_argument("--record-baseline", nargs="?", const=DEFAULT_BASELINE, default=None,
                        metavar="PATH", help=f"write the baseline (default {DEFAULT_BASELINE})")
    parser.add_argument("--candidate", default=None, metavar="DIR",
                        help="A/B: new evidence for the same cases (<DIR>/<case-id>/ with one "
                             "run or several attempt dirs, or <DIR>/<run-id>/)")
    parser.add_argument("--compare", nargs=2, default=None, metavar=("REV_A", "REV_B"),
                        help="cross-revision: score two evidence sets over the whole case set")
    parser.add_argument("--coverage", action="store_true",
                        help="behaviours the case set covers + evidence no case claims")
    parser.add_argument("--evidence", default=DEFAULT_EVIDENCE,
                        help=f"evidence directory for --coverage (default {DEFAULT_EVIDENCE})")
    parser.add_argument("--digest", action="append", default=None, metavar="RUN_DIR",
                        help="print the fixture digest for a run directory (case authoring)")
    args = parser.parse_args(argv)

    if args.digest:
        for run_dir in args.digest:
            if not os.path.isdir(run_dir):
                print(f"evals: not a directory: {run_dir}", file=sys.stderr)
                return 2
            print(f"{os.path.basename(run_dir.rstrip(os.sep))}  {digest_run(run_dir)}")
        return 0

    try:
        cases = load_cases(args.cases)
    except CaseError as exc:
        print(f"evals: {exc}", file=sys.stderr)
        return 2
    if args.case:
        cases = [c for c in cases if c.case_id == args.case]
        if not cases:
            print(f"evals: no case named {args.case!r} in {args.cases}", file=sys.stderr)
            return 2

    if args.coverage:
        groups = [score_group(case, None) for case in cases]
        print(_render_coverage(groups, args.evidence))
        return 0

    # --- candidate / compare ----------------------------------------------
    for root in [args.candidate] + (list(args.compare) if args.compare else []):
        if root and not os.path.isdir(root):
            print(f"evals: no such evidence directory: {root}", file=sys.stderr)
            return 2

    if args.compare:
        a_root, b_root = args.compare
        a_groups = [score_group(case, a_root) for case in cases]
        b_groups = [score_group(case, b_root) for case in cases]
        totals = {"a": aggregate_attempts(a_groups), "b": aggregate_attempts(b_groups)}
        if args.json:
            print(json.dumps({"spec_version": SPEC_VERSION, "compare": {
                "a": {"dir": a_root, "totals": totals["a"],
                      "cases": [g.as_dict() for g in a_groups]},
                "b": {"dir": b_root, "totals": totals["b"],
                      "cases": [g.as_dict() for g in b_groups]}}}, indent=2, sort_keys=True))
        else:
            print(_render_compare(a_root, a_groups, b_root, b_groups, totals))
        # A revision that fails a contract is a finding, whichever side it is on.
        failed = [g for g in a_groups + b_groups if not g.pass_at_k]
        return 1 if failed else 0

    groups = [score_group(case, None) for case in cases]
    totals = aggregate_attempts(groups, strict_skips=args.strict_skips)

    failures = [g for g in groups if not g.pass_at_k or (args.strict_skips and g.attempts
                                                         and g.attempts[0].skipped)]
    if any(a.error for g in groups for a in g.attempts):
        failures = groups   # unusable evidence means nothing here is a verdict

    baseline_state = "none recorded"
    drift: list[str] = []
    if args.record_baseline:
        path = args.record_baseline
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(_baseline_from(groups, totals), fh, indent=2, sort_keys=True)
            fh.write("\n")
        baseline_state = f"recorded → {path}"
        if not args.json:
            print(f"evals: baseline written to {path} "
                  f"({len(groups)} case(s), spec v{SPEC_VERSION})")
    elif os.path.exists(args.baseline):
        try:
            with open(args.baseline, encoding="utf-8") as fh:
                baseline = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"evals: baseline unusable ({args.baseline}): {exc}", file=sys.stderr)
            return 2
        drift = _drift(baseline, groups)
        baseline_state = ("matches" if not drift else
                          f"DRIFTED from {args.baseline} ({len(drift)} difference(s))")
    else:
        baseline_state = f"none at {args.baseline} (score it, then --record-baseline)"

    cand_groups: list[AttemptSet] = []
    if args.candidate:
        cand_groups = [score_group(case, args.candidate) for case in cases]

    if args.json:
        payload = {
            "spec_version": SPEC_VERSION,
            "totals": totals,
            "cases": sorted((g.as_dict() for g in groups), key=lambda c: c["case"]),
            "baseline": {"path": args.baseline, "state": baseline_state, "drift": drift},
        }
        if args.candidate:
            payload["candidate"] = {
                "dir": args.candidate,
                "totals": aggregate_attempts([AttemptSet(g.case_id, g.attempts)
                                              for g in cand_groups if True]),
                "cases": [g.as_dict() for g in cand_groups],
            }
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        text = _render(groups, totals, drift, baseline_state, args.strict_skips)
        if cand_groups:
            text += "\n" + "\n".join(_render_candidate(groups, cand_groups))
        print(text)

    if any(a.error for g in groups for a in g.attempts) or failures or drift:
        return 1
    if args.candidate and any(not g.pass_at_k for g in cand_groups):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
