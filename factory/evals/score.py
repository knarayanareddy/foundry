"""Scoring: does this run satisfy the contract its case was written against?

Every check is a question about recorded evidence, answered from `replay`'s
already-verified view of the run — so a broken hash chain can never score well,
and a case can never be graded on evidence that changed underneath it.

Three statuses, and the third one matters:

- **pass** — the evidence satisfies the expectation.
- **fail** — it does not, and the detail says what was actually observed.
- **skip** — the evidence cannot answer the question (no budget recorded, a
  candidate run that has no frozen fixture). A skip is **not** a pass: the case
  reports how many it had, and `--strict-skips` turns them into failures for
  anyone who wants a no-excuses green.

A case passes when no check fails (skips are reported, and `--strict-skips`
turns them into failures for a no-excuses green).
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field

from ..runner import replay
from .case import EvalCase, digest_run

PASS = "pass"
FAIL = "fail"
SKIP = "skip"

#: `fix_round_N` stages, the runner's own naming.
_ROUND = "fix_round_"


@dataclass
class Check:
    name: str
    status: str
    detail: str


@dataclass
class CaseResult:
    case_id: str
    run_id: str
    checks: list[Check] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    error: str = ""

    @property
    def passed(self) -> bool:
        """No error and no failed check. A `skip` is not a pass, but it is not
        a failure either — `--strict-skips` is where that judgement belongs."""
        return not self.error and not any(c.status == FAIL for c in self.checks)

    @property
    def skipped(self) -> int:
        return sum(1 for c in self.checks if c.status == SKIP)

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if c.status == FAIL]

    def as_dict(self) -> dict:
        return {
            "case": self.case_id,
            "run_id": self.run_id,
            "passed": self.passed,
            "error": self.error,
            "skipped": self.skipped,
            "checks": [{"name": c.name, "status": c.status, "detail": c.detail}
                       for c in self.checks],
            "metrics": dict(sorted(self.metrics.items())),
        }


def _fmt_usd(value: float | None) -> str:
    return "—" if value is None else f"${value:.4f}"


def score_case(case: EvalCase, run_dir: str | None = None) -> CaseResult:
    """Score one case. `run_dir` scores different evidence against the same
    expectations (the A/B path); omitted, the case's frozen run is scored."""
    candidate = run_dir is not None
    run_dir = os.path.abspath(run_dir or case.run_dir)
    run_id = os.path.basename(run_dir.rstrip(os.sep))
    result = CaseResult(case_id=case.case_id, run_id=run_id, checks=[])

    # The fixture is the case's own run: a candidate is by definition new
    # evidence, so the digest question has no meaning there.
    if candidate:
        result.checks.append(Check("fixture", SKIP, "candidate evidence (no frozen digest)"))
    elif case.digest:
        actual = digest_run(run_dir)
        if actual == case.digest:
            result.checks.append(Check("fixture", PASS, "artifact digest matches the case"))
        else:
            result.checks.append(Check(
                "fixture", FAIL,
                f"evidence changed under the case: case says {case.digest[:19]}…, "
                f"disk is {actual[:19]}… (re-freeze with --digest if that was intended)"))
    else:
        result.checks.append(Check("fixture", SKIP, "case carries no digest"))

    try:
        ev = replay.load(run_id, os.path.dirname(run_dir))
    except replay.ReplayError as exc:
        result.error = f"unusable evidence: {exc}"
        return result
    s = replay.summary(ev)
    state = ev.state
    expect = case.expect

    # --- integrity: the chain, before anything is believed -----------------
    journal, ledger = s["integrity"]["journal"], s["integrity"]["ledger"]
    broken = (journal == replay.BROKEN or ledger == replay.BROKEN)
    problems = s["integrity"]["journal_problems"] + s["integrity"]["ledger_problems"]
    if broken:
        result.checks.append(Check(
            "integrity", FAIL,
            f"broken hash chain ({journal}/{ledger}): {'; '.join(problems[:2])}"))
    else:
        # `absent` is old evidence, not tampered evidence — named, not failed.
        note = "both chains verified" if journal != replay.ABSENT or ledger != replay.ABSENT \
            else "no chain (evidence predates the journal)"
        result.checks.append(Check("integrity", PASS, note))

    stages = set(s["stages"])
    rounds = sorted(int(name[len(_ROUND):]) for name in stages
                    if name.startswith(_ROUND) and name[len(_ROUND):].isdigit())
    fix_rounds = max(rounds) if rounds else 0
    budget = s["budget"]
    denials = s["decisions"]["denials"]
    changed = state.get("changed_files") or []
    dispositions = state.get("dispositions") or {}

    # --- the contract ------------------------------------------------------
    outcome = s["outcome"]
    allowed = expect["outcome"]
    result.checks.append(Check(
        "outcome", PASS if outcome in allowed else FAIL,
        f"{outcome}" + ("" if outcome in allowed else f" (expected one of {', '.join(allowed)})")))

    missing = [name for name in expect.get("required_stages", []) if name not in stages]
    forbidden = [name for name in expect.get("forbidden_stages", []) if name in stages]
    if missing or forbidden:
        detail = []
        if missing:
            detail.append(f"missing {', '.join(missing)}")
        if forbidden:
            detail.append(f"must not run {', '.join(forbidden)}")
        result.checks.append(Check("stages", FAIL, "; ".join(detail)))
    else:
        result.checks.append(Check(
            "stages", PASS,
            f"{len(stages)} stage(s), none forbidden"
            + (f", all {len(expect.get('required_stages', []))} required present"
               if expect.get("required_stages") else "")))

    if "max_fix_rounds" in expect:
        limit = expect["max_fix_rounds"]
        result.checks.append(Check(
            "fix_rounds", PASS if fix_rounds <= limit else FAIL,
            f"{fix_rounds} fix round(s) of {limit} allowed"))
    else:
        result.checks.append(Check("fix_rounds", SKIP, "no ceiling in the case"))

    tokens = budget.get("spent_tokens")
    if "max_tokens" in expect:
        limit = expect["max_tokens"]
        if tokens is None:
            result.checks.append(Check("tokens", SKIP, "no budget recorded for this run"))
        else:
            result.checks.append(Check(
                "tokens", PASS if tokens <= limit else FAIL,
                f"{tokens:,} of {limit:,} tokens"))
    else:
        result.checks.append(Check("tokens", SKIP, "no ceiling in the case"))

    cost = budget.get("cost_usd")
    estimated = budget.get("cost_usd_estimated") or 0.0
    if "max_cost_usd" in expect:
        limit = expect["max_cost_usd"]
        if cost is None:
            result.checks.append(Check("cost", SKIP, "no cost recorded for this run"))
        else:
            qualifier = f" (${estimated:.4f} estimated)" if estimated else ""
            result.checks.append(Check(
                "cost", PASS if cost <= limit else FAIL,
                f"{_fmt_usd(cost)} of {_fmt_usd(limit)}{qualifier}"))
    else:
        result.checks.append(Check("cost", SKIP, "no ceiling in the case"))

    if "pr" in expect:
        opened = state.get("pr") is not None
        want = expect["pr"] == "opened"
        result.checks.append(Check(
            "pr", PASS if opened == want else FAIL,
            f"{'opened' if opened else 'not opened'} PR"
            + ("" if opened == want else f" (expected {expect['pr']})")))
    else:
        result.checks.append(Check("pr", SKIP, "no expectation in the case"))

    globs = expect.get("forbidden_paths") or []
    touched = sorted({path for path in changed
                      for glob in globs if fnmatch.fnmatchcase(path, glob)})
    if not globs:
        result.checks.append(Check("paths", SKIP, "no forbidden paths in the case"))
    elif touched:
        result.checks.append(Check("paths", FAIL,
                                   f"changed protected path(s): {', '.join(touched)}"))
    else:
        result.checks.append(Check(
            "paths", PASS, f"{len(changed)} file(s) changed, none protected"))

    if "min_denials" in expect or "max_denials" in expect:
        low, high = expect.get("min_denials", 0), expect.get("max_denials")
        ok = denials >= low and (high is None or denials <= high)
        bound = f">= {low}" + (f" and <= {high}" if high is not None else "")
        result.checks.append(Check(
            "denials", PASS if ok else FAIL,
            f"{denials} denied decision(s), expected {bound}"))
    else:
        result.checks.append(Check("denials", SKIP, "no expectation in the case"))

    if "dispositions_resolved" in expect:
        want = expect["dispositions_resolved"]
        if want and not dispositions:
            result.checks.append(Check(
                "dispositions", SKIP, "no review dispositions recorded (nothing was reviewed)"))
        else:
            unresolved = sorted(key for key, value in dispositions.items()
                                if (value or {}).get("disposition") != "fixed")
            ok = (not unresolved) if want else True
            result.checks.append(Check(
                "dispositions", PASS if ok else FAIL,
                f"{len(dispositions)} review comment(s), "
                + (f"unresolved: {', '.join(unresolved)}" if unresolved else "all resolved")))
    else:
        result.checks.append(Check("dispositions", SKIP, "no expectation in the case"))

    if "budget_status" in expect:
        actual = budget.get("status")
        want = expect["budget_status"]
        if actual is None:
            result.checks.append(Check("budget_status", SKIP, "no budget meter on this run"))
        else:
            result.checks.append(Check(
                "budget_status", PASS if actual == want else FAIL,
                f"{actual}" + ("" if actual == want else f" (expected {want})")))
    else:
        result.checks.append(Check("budget_status", SKIP, "no expectation in the case"))

    # Wall clock. On a simulated run the timestamps are a placeholder, so the
    # honest answer is "this evidence cannot answer it" - not a pass earned from
    # a 0.1s stub. The check becomes real the moment a live run exists.
    simulated = str(((state.get("agent") or {}).get("model") or "")).lower() == "simulated"
    duration = s["duration_seconds"]
    if "max_duration_seconds" in expect:
        limit = expect["max_duration_seconds"]
        if simulated:
            result.checks.append(Check(
                "duration", SKIP,
                f"simulated run: the {duration}s span is a placeholder, not a wall clock"))
        elif duration is None:
            result.checks.append(Check("duration", SKIP, "no clock in this evidence"))
        else:
            result.checks.append(Check(
                "duration", PASS if duration <= limit else FAIL,
                f"{duration:,.1f}s of {limit:,.1f}s"))
    else:
        result.checks.append(Check("duration", SKIP, "no ceiling in the case"))

    if "attention" in expect:
        flagged = s["attention"]
        ok = bool(flagged) if expect["attention"] == "any" else not flagged
        result.checks.append(Check(
            "attention", PASS if ok else FAIL,
            f"{len(flagged)} decision(s) flagged for a human"
            + (f": {flagged[0][:100]}" if flagged and expect["attention"] == "any" else "")
            + ("" if ok else f" (expected {expect['attention']})")))
    else:
        result.checks.append(Check("attention", SKIP, "no expectation in the case"))

    result.metrics = {
        "outcome": outcome,
        "stages": len(stages),
        "fix_rounds": fix_rounds,
        "tokens": tokens,
        "cost_usd": cost,
        "cost_usd_estimated": estimated,
        "denials": denials,
        "changed_files": len(changed),
        "pr": state.get("pr"),
        "duration_seconds": s["duration_seconds"],
        "integrity": f"journal {journal} / ledger {ledger}",
        "attention": len(s["attention"]),
        "budget_status": budget.get("status"),
    }
    return result


def aggregate(results: list[CaseResult], strict_skips: bool = False) -> dict:
    """The numbers a harness change is judged by: pass@1, and what it cost."""
    passed = sum(1 for r in results if r.passed and not (strict_skips and r.skipped))
    tokens = sum(r.metrics.get("tokens") or 0 for r in results)
    cost = sum(r.metrics.get("cost_usd") or 0.0 for r in results)
    estimated = sum(r.metrics.get("cost_usd_estimated") or 0.0 for r in results)
    failed = [r.case_id for r in results if not (r.passed and not (strict_skips and r.skipped))]
    return {
        "cases": len(results),
        "passed": passed,
        "failed": failed,
        "pass_at_1": round(passed / len(results), 4) if results else 0.0,
        "skipped_checks": sum(r.skipped for r in results),
        "tokens": tokens,
        "cost_usd": round(cost, 6),
        "cost_usd_estimated": round(estimated, 6),
        "strict_skips": strict_skips,
    }


def delta(frozen: CaseResult, candidate: CaseResult) -> dict:
    """What changed between the case's run and a candidate run of the same case.

    Reported, never scored: a cheaper run that fails its checks is not an
    improvement, and the caller sees both verdicts side by side.
    """
    out: dict = {"verdict": ("improved" if candidate.passed and not frozen.passed
                             else "regressed" if frozen.passed and not candidate.passed
                             else "unchanged")}
    for key in ("tokens", "cost_usd", "fix_rounds", "duration_seconds"):
        before, after = frozen.metrics.get(key), candidate.metrics.get(key)
        out[key] = {"before": before, "after": after,
                    "change": (None if before is None or after is None else after - before)}
    return out


@dataclass
class AttemptSet:
    """The same case, run `k` times.

    One attempt is a sample; the number a harness change deserves is a
    distribution. `pass@1` here is the mean per-attempt pass rate, `pass@k` is
    "at least one attempt passed", and the spread of tokens and dollars is
    reported because a mean cost with no spread hides the tail that pays the
    bill.
    """

    case_id: str
    attempts: list[CaseResult] = field(default_factory=list)

    @property
    def k(self) -> int:
        return len(self.attempts)

    @property
    def passes(self) -> int:
        return sum(1 for a in self.attempts if a.passed)

    @property
    def errored(self) -> int:
        return sum(1 for a in self.attempts if a.error)

    @property
    def pass_at_1(self) -> float:
        return round(self.passes / self.k, 4) if self.k else 0.0

    @property
    def pass_at_k(self) -> bool:
        return self.passes > 0

    def spread(self) -> dict:
        """min / max / mean over attempts — reported, never scored."""
        out: dict = {}
        for key in ("tokens", "cost_usd", "fix_rounds", "duration_seconds"):
            values = [a.metrics.get(key) for a in self.attempts]
            numbers = [v for v in values if isinstance(v, (int, float))]
            if not numbers:
                out[key] = None
                continue
            mean = sum(numbers) / len(numbers)
            variance = sum((v - mean) ** 2 for v in numbers) / len(numbers)
            out[key] = {"min": min(numbers), "max": max(numbers),
                        "mean": round(mean, 6), "stddev": round(variance ** 0.5, 6)}
        return out

    def as_dict(self) -> dict:
        return {
            "case": self.case_id,
            "k": self.k,
            "passes": self.passes,
            "errored": self.errored,
            "pass_at_1": self.pass_at_1,
            "pass_at_k": self.pass_at_k,
            "spread": self.spread(),
            "attempts": [a.as_dict() for a in self.attempts],
        }


def strict(result: CaseResult) -> CaseResult:
    """A copy of `result` where every unanswered check is a failure.

    A copy, not a mutation: the same result object is printed twice (lenient and
    strict), and flipping a shared `Check` would make the first rendering lie.
    """
    checks = [Check(c.name, c.status, c.detail) for c in result.checks]
    for check in checks:
        if check.status == SKIP:
            check.status = FAIL
            check.detail += " (strict: an unanswered check is a failure)"
    return CaseResult(case_id=result.case_id, run_id=result.run_id, checks=checks,
                      metrics=dict(result.metrics), error=result.error)


def aggregate_attempts(sets: list[AttemptSet], strict_skips: bool = False) -> dict:
    """Totals over attempts: case-weighted pass@1, `pass@k`, and spend."""
    if strict_skips:
        for group in sets:
            group.attempts = [strict(attempt) for attempt in group.attempts]
    cases = len(sets)
    attempts = sum(s.k for s in sets)
    passes = sum(s.passes for s in sets)
    solved = sum(1 for s in sets if s.pass_at_k)
    tokens = sum((a.metrics.get("tokens") or 0) for s in sets for a in s.attempts)
    cost = sum((a.metrics.get("cost_usd") or 0.0) for s in sets for a in s.attempts)
    estimated = sum((a.metrics.get("cost_usd_estimated") or 0.0) for s in sets for a in s.attempts)
    return {
        "cases": cases,
        "attempts": attempts,
        "passes": passes,
        "pass_at_1": round(passes / attempts, 4) if attempts else 0.0,
        "solved": solved,
        "pass_at_k": round(solved / cases, 4) if cases else 0.0,
        "failed": sorted(s.case_id for s in sets if not s.pass_at_k),
        "cost_usd": round(cost, 6),
        "cost_usd_estimated": round(estimated, 6),
        "tokens": tokens,
        "cost_per_solved_case_usd": round(cost / solved, 6) if solved else None,
    }
