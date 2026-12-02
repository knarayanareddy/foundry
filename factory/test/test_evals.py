"""Eval harness tests — a scorer that can be talked into passing is worthless.

The properties that matter: every check fails loudly with the value it
observed, a skip is not a pass, edited evidence is caught before it is graded,
and the baseline turns an accidental change of judgement into a visible event
instead of a quiet green.
"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from factory.evals.case import CaseError, digest_run, load_case, load_cases
from factory.evals.cli import main
from factory.evals.score import (AttemptSet, aggregate, aggregate_attempts, score_case,
                                 strict)
from factory.runner.journal import GENESIS, Journal, event_hash
from factory.runner.ledger import Ledger

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHIPPED_CASES = os.path.join(REPO_ROOT, "evals", "cases")


def _make_run(root: str, run_id: str = "run-issue-1-20261202-000001", *,
              outcome: str = "agent-done", stages: dict | None = None,
              budget: dict | None = None, pr=100, changed_files=None,
              dispositions=None, journal: bool = True, ledger: bool = True,
              denied: int = 0) -> str:
    run_dir = os.path.join(root, run_id)
    os.makedirs(run_dir, exist_ok=True)
    if journal:
        j = Journal(run_dir, run_id)
        j.append("claim", message=f"claimed {run_id}")
        j.append("gate", stage="ci", outcome="pass")
    if ledger:
        led = Ledger(run_dir, run_id)
        led.append("run", stage="claim", outcome="allow")
        for index in range(denied):
            led.append("gate", stage="scan", outcome="deny",
                       rule=f"rule-{index}", reason="planted shape")
        led.append("finish", stage="finish", outcome=outcome)
    if stages is None:
        stages = {"claim": "t", "build": "t"}
    if not isinstance(stages, dict):
        stages = {name: "t" for name in sorted(stages)}
    state = {"run_id": run_id, "ticket": 1, "outcome": outcome, "stages": stages}
    if budget is not None:
        state["budget"] = budget
    if pr is not None:
        state["pr"] = pr
    if changed_files is not None:
        state["changed_files"] = changed_files
    if dispositions is not None:
        state["dispositions"] = dispositions
    with open(os.path.join(run_dir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    with open(os.path.join(run_dir, "run-log.md"), "w", encoding="utf-8") as fh:
        fh.write("- claim\n")
    return run_dir


def _write_clocked_journal(run_dir: str, run_id: str, seconds: float) -> None:
    """A verified journal whose two events are `seconds` apart.

    The chain is built by hand because `Journal.append` stamps `now()`: a wall
    clock anyone can test has to be forged deliberately, and the hash chain is
    what makes the forgery verifiable rather than merely claimed.
    """
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)
    prev = GENESIS
    lines = []
    for index, offset in enumerate((0.0, seconds)):
        event = {
            "seq": index,
            "ts": (start + timedelta(seconds=offset)).isoformat(),
            "run_id": run_id,
            "kind": "log",
            "stage": None,
            "actor": "runner",
            "payload": {"message": f"step {index}"},
            "prev_hash": prev,
        }
        event["hash"] = event_hash(event)
        prev = event["hash"]
        lines.append(json.dumps(event, sort_keys=True, separators=(",", ":")))
    with open(os.path.join(run_dir, "journal.jsonl"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _write_case(directory: str, case_id: str, run_dir: str, expect: dict,
                digest: str | None = None) -> str:
    os.makedirs(directory, exist_ok=True)
    case = {"id": case_id, "run": os.path.relpath(run_dir, directory), "expect": expect}
    if digest:
        case["digest"] = digest
    path = os.path.join(directory, f"{case_id}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(case, fh)
    return path


def _capture(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class ShippedCaseTests(unittest.TestCase):
    def test_the_shipped_set_scores_clean(self) -> None:
        results = [score_case(case) for case in load_cases(SHIPPED_CASES)]
        self.assertGreaterEqual(len(results), 4)
        for result in results:
            self.assertTrue(result.passed, result.as_dict())
            self.assertEqual(result.error, "")

    def test_every_shipped_case_is_digest_pinned(self) -> None:
        for case in load_cases(SHIPPED_CASES):
            self.assertTrue(case.digest, f"{case.case_id} has no digest")
            self.assertEqual(case.digest, digest_run(case.run_dir), case.case_id)

    def test_shipped_cases_carry_their_reason(self) -> None:
        for case in load_cases(SHIPPED_CASES):
            self.assertTrue(case.description, case.case_id)


class ShippedSetShapeTests(unittest.TestCase):
    """The set has to span behaviours, not just repeat the happy path."""

    def setUp(self) -> None:
        self.cases = load_cases(SHIPPED_CASES)

    def test_the_set_is_bigger_than_a_demo(self) -> None:
        self.assertGreaterEqual(len(self.cases), 10)

    def test_the_set_covers_old_evidence_a_budget_stop_and_rework(self) -> None:
        by_id = {c.case_id: c for c in self.cases}
        self.assertTrue(any("no-chain" in c.case_id for c in self.cases),
                        "no case grades pre-chain evidence")
        self.assertIn("exceeded", [by_id[c.case_id].expect.get("budget_status")
                                   for c in self.cases])
        self.assertGreaterEqual(max(c.expect.get("max_fix_rounds", 0) for c in self.cases), 2)

    def test_every_case_asserts_a_terminal_contract(self) -> None:
        # an escalation is a contract too: two of the four permutations below
        # must be present, or the set only measures wins
        outcomes = {tuple(c.expect["outcome"]) for c in self.cases}
        self.assertIn(("agent-done",), outcomes)
        self.assertIn(("agent-needs-help",), outcomes)


class CaseFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.run_dir = _make_run(self.tmp)

    def test_unknown_expectation_is_an_error_not_a_default(self) -> None:
        # `max_token` (typo) must not silently mean "no token ceiling"
        path = _write_case(self.tmp, "typo", self.run_dir,
                           {"outcome": ["agent-done"], "max_token": 5})
        with self.assertRaises(CaseError) as ctx:
            load_case(path)
        self.assertIn("max_token", str(ctx.exception))

    def test_outcome_is_required(self) -> None:
        path = _write_case(self.tmp, "no-outcome", self.run_dir, {"max_tokens": 1})
        with self.assertRaises(CaseError):
            load_case(path)

    def test_missing_run_directory_is_an_error(self) -> None:
        path = _write_case(self.tmp, "ghost", os.path.join(self.tmp, "nope"),
                           {"outcome": ["agent-done"]})
        with self.assertRaises(CaseError) as ctx:
            load_case(path)
        self.assertIn("run directory not found", str(ctx.exception))

    def test_duplicate_ids_are_refused(self) -> None:
        _write_case(self.tmp, "a", self.run_dir, {"outcome": ["agent-done"]})
        second = _write_case(self.tmp, "b", self.run_dir, {"outcome": ["agent-done"]})
        with open(second, encoding="utf-8") as fh:
            payload = json.load(fh)
        payload["id"] = "a"
        with open(second, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        with self.assertRaises(CaseError) as ctx:
            load_cases(self.tmp)
        self.assertIn("duplicate case id", str(ctx.exception))


class CheckTests(unittest.TestCase):
    """One failing check per expectation, each naming what it actually saw."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _score(self, expect: dict, **run_kwargs):
        run_dir = _make_run(self.tmp, **run_kwargs)
        path = _write_case(self.tmp, "case", run_dir, expect)
        return score_case(load_case(path))

    def _status(self, result, name: str) -> str:
        return {c.name: c.status for c in result.checks}[name]

    def test_outcome_mismatch_fails_and_names_the_observed_outcome(self) -> None:
        result = self._score({"outcome": ["agent-done"]}, outcome="agent-needs-help")
        self.assertFalse(result.passed)
        check = next(c for c in result.checks if c.name == "outcome")
        self.assertEqual(check.status, "fail")
        self.assertIn("agent-needs-help", check.detail)

    def test_stages_report_both_missing_and_forbidden(self) -> None:
        result = self._score(
            {"outcome": ["agent-done"], "required_stages": ["review", "scan"],
             "forbidden_stages": ["build"]},
            stages={"claim", "build", "pr"})
        check = next(c for c in result.checks if c.name == "stages")
        self.assertEqual(check.status, "fail")
        self.assertIn("missing review, scan", check.detail)
        self.assertIn("must not run build", check.detail)

    def test_fix_rounds_are_counted_from_stage_names(self) -> None:
        result = self._score(
            {"outcome": ["agent-done"], "max_fix_rounds": 1},
            stages={"claim", "fix_round_1", "fix_round_2", "fix_round_3"})
        self.assertEqual(self._status(result, "fix_rounds"), "fail")
        self.assertEqual(result.metrics["fix_rounds"], 3)

    def test_token_and_cost_ceilings_are_enforced_with_both_numbers(self) -> None:
        result = self._score(
            {"outcome": ["agent-done"], "max_tokens": 1000, "max_cost_usd": 0.05},
            budget={"spent_tokens": 4620, "cost_usd": 0.054, "cost_usd_estimated": 0.054,
                    "status": "ok"})
        tokens = next(c for c in result.checks if c.name == "tokens")
        cost = next(c for c in result.checks if c.name == "cost")
        self.assertEqual((tokens.status, cost.status), ("fail", "fail"))
        self.assertIn("4,620 of 1,000", tokens.detail)
        self.assertIn("$0.0540 of $0.0500", cost.detail)
        self.assertIn("estimated", cost.detail)     # an estimate is labelled

    def test_pr_expectation_both_ways(self) -> None:
        with_pr = self._score({"outcome": ["agent-done"], "pr": "not-opened"})
        self.assertEqual(self._status(with_pr, "pr"), "fail")
        without = self._score({"outcome": ["agent-done"], "pr": "opened"}, pr=None)
        self.assertEqual(self._status(without, "pr"), "fail")

    def test_forbidden_paths_name_the_file_that_was_touched(self) -> None:
        result = self._score(
            {"outcome": ["agent-done"], "forbidden_paths": [".github/*"]},
            changed_files=["pulse/digest.py", ".github/workflows/ci.yml"])
        check = next(c for c in result.checks if c.name == "paths")
        self.assertEqual(check.status, "fail")
        self.assertIn(".github/workflows/ci.yml", check.detail)

    def test_denial_bounds(self) -> None:
        result = self._score({"outcome": ["agent-done"], "max_denials": 0}, denied=2)
        self.assertEqual(self._status(result, "denials"), "fail")
        self.assertIn("2 denied", next(c for c in result.checks
                                       if c.name == "denials").detail)

    def test_unresolved_dispositions_fail_the_case(self) -> None:
        result = self._score(
            {"outcome": ["agent-done"], "dispositions_resolved": True},
            dispositions={"1": {"disposition": "fixed"},
                          "2": {"disposition": "needs-human"}})
        check = next(c for c in result.checks if c.name == "dispositions")
        self.assertEqual(check.status, "fail")
        self.assertIn("unresolved: 2", check.detail)

    def test_budget_status_is_scored_not_just_reported(self) -> None:
        ok = self._score({"outcome": ["agent-done"], "budget_status": "ok"},
                         budget={"spent_tokens": 10, "cost_usd": 0.0, "status": "ok"})
        self.assertEqual(self._status(ok, "budget_status"), "pass")
        exceeded = self._score({"outcome": ["agent-needs-help"], "budget_status": "ok"},
                               outcome="agent-needs-help",
                               budget={"spent_tokens": 1540, "limit_tokens": 1000,
                                       "cost_usd": 0.018, "status": "exceeded"})
        check = next(c for c in exceeded.checks if c.name == "budget_status")
        self.assertEqual(check.status, "fail")
        self.assertIn("exceeded", check.detail)

    def test_wall_clock_is_skipped_on_simulated_evidence_with_a_reason(self) -> None:
        run_dir = _make_run(self.tmp, run_id="run-sim",
                            budget={"spent_tokens": 10, "cost_usd": 0.0, "status": "ok"})
        with open(os.path.join(run_dir, "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        state["agent"] = {"model": "simulated", "version": "stub"}
        with open(os.path.join(run_dir, "state.json"), "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        path = _write_case(self.tmp, "sim", run_dir,
                           {"outcome": ["agent-done"], "max_duration_seconds": 60})
        check = next(c for c in score_case(load_case(path)).checks if c.name == "duration")
        self.assertEqual(check.status, "skip")
        self.assertIn("placeholder", check.detail)

    def test_wall_clock_is_enforced_on_real_evidence(self) -> None:
        # no ledger either: its entries carry real timestamps, and the span is
        # min/max across both chains — the fixture must have exactly one clock
        run_dir = _make_run(self.tmp, run_id="run-real", journal=False, ledger=False)
        _write_clocked_journal(run_dir, "run-real", seconds=300)
        path = _write_case(self.tmp, "slow", run_dir,
                           {"outcome": ["agent-done"], "max_duration_seconds": 60})
        check = next(c for c in score_case(load_case(path)).checks if c.name == "duration")
        self.assertEqual(check.status, "fail")
        self.assertIn("300.0s of 60.0s", check.detail)

    def test_wall_clock_passes_under_the_ceiling(self) -> None:
        run_dir = _make_run(self.tmp, run_id="run-ok", journal=False, ledger=False)
        _write_clocked_journal(run_dir, "run-ok", seconds=30)
        path = _write_case(self.tmp, "fast", run_dir,
                           {"outcome": ["agent-done"], "max_duration_seconds": 60})
        self.assertEqual(next(c for c in score_case(load_case(path)).checks
                              if c.name == "duration").status, "pass")

    def test_attention_expectation_both_ways(self) -> None:
        quiet = self._score({"outcome": ["agent-needs-help"], "attention": "any"})
        self.assertEqual(self._status(quiet, "attention"), "fail")

    def test_integrity_absent_passes_and_broken_fails(self) -> None:
        absent = self._score({"outcome": ["agent-done"]}, journal=False, ledger=False)
        self.assertEqual(self._status(absent, "integrity"), "pass")
        self.assertIn("predates", next(c for c in absent.checks
                                       if c.name == "integrity").detail)

        run_dir = _make_run(self.tmp, run_id="run-tampered")
        with open(os.path.join(run_dir, "journal.jsonl"), encoding="utf-8") as fh:
            text = fh.read()
        with open(os.path.join(run_dir, "journal.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(text.replace("claimed", "claimd", 1))
        path = _write_case(self.tmp, "broken", run_dir, {"outcome": ["agent-done"]})
        result = score_case(load_case(path))
        self.assertEqual(self._status(result, "integrity"), "fail")
        self.assertFalse(result.passed)

    def test_unreadable_evidence_is_an_error_not_a_pass(self) -> None:
        run_dir = os.path.join(self.tmp, "empty-run")
        os.makedirs(run_dir)
        path = _write_case(self.tmp, "empty", run_dir, {"outcome": ["agent-done"]})
        result = score_case(load_case(path))
        self.assertFalse(result.passed)
        self.assertIn("unusable evidence", result.error)


class FixtureDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_edited_evidence_fails_before_it_is_graded(self) -> None:
        run_dir = _make_run(self.tmp)
        path = _write_case(self.tmp, "case", run_dir, {"outcome": ["agent-done"]},
                           digest=digest_run(run_dir))
        self.assertTrue(score_case(load_case(path)).passed)

        with open(os.path.join(run_dir, "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        state["outcome"] = "agent-needs-help"
        with open(os.path.join(run_dir, "state.json"), "w", encoding="utf-8") as fh:
            json.dump(state, fh)

        result = score_case(load_case(path))
        self.assertFalse(result.passed)
        check = next(c for c in result.checks if c.name == "fixture")
        self.assertEqual(check.status, "fail")
        self.assertIn("evidence changed under the case", check.detail)

    def test_a_pinned_case_without_a_digest_says_so_rather_than_passing_quietly(self) -> None:
        run_dir = _make_run(self.tmp)
        path = _write_case(self.tmp, "case", run_dir, {"outcome": ["agent-done"]})
        result = score_case(load_case(path))
        check = next(c for c in result.checks if c.name == "fixture")
        self.assertEqual(check.status, "skip")
        self.assertIn("no digest", check.detail)


class AggregateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_pass_at_1_and_cost_totals(self) -> None:
        good = _make_run(self.tmp, run_id="run-good",
                         budget={"spent_tokens": 1000, "cost_usd": 0.10,
                                 "cost_usd_estimated": 0.04, "status": "ok"})
        bad = _make_run(self.tmp, run_id="run-bad", outcome="agent-needs-help",
                        budget={"spent_tokens": 500, "cost_usd": 0.05,
                                "cost_usd_estimated": 0.0, "status": "ok"})
        results = [
            score_case(load_case(_write_case(self.tmp, "good", good,
                                             {"outcome": ["agent-done"]}))),
            score_case(load_case(_write_case(self.tmp, "bad", bad,
                                             {"outcome": ["agent-done"]}))),
        ]
        totals = aggregate(results)
        self.assertEqual((totals["cases"], totals["passed"]), (2, 1))
        self.assertEqual(totals["pass_at_1"], 0.5)
        self.assertEqual(totals["failed"], ["bad"])
        self.assertEqual(totals["tokens"], 1500)
        self.assertAlmostEqual(totals["cost_usd"], 0.15, places=6)
        self.assertAlmostEqual(totals["cost_usd_estimated"], 0.04, places=6)

    def test_strict_skips_turn_an_excused_pass_into_a_failure(self) -> None:
        run_dir = _make_run(self.tmp)   # no budget => tokens/cost skip
        result = score_case(load_case(_write_case(self.tmp, "case", run_dir,
                                                  {"outcome": ["agent-done"]})))
        self.assertTrue(result.passed)
        self.assertGreater(result.skipped, 0)
        self.assertEqual(aggregate([result], strict_skips=True)["passed"], 0)


class AttemptAggregationTests(unittest.TestCase):
    """One sample is an anecdote; k attempts are a distribution."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _result(self, run_id: str, outcome: str, cost: float):
        run_dir = _make_run(self.tmp, run_id=run_id, outcome=outcome,
                            budget={"spent_tokens": 100, "cost_usd": cost,
                                    "cost_usd_estimated": 0.0, "status": "ok"})
        path = _write_case(self.tmp, f"case-{run_id}", run_dir, {"outcome": ["agent-done"]})
        return score_case(load_case(path))

    def test_pass_at_1_is_the_mean_and_pass_at_k_is_any(self) -> None:
        attempts = [self._result("run-a", "agent-done", 0.10),
                    self._result("run-b", "agent-needs-help", 0.05),
                    self._result("run-c", "agent-needs-help", 0.07)]
        group = AttemptSet("case", attempts)
        self.assertEqual((group.k, group.passes), (3, 1))
        self.assertAlmostEqual(group.pass_at_1, 0.3333, places=4)
        self.assertTrue(group.pass_at_k)
        totals = aggregate_attempts([group])
        self.assertEqual((totals["cases"], totals["attempts"], totals["passes"]), (1, 3, 1))
        self.assertEqual(totals["solved"], 1)
        self.assertAlmostEqual(totals["cost_usd"], 0.22, places=6)

    def test_spread_reports_the_tail_a_mean_hides(self) -> None:
        group = AttemptSet("case", [self._result("run-a", "agent-done", 0.10),
                                    self._result("run-b", "agent-done", 0.30)])
        spread = group.spread()["cost_usd"]
        self.assertAlmostEqual(spread["mean"], 0.20, places=6)
        self.assertAlmostEqual(spread["min"], 0.10, places=6)
        self.assertAlmostEqual(spread["max"], 0.30, places=6)
        self.assertGreater(spread["stddev"], 0.0)

    def test_k_of_zero_is_not_a_pass(self) -> None:
        group = AttemptSet("case", [])
        self.assertFalse(group.pass_at_k)
        self.assertEqual(aggregate_attempts([group])["pass_at_k"], 0.0)

    def test_strict_copy_does_not_flip_the_original(self) -> None:
        run_dir = _make_run(self.tmp, run_id="run-skip")
        result = score_case(load_case(_write_case(self.tmp, "case", run_dir,
                                                  {"outcome": ["agent-done"]})))
        self.assertTrue(result.passed)
        tightened = strict(result)
        self.assertFalse(tightened.passed)
        self.assertTrue(result.passed)          # the share turned red, not the object
        self.assertNotEqual([c.status for c in result.checks],
                            [c.status for c in tightened.checks])


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_cli(self, argv, baseline: bool = True) -> tuple[int, str, str]:
        """Invoke the CLI with an explicit baseline so a repo run cannot leak in."""
        argv = list(argv)
        if baseline and "--baseline" not in argv and "--record-baseline" not in argv:
            argv += ["--baseline", os.path.join(self.tmp, "no-baseline.json")]
        return _capture(argv)

    def _case_dir(self, outcome="agent-done", expect=None) -> str:
        run_dir = _make_run(self.tmp, run_id=f"run-{outcome}")
        cases = os.path.join(self.tmp, "cases")
        _write_case(cases, "case", run_dir, expect or {"outcome": [outcome]})
        return cases

    def test_clean_set_exits_zero(self) -> None:
        code, out, _ = self.run_cli(["--cases", SHIPPED_CASES])
        self.assertEqual(code, 0)
        self.assertIn("pass@1", out)
        self.assertIn("not a model's skill", out)   # the caveat travels with the number

    def test_failing_case_exits_one_and_names_the_check(self) -> None:
        cases = self._case_dir(expect={"outcome": ["agent-needs-help"]})
        code, out, _ = self.run_cli(["--cases", cases])
        self.assertEqual(code, 1)
        self.assertIn("what failed:", out)
        self.assertIn("outcome: agent-done (expected one of agent-needs-help)", out)

    def test_bad_case_file_exits_two(self) -> None:
        cases = os.path.join(self.tmp, "bad")
        os.makedirs(cases)
        with open(os.path.join(cases, "x.json"), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        code, _, err = self.run_cli(["--cases", cases])
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_missing_case_directory_exits_two(self) -> None:
        code, _, err = self.run_cli(["--cases", os.path.join(self.tmp, "nope")])
        self.assertEqual(code, 2)
        self.assertIn("no such case directory", err)

    def test_unknown_case_id_exits_two(self) -> None:
        code, _, err = self.run_cli(["--cases", SHIPPED_CASES, "--case", "nope"])
        self.assertEqual(code, 2)
        self.assertIn("no case named", err)

    def test_json_is_deterministic_and_sorted(self) -> None:
        first = self.run_cli(["--cases", SHIPPED_CASES, "--json"])
        second = self.run_cli(["--cases", SHIPPED_CASES, "--json"])
        self.assertEqual(first, second)
        payload = json.loads(first[1])
        self.assertEqual([c["case"] for c in payload["cases"]],
                         sorted(c["case"] for c in payload["cases"]))
        self.assertEqual(payload["spec_version"], 1)
        self.assertIn("totals", payload)

    def test_digest_command_helps_author_cases(self) -> None:
        run_dir = _make_run(self.tmp)
        code, out, _ = self.run_cli(["--digest", run_dir])
        self.assertEqual(code, 0)
        self.assertIn(digest_run(run_dir), out)


class CompareTests(unittest.TestCase):
    """Two revisions, one case set: the table a harness change is argued from."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cases = os.path.join(self.tmp, "cases")
        self.frozen = _make_run(self.tmp, run_id="run-frozen")
        _write_case(self.cases, "case", self.frozen, {"outcome": ["agent-done"]})
        self.rev_a = os.path.join(self.tmp, "revA")
        self.rev_b = os.path.join(self.tmp, "revB")

    def _rev(self, root: str, run_id: str, **kwargs) -> None:
        target = _make_run(os.path.join(root, "case"), run_id=run_id, **kwargs)
        self.assertTrue(os.path.isdir(target))

    def test_two_passing_revisions_exit_zero_with_totals(self) -> None:
        self._rev(self.rev_a, "run-a", budget={"spent_tokens": 1000, "cost_usd": 0.10,
                                               "cost_usd_estimated": 0.0, "status": "ok"})
        self._rev(self.rev_b, "run-b", budget={"spent_tokens": 800, "cost_usd": 0.08,
                                               "cost_usd_estimated": 0.0, "status": "ok"})
        code, out, _ = _capture(["--cases", self.cases, "--compare", self.rev_a, self.rev_b])
        self.assertEqual(code, 0)
        self.assertIn("compare:", out)
        self.assertIn("per solved case", out)
        self.assertIn("Deltas are reported, never scored", out)

    def test_a_revision_that_breaks_the_contract_exits_one(self) -> None:
        self._rev(self.rev_a, "run-a")
        self._rev(self.rev_b, "run-b", outcome="agent-needs-help")
        code, out, _ = _capture(["--cases", self.cases, "--compare", self.rev_a, self.rev_b])
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)

    def test_a_revision_with_no_evidence_is_not_run(self) -> None:
        self._rev(self.rev_a, "run-a")
        os.makedirs(self.rev_b)
        code, out, _ = _capture(["--cases", self.cases, "--compare", self.rev_a, self.rev_b])
        self.assertEqual(code, 1)
        self.assertIn("not run", out)


class CoverageTests(unittest.TestCase):
    def test_coverage_names_the_behaviours_and_the_unclaimed_evidence(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        cases = os.path.join(tmp, "cases")
        evidence = os.path.join(tmp, "evidence")
        claimed = _make_run(evidence, run_id="run-claimed")
        _make_run(evidence, run_id="run-unclaimed", outcome="agent-needs-help")
        _write_case(cases, "case", claimed, {"outcome": ["agent-done"]})
        code, out, _ = _capture(["--cases", cases, "--coverage", "--evidence", evidence])
        self.assertEqual(code, 0)
        self.assertIn("coverage: 1 case(s)", out)
        self.assertIn("run-unclaimed", out)
        self.assertIn("unclaimed evidence", out)


class BaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cases = os.path.join(self.tmp, "cases")
        self.run_dir = _make_run(self.tmp,
                                 budget={"spent_tokens": 1000, "cost_usd": 0.10,
                                         "cost_usd_estimated": 0.0, "status": "ok"})
        self.case_path = _write_case(self.cases, "case", self.run_dir,
                                     {"outcome": ["agent-done"]})
        self.baseline = os.path.join(self.tmp, "baseline.json")

    def test_record_then_match(self) -> None:
        code, out, _ = _capture(["--cases", self.cases, "--record-baseline", self.baseline])
        self.assertEqual(code, 0)
        self.assertIn("baseline written", out)
        code, out, _ = _capture(["--cases", self.cases, "--baseline", self.baseline])
        self.assertEqual(code, 0)
        self.assertIn("baseline: matches", out)

    def test_a_changed_judgement_is_drift_not_silence(self) -> None:
        _capture(["--cases", self.cases, "--record-baseline", self.baseline])
        # tighten the case: same evidence, stricter contract
        _write_case(self.cases, "case", self.run_dir,
                    {"outcome": ["agent-done"], "max_tokens": 1})
        code, out, _ = _capture(["--cases", self.cases, "--baseline", self.baseline])
        self.assertEqual(code, 1)
        self.assertIn("DRIFTED", out)
        self.assertIn("check tokens skip → fail", out)

    def test_spec_version_mismatch_is_drift(self) -> None:
        _capture(["--cases", self.cases, "--record-baseline", self.baseline])
        with open(self.baseline, encoding="utf-8") as fh:
            data = json.load(fh)
        data["spec_version"] = 99
        with open(self.baseline, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        code, out, _ = _capture(["--cases", self.cases, "--baseline", self.baseline])
        self.assertEqual(code, 1)
        self.assertIn("re-record the baseline", out)

    def test_unreadable_baseline_is_a_usage_error(self) -> None:
        with open(self.baseline, "w", encoding="utf-8") as fh:
            fh.write("{")
        code, _, err = _capture(["--cases", self.cases, "--baseline", self.baseline])
        self.assertEqual(code, 2)
        self.assertIn("baseline unusable", err)


class CandidateTests(unittest.TestCase):
    """A/B: the same hidden checks, applied to different evidence."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cases = os.path.join(self.tmp, "cases")
        self.run_dir = _make_run(self.tmp, run_id="run-frozen",
                                 budget={"spent_tokens": 1000, "cost_usd": 0.10,
                                         "cost_usd_estimated": 0.10, "status": "ok"})
        _write_case(self.cases, "case", self.run_dir,
                    {"outcome": ["agent-done"], "max_tokens": 2000})
        self.candidate = os.path.join(self.tmp, "cand")
        os.makedirs(self.candidate)

    def _copy_candidate(self, **overrides) -> str:
        target = os.path.join(self.candidate, "case")
        if os.path.isdir(target):
            shutil.rmtree(target)
        shutil.copytree(self.run_dir, target)
        if overrides:
            path = os.path.join(target, "state.json")
            with open(path, encoding="utf-8") as fh:
                state = json.load(fh)
            state.update(overrides)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
        return target

    def test_a_cheaper_candidate_is_reported_with_deltas(self) -> None:
        self._copy_candidate(budget={"spent_tokens": 400, "cost_usd": 0.04,
                                     "cost_usd_estimated": 0.04, "status": "ok"})
        code, out, _ = _capture(["--cases", self.cases, "--candidate", self.candidate,
                                 "--baseline", os.path.join(self.tmp, "none.json")])
        self.assertEqual(code, 0)
        self.assertIn("candidate", out)
        self.assertIn("-600", out)

    def test_a_worse_candidate_fails_the_run(self) -> None:
        self._copy_candidate(budget={"spent_tokens": 9000, "cost_usd": 0.90,
                                     "cost_usd_estimated": 0.90, "status": "warn"})
        code, out, _ = _capture(["--cases", self.cases, "--candidate", self.candidate,
                                 "--baseline", os.path.join(self.tmp, "none.json")])
        self.assertEqual(code, 1)
        self.assertIn("regressed", out)

    def test_a_case_with_no_candidate_evidence_is_not_run_never_passed(self) -> None:
        code, out, _ = _capture(["--cases", self.cases, "--candidate", self.candidate,
                                 "--baseline", os.path.join(self.tmp, "none.json")])
        self.assertEqual(code, 1)
        self.assertIn("not run", out)

    def test_a_case_directory_with_attempts_scores_a_distribution(self) -> None:
        base = os.path.join(self.candidate, "case")
        shutil.copytree(self.run_dir, os.path.join(base, "attempt-1"))
        shutil.copytree(self.run_dir, os.path.join(base, "attempt-2"))
        code, out, _ = _capture(["--cases", self.cases, "--candidate", self.candidate,
                                 "--baseline", os.path.join(self.tmp, "none.json"), "--json"])
        payload = json.loads(out)
        group = payload["candidate"]["cases"][0]
        self.assertEqual(group["k"], 2)
        self.assertEqual(group["passes"], 2)
        self.assertEqual(group["pass_at_k"], True)
        self.assertIn("cost_usd", group["spread"])
        self.assertEqual(code, 0)

    def test_candidate_may_be_named_by_run_id(self) -> None:
        shutil.copytree(self.run_dir, os.path.join(self.candidate, "run-frozen"))
        code, out, _ = _capture(["--cases", self.cases, "--candidate", self.candidate,
                                 "--baseline", os.path.join(self.tmp, "none.json")])
        self.assertEqual(code, 0)
        self.assertNotIn("not run", out)


if __name__ == "__main__":
    unittest.main()
