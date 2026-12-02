"""`python3 -m factory.evals` — score the frozen case set, and A/B two runs of it.

The honest framing, printed with the results because it is the whole point:

- A case is a **frozen run** plus checks that run never saw. Scoring it answers
  "does this evidence still satisfy the contract?" — the regression gate for a
  harness change.
- It does **not** answer "is the model better?" That needs a fresh run per case,
  which needs an API key and money. `--candidate` is the door for that: point it
  at a directory holding new evidence for the same cases and the two are
  compared check by check, with token/cost/round deltas reported and never
  folded into the verdict.

Exit codes: 0 every case passed (and the baseline matched), 1 a case failed,
drifted from the baseline, or regressed under `--candidate`, 2 the run itself
was unusable (bad case file, no such directory).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .case import SPEC_VERSION, CaseError, digest_run, load_cases
from .score import aggregate, delta, score_case

DEFAULT_CASES = "evals/cases"
DEFAULT_BASELINE = "evals/baseline.json"


def _baseline_from(results: list, totals: dict) -> dict:
    return {
        "spec_version": SPEC_VERSION,
        "totals": totals,
        "cases": {
            r.case_id: {
                "run_id": r.run_id,
                "passed": r.passed,
                "skipped": r.skipped,
                "checks": {c.name: c.status for c in r.checks},
                "metrics": {k: v for k, v in r.metrics.items() if k != "stages"},
            } for r in results
        },
    }


def _drift(baseline: dict, results: list) -> list[str]:
    """Where the current scoring disagrees with the recorded baseline.

    Split into three kinds because they mean different things: a spec change is
    expected work, an evidence change means the fixture moved, a verdict change
    means the harness (or the run) judges differently — and only the last one is
    allowed to be quiet.
    """
    problems: list[str] = []
    if baseline.get("spec_version") != SPEC_VERSION:
        problems.append(f"spec version {baseline.get('spec_version')} on disk, "
                        f"{SPEC_VERSION} in code — re-record the baseline")
    recorded = baseline.get("cases") or {}
    current = {r.case_id: r for r in results}
    for case_id in sorted(set(recorded) - set(current)):
        problems.append(f"{case_id}: in the baseline, no longer a case")
    for case_id in sorted(set(current) - set(recorded)):
        problems.append(f"{case_id}: new case, not in the baseline")
    for case_id in sorted(set(current) & set(recorded)):
        was, now = recorded[case_id], current[case_id]
        if was.get("run_id") != now.run_id:
            problems.append(f"{case_id}: run {was.get('run_id')} → {now.run_id}")
            continue
        checks_now = {c.name: c.status for c in now.checks}
        for name in sorted(set(was.get("checks") or {}) | set(checks_now)):
            if (was.get("checks") or {}).get(name) != checks_now.get(name):
                problems.append(f"{case_id}: check {name} "
                                f"{(was.get('checks') or {}).get(name)} → {checks_now.get(name)}")
        for key, value in (was.get("metrics") or {}).items():
            if key in ("duration_seconds", "cost_usd_estimated"):
                continue      # wall clock and rate-table drift are not judgements
            if now.metrics.get(key) != value:
                problems.append(f"{case_id}: {key} {value} → {now.metrics.get(key)}")
    return problems


def _render(results: list, totals: dict, drift: list[str], baseline_state: str,
            candidates: list[tuple] | None, strict_skips: bool) -> str:
    lines = [f"evals: {totals['cases']} case(s) · pass@1 {totals['passed']}/{totals['cases']} "
             f"({totals['pass_at_1'] * 100:.0f}%) · {totals['skipped_checks']} skipped check(s)"
             f" · {totals['tokens']:,} tokens · ${totals['cost_usd']:.4f}"
             + (f" (${totals['cost_usd_estimated']:.4f} estimated)"
                if totals["cost_usd_estimated"] else "")]
    lines.append("")
    lines.append("| case | run | verdict | tokens | cost | rounds | failed checks |")
    lines.append("|---|---|---|---|---|---|---|")
    for r in results:
        verdict = "pass" if r.passed else ("error" if r.error else "FAIL")
        if r.passed and strict_skips and r.skipped:
            verdict = "FAIL (skip)"
        failed = ", ".join(c.name for c in r.failures) or ("—" if not r.error else "unusable")
        tokens = r.metrics.get("tokens")
        cost = r.metrics.get("cost_usd")
        lines.append(
            f"| `{r.case_id}` | `{r.run_id}` | {verdict} | "
            f"{'—' if tokens is None else f'{tokens:,}'} | "
            f"{'—' if cost is None else f'${cost:.4f}'} | "
            f"{r.metrics.get('fix_rounds', '—')} | {failed} |")
    problems = [(r.case_id, r.error) for r in results if r.error]
    problems += [(r.case_id, f"{c.name}: {c.detail}") for r in results for c in r.failures]
    if problems:
        lines.append("")
        lines.append("what failed:")
        for case_id, detail in problems:
            lines.append(f"- `{case_id}` — {detail}")
    skipped = [(r.case_id, c.name, c.detail) for r in results for c in r.checks
               if c.status == "skip"]
    if skipped:
        lines.append("")
        lines.append("skipped (not counted as passes"
                     + (", and failing this run)" if strict_skips else ")"))
        for case_id, name, detail in skipped:
            lines.append(f"- `{case_id}` — {name}: {detail}")
    lines.append("")
    lines.append(f"baseline: {baseline_state}")
    if drift:
        for problem in drift:
            lines.append(f"  !! {problem}")
    if candidates:
        lines.append("")
        lines.append("| case | frozen | candidate | ↑ tokens | ↑ cost | ↑ rounds | verdict |")
        lines.append("|---|---|---|---|---|---|---|")
        for frozen, cand, diff in candidates:
            def show(entry):
                return "not run" if entry is None else ("pass" if entry.passed else "FAIL")
            change = diff.get("verdict", "—") if diff else "—"
            cells = []
            for key in ("tokens", "cost_usd", "fix_rounds"):
                before = frozen.metrics.get(key)
                after = None if cand is None else cand.metrics.get(key)
                if before is None or after is None:
                    cells.append("—")
                else:
                    sign = "+" if after - before > 0 else ""
                    cells.append(f"{sign}{after - before}")
            lines.append(f"| `{frozen.case_id}` | {show(frozen)} | {show(cand)} | "
                         + " | ".join(cells) + f" | {change} |")
    lines.append("")
    lines.append("scored from recorded evidence: this measures the harness against its own "
                 "contract, not a model's skill. Fresh evidence per case is what --candidate "
                 "is for.")
    return "\n".join(lines)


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
                        help="A/B: score new evidence for the same cases (<DIR>/<case-id> or "
                             "<DIR>/<run-id>)")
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

    results = [score_case(case) for case in cases]
    totals = aggregate(results, strict_skips=args.strict_skips)

    failures = [r for r in results if not r.passed or (args.strict_skips and r.skipped)]
    if any(r.error for r in results):
        failures = results  # unusable evidence means nothing here is a verdict

    # --- baseline ----------------------------------------------------------
    baseline_state = "none recorded"
    drift: list[str] = []
    if args.record_baseline:
        path = args.record_baseline
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(_baseline_from(results, totals), fh, indent=2, sort_keys=True)
            fh.write("\n")
        baseline_state = f"recorded → {path}"
        if not args.json:
            print(f"evals: baseline written to {path} "
                  f"({len(results)} case(s), spec v{SPEC_VERSION})")
    elif os.path.exists(args.baseline):
        try:
            with open(args.baseline, encoding="utf-8") as fh:
                baseline = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"evals: baseline unusable ({args.baseline}): {exc}", file=sys.stderr)
            return 2
        drift = _drift(baseline, results)
        baseline_state = ("matches" if not drift else
                          f"DRIFTED from {args.baseline} ({len(drift)} difference(s))")
    else:
        baseline_state = f"none at {args.baseline} (score it, then --record-baseline)"

    # --- candidate A/B -----------------------------------------------------
    candidates: list[tuple] = []
    if args.candidate:
        if not os.path.isdir(args.candidate):
            print(f"evals: no such candidate directory: {args.candidate}", file=sys.stderr)
            return 2
        for frozen_case, frozen in zip(cases, results):
            cand_dir = next((os.path.join(args.candidate, name) for name in
                             (frozen_case.case_id, frozen.run_id)
                             if os.path.isdir(os.path.join(args.candidate, name))), None)
            if cand_dir is None:
                candidates.append((frozen, None, None))
                continue
            cand = score_case(frozen_case, run_dir=cand_dir)
            candidates.append((frozen, cand, delta(frozen, cand)))

    if args.json:
        payload = {
            "spec_version": SPEC_VERSION,
            "totals": totals,
            "cases": [r.as_dict() for r in results],
            "baseline": {"path": args.baseline, "state": baseline_state, "drift": drift},
        }
        payload["cases"] = sorted(payload["cases"], key=lambda c: c["case"])
        if args.candidate:
            payload["candidate"] = {
                "dir": args.candidate,
                "cases": [{"case": frozen.case_id,
                           "run_id": None if cand is None else cand.run_id,
                           "passed": None if cand is None else cand.passed,
                           "delta": diff}
                          for frozen, cand, diff in candidates],
            }
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(_render(results, totals, drift, baseline_state,
                      candidates or None, args.strict_skips))

    # A broken fixture or a FAIL is a finding; drift is a review event.
    if any(r.error for r in results) or failures or drift:
        return 1
    if args.candidate and any(c[1] is None or not c[1].passed for c in candidates):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
