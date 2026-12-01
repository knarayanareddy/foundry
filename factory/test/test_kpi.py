"""KPI extraction tests — synthetic evidence, exact numbers."""
import json
import os
import tempfile
import unittest

from factory.kpi import collect, format_markdown


class KpiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def _run(self, run_id: str, outcome: str, *, fix_rounds: int = 1,
             telemetry: dict | None = None) -> None:
        d = os.path.join(self.dir, run_id)
        os.makedirs(d, exist_ok=True)
        state = {"run_id": run_id, "outcome": outcome,
                 "stages": {"claim": "t", "finish": "t"}}
        if telemetry:
            state["telemetry"] = telemetry
        with open(os.path.join(d, "state.json"), "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        fix_lines = "".join(
            f"- `t` **fix_round_{i}**: changed: x; head a -> b\n"
            for i in range(1, fix_rounds + 1))
        log = (f"# Factory run {run_id}\n"
               f"- `t` **claim**: claimed\n"
               f"- `t` **review**: status=completed; findings=2; "
               f"open High/Medium blockers=1\n"
               + fix_lines +
               f"- `t` **finish**: {outcome}\n")
        with open(os.path.join(d, "run-log.md"), "w", encoding="utf-8") as fh:
            fh.write(log)

    def test_collect_counts_and_rates(self) -> None:
        self._run("run-issue-1-x", "agent-done")
        self._run("run-issue-2-y", "agent-needs-help", fix_rounds=0)
        self._run("run-issue-3-z", "agent-stuck", fix_rounds=0)
        k = collect(self.dir)
        self.assertEqual(k["total_runs"], 3)
        self.assertEqual(k["by_outcome"], {"agent-done": 1, "agent-needs-help": 1,
                                           "agent-stuck": 1})
        self.assertEqual(k["gate_pass_rate"], round(1 / 3, 3))
        self.assertEqual(k["human_intervention_rate"], round(2 / 3, 3))
        self.assertEqual(k["fix_round_distribution"], {"1": 1})
        self.assertEqual(k["findings_total"], 6)  # 2 per run x 3 runs
        md = format_markdown(k)
        self.assertIn("Gate pass rate", md)
        self.assertIn("run-issue-1-x", md)

    def test_telemetry_sums(self) -> None:
        self._run("run-issue-1-x", "agent-done",
                  telemetry={"input_tokens": 100, "output_tokens": 50, "cost_usd": 0.01})
        self._run("run-issue-2-y", "agent-done",
                  telemetry={"input_tokens": 200, "output_tokens": 25, "cost_usd": 0.02})
        k = collect(self.dir)
        self.assertEqual(k["telemetry"]["input_tokens"], 300)
        self.assertEqual(k["telemetry"]["output_tokens"], 75)
        self.assertEqual(k["telemetry"]["cost_usd"], 0.03)

    def test_empty_and_broken_evidence(self) -> None:
        k = collect(os.path.join(self.dir, "does-not-exist"))
        self.assertEqual(k["total_runs"], 0)
        self.assertIsNone(k["gate_pass_rate"])
        # unreadable state.json is skipped, never guessed
        d = os.path.join(self.dir, "run-issue-9-broken")
        os.makedirs(d)
        with open(os.path.join(d, "state.json"), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertEqual(collect(self.dir)["total_runs"], 0)


if __name__ == "__main__":
    unittest.main()
