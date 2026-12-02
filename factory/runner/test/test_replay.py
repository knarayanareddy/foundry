"""Replay tests (R-026) — the journal turned into an offline decision trace.

A replay tool is only worth having if it is (a) faithful to the artifacts,
(b) deterministic, and (c) loud when the evidence has been altered. Those three
are exactly what these tests pin; the formatting is left deliberately loose.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest

from factory.runner.journal import Journal, verify_chain
from factory.runner.ledger import Ledger
from factory.runner.replay import (
    BROKEN,
    ABSENT,
    ReplayError,
    list_runs,
    load,
    replay_cli,
    render,
    steps,
    summary,
)


def _fixture(root: str, run_id: str = "run-issue-5-20261202-101500") -> str:
    """A believable finished run: journal + ledger + state + run log."""
    run_dir = os.path.join(root, run_id)
    os.makedirs(run_dir)
    journal = Journal(run_dir, run_id)
    journal.append("log", message="claimed ticket #5")
    journal.append("budget", stage="wisdom", spent_tokens=1200, status="ok")
    journal.append("log", stage="build", message="branch agent/issue-5-x; head sha-2")
    journal.append("budget", stage="build", spent_tokens=21400, status="exceeded")

    ledger = Ledger(run_dir, run_id)
    ledger.append("admission", outcome="allow", actor="runner")
    ledger.append("gate", stage="build", outcome="deny", reason="out of scope")
    ledger.append("finish", outcome="agent-needs-help")

    with open(os.path.join(run_dir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "run_id": run_id,
            "ticket": 5,
            "outcome": "agent-needs-help",
            "stages": {"wisdom": "ok", "build": "exceeded"},
            "budget": {"spent_tokens": 21400, "limit_tokens": 20000, "status": "exceeded",
                       "cost_usd": 0.1932, "cost_usd_estimated": 0.1932},
        }, fh)
    with open(os.path.join(run_dir, "run-log.md"), "w", encoding="utf-8") as fh:
        fh.write("- claim: ticket #5\n- build: exceeded the budget\n")
    return run_dir


def _capture(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(*args, **kwargs)
    return code, out.getvalue(), err.getvalue()


class TraceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.evidence = self.tmp.name
        self.run_id = "run-issue-5-20261202-101500"
        _fixture(self.evidence, self.run_id)

    def test_trace_is_the_journal_in_order(self) -> None:
        ev = load(self.run_id, self.evidence)
        trace = steps(ev)
        seqs = [s["seq"] for s in trace]
        self.assertEqual(len(seqs), 4)
        self.assertEqual(seqs, sorted(seqs))            # journal order, preserved
        self.assertEqual(len(set(seqs)), len(seqs))     # one entry per event
        self.assertEqual([s["kind"] for s in trace], ["log", "budget", "log", "budget"])
        self.assertIn("claimed ticket #5", trace[0]["what"])
        self.assertIn("21400", trace[3]["what"])

    def test_a_human_is_pointed_at_exceeded_and_denied_decisions(self) -> None:
        ev = load(self.run_id, self.evidence)
        attention = summary(ev)["attention"]
        self.assertTrue(any("exceeded" in text.lower() for text in attention), attention)

    def test_summary_carries_integrity_budget_and_decisions(self) -> None:
        s = summary(load(self.run_id, self.evidence))
        self.assertEqual(s["outcome"], "agent-needs-help")
        self.assertEqual(s["ticket"], 5)
        self.assertEqual(s["integrity"]["journal"], "ok")
        self.assertEqual(s["integrity"]["journal_events"], 4)
        self.assertEqual(s["integrity"]["ledger"], "ok")
        self.assertEqual(s["budget"]["spent_tokens"], 21400)
        self.assertEqual(s["decisions"]["denials"], 1)
        self.assertEqual(s["decisions"]["kinds"], {"admission": 1, "finish": 1, "gate": 1})
        self.assertTrue(s["integrity"]["ledger_head"])
        self.assertIsNotNone(s["duration_seconds"])

    def test_render_names_the_facts_and_the_alert(self) -> None:
        text = render(load(self.run_id, self.evidence))
        self.assertIn("agent-needs-help", text)
        self.assertIn("$0.1932", text)
        self.assertIn("decision trace", text)
        self.assertIn("decision ledger", text)
        self.assertIn("! ", text)  # the attention marker

    def test_zero_cost_is_reported_as_absent_not_as_zero_dollars(self) -> None:
        """$0.00 "reported by the agent" would be a claim; nothing was priced."""
        legacy = os.path.join(self.evidence, "run-issue-9-nocost")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"run_id": "run-issue-9-nocost", "outcome": "agent-done",
                       "budget": {"spent_tokens": 900, "status": "ok", "cost_usd": 0.0}}, fh)
        text = render(load("run-issue-9-nocost", self.evidence))
        self.assertIn("no cost recorded", text)
        self.assertNotIn("reported by the agent", text)

    def test_output_is_deterministic(self) -> None:
        first = _capture(replay_cli, self.run_id, evidence_dir=self.evidence)
        second = _capture(replay_cli, self.run_id, evidence_dir=self.evidence)
        self.assertEqual(first, second)
        self.assertEqual(first[0], 0)


class IntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.evidence = self.tmp.name
        self.run_id = "run-issue-5-20261202-101500"
        self.run_dir = _fixture(self.evidence, self.run_id)

    def _tamper(self, name: str, needle: str, replacement: str) -> None:
        path = os.path.join(self.run_dir, name)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(needle, text)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace(needle, replacement, 1))

    def test_an_altered_journal_is_loud_and_exits_one(self) -> None:
        self._tamper("journal.jsonl", "1200", "1300")
        ev = load(self.run_id, self.evidence)
        self.assertEqual(ev.journal, BROKEN)
        self.assertTrue(ev.journal_problems)
        self.assertIn("INTEGRITY", render(ev))
        code, out, _ = _capture(replay_cli, self.run_id, evidence_dir=self.evidence)
        self.assertEqual(code, 1)
        self.assertIn("INTEGRITY", out)

    def test_an_altered_ledger_is_loud_and_exits_one(self) -> None:
        self._tamper("ledger.jsonl", "out of scope", "in scope")
        ev = load(self.run_id, self.evidence)
        self.assertEqual(ev.ledger, BROKEN)
        code, out, _ = _capture(replay_cli, self.run_id, evidence_dir=self.evidence)
        self.assertEqual(code, 1)
        self.assertIn("INTEGRITY", out)

    def test_absent_artifacts_are_not_a_failure(self) -> None:
        """Evidence that predates the chain still replays (and says so)."""
        legacy = os.path.join(self.evidence, "run-issue-1-legacy")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"run_id": "run-issue-1-legacy", "outcome": "agent-done"}, fh)
        with open(os.path.join(legacy, "run-log.md"), "w", encoding="utf-8") as fh:
            fh.write("- finish: agent-done\n")
        ev = load("run-issue-1-legacy", self.evidence)
        self.assertEqual(ev.journal, ABSENT)
        code, out, _ = _capture(replay_cli, "run-issue-1-legacy", evidence_dir=self.evidence)
        self.assertEqual(code, 0)
        self.assertIn("run-log tail", out)

    def test_no_artifacts_at_all_is_a_clean_refusal(self) -> None:
        empty = os.path.join(self.evidence, "run-issue-2-empty")
        os.makedirs(empty)
        with self.assertRaises(ReplayError):
            load("run-issue-2-empty", self.evidence)
        code, _, err = _capture(replay_cli, "run-issue-2-empty", evidence_dir=self.evidence)
        self.assertEqual(code, 2)
        self.assertIn("nothing to replay", err)

    def test_unknown_run_id_lists_what_can_be_replayed(self) -> None:
        with self.assertRaises(ReplayError) as ctx:
            load("run-issue-404", self.evidence)
        self.assertIn("known runs", str(ctx.exception))
        code, _, err = _capture(replay_cli, "run-issue-404", evidence_dir=self.evidence)
        self.assertEqual(code, 2)
        self.assertIn("no such run", err)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.evidence = self.tmp.name
        self.run_id = "run-issue-5-20261202-101500"
        _fixture(self.evidence, self.run_id)

    def test_json_carries_the_trace_and_the_ledger(self) -> None:
        code, out, _ = _capture(replay_cli, self.run_id, evidence_dir=self.evidence, as_json=True)
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["run_id"], self.run_id)
        self.assertEqual(len(data["trace"]), 4)
        self.assertEqual([e["kind"] for e in data["ledger"]],
                         ["admission", "gate", "finish"])
        # sorted keys make the output diffable between runs
        self.assertEqual(out.strip(), json.dumps(data, indent=2, sort_keys=True))

    def test_list_shows_outcomes_and_which_runs_have_a_journal(self) -> None:
        code, out, _ = _capture(replay_cli, evidence_dir=self.evidence, do_list=True)
        self.assertEqual(code, 0)
        self.assertIn(self.run_id, out)
        self.assertIn("agent-needs-help", out)
        self.assertIn("journal", out)
        runs = list_runs(self.evidence)
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0]["journal"] and runs[0]["ledger"])

    def test_a_missing_run_id_is_usage_not_a_crash(self) -> None:
        code, _, err = _capture(replay_cli, evidence_dir=self.evidence)
        self.assertEqual(code, 2)
        self.assertIn("needs a run id", err)

    def test_journal_verification_still_passes_after_a_real_write(self) -> None:
        """The fixture is a real chain: replay's own reading must agree."""
        from factory.runner.journal import read_journal
        events = read_journal(os.path.join(self.evidence, self.run_id, "journal.jsonl"),
                              strict=True)
        self.assertEqual(verify_chain(events), [])


if __name__ == "__main__":
    unittest.main()
