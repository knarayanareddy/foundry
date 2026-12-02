"""G3 budget-meter tests — charging, warn/exceeded checkpoints, degradation.

Offline, stdlib only. These pin the meter's contract: reported usage
accumulates, the warn fraction fires before the ceiling, `exceeded` stops the
run at the next checkpoint, and missing/garbage telemetry charges zero instead
of crashing (an agent that lies about usage is a ledger-visible problem, not
a runner outage).
"""
import unittest

from factory.runner.budget import EXCEEDED, OK, SIM_BUDGET_TOKENS, WARN, Budget


class BudgetTests(unittest.TestCase):
    def test_charge_accumulates_tokens_and_cost(self) -> None:
        b = Budget(limit_tokens=1000)
        snap = b.charge({"input_tokens": 100, "output_tokens": 50, "cost_usd": 0.01}, "wisdom")
        self.assertEqual(snap.spent_tokens, 150)
        self.assertAlmostEqual(snap.cost_usd, 0.01)
        snap = b.charge({"input_tokens": 200, "output_tokens": 100}, "build")
        self.assertEqual(snap.spent_tokens, 450)
        self.assertAlmostEqual(snap.cost_usd, 0.01)
        self.assertEqual([c["stage"] for c in snap.charges], ["wisdom", "build"])

    def test_unlimited_budget_is_always_ok(self) -> None:
        b = Budget()
        for _ in range(100):
            status, snap = b.checkpoint("build")
            self.assertEqual(status, OK)
        self.assertIsNone(snap.fraction)
        b.charge({"input_tokens": 10**9}, "build")
        self.assertEqual(b.status(), OK)

    def test_warn_fires_before_the_ceiling(self) -> None:
        b = Budget(limit_tokens=1000, warn_fraction=0.8)
        b.charge({"input_tokens": 799}, "wisdom")
        self.assertEqual(b.status(), OK)
        b.charge({"input_tokens": 1}, "build")  # 800 == warn threshold
        self.assertEqual(b.status(), WARN)
        status, snap = b.checkpoint("fix_round_1")
        self.assertEqual(status, WARN)
        self.assertAlmostEqual(snap.fraction, 0.8)

    def test_exceeded_stops_at_the_ceiling(self) -> None:
        b = Budget(limit_tokens=1000)
        b.charge({"input_tokens": 1000}, "build")
        # exactly at the limit is not exceeded — but it is past the warn line
        self.assertEqual(b.status(), WARN)
        b.charge({"input_tokens": 1}, "fix_round_1")
        self.assertEqual(b.status(), EXCEEDED)
        status, snap = b.checkpoint("fix_round_2")
        self.assertEqual(status, EXCEEDED)
        self.assertGreater(snap.spent_tokens, snap.limit_tokens)

    def test_missing_or_garbage_usage_charges_zero(self) -> None:
        b = Budget(limit_tokens=100)
        snap = b.charge(None, "wisdom")
        self.assertEqual(snap.spent_tokens, 0)
        snap = b.charge({}, "build")
        self.assertEqual(snap.spent_tokens, 0)
        snap = b.charge({"input_tokens": "lots", "output_tokens": None}, "fix")
        self.assertEqual(snap.spent_tokens, 0)
        snap = b.charge({"input_tokens": -5}, "fix")  # negative garbage -> 0
        self.assertEqual(snap.spent_tokens, 0)
        self.assertEqual(b.status(), OK)

    def test_snapshot_is_json_serializable(self) -> None:
        import json
        b = Budget(limit_tokens=SIM_BUDGET_TOKENS)
        b.charge({"input_tokens": 1200, "output_tokens": 340, "cost_usd": 0.018}, "wisdom")
        snap = b.snapshot().as_dict()
        round_tripped = json.loads(json.dumps(snap))
        self.assertEqual(round_tripped, snap)
        self.assertEqual(snap["limit_tokens"], SIM_BUDGET_TOKENS)

    def test_invalid_configuration_fails_loudly(self) -> None:
        with self.assertRaises(ValueError):
            Budget(limit_tokens=0)
        with self.assertRaises(ValueError):
            Budget(limit_tokens=-5)
        with self.assertRaises(ValueError):
            Budget(limit_tokens=100, warn_fraction=0.0)
        with self.assertRaises(ValueError):
            Budget(limit_tokens=100, warn_fraction=1.5)

    def test_checkpoint_spends_nothing(self) -> None:
        b = Budget(limit_tokens=1000)
        before = b.spent
        for _ in range(5):
            b.checkpoint("build")
        self.assertEqual(b.spent, before)
        self.assertEqual(b.charges, [])


class CostProvenanceTests(unittest.TestCase):
    """Every charge says where its money came from (see models.py)."""

    def test_a_reported_cost_is_marked_reported(self) -> None:
        snap = Budget().charge({"input_tokens": 10, "cost_usd": 0.02}, "build")
        self.assertEqual(snap.charges[-1]["cost_source"], "reported")
        self.assertEqual(snap.cost_usd_estimated, 0.0)

    def test_an_estimated_cost_is_counted_separately(self) -> None:
        b = Budget()
        b.charge({"input_tokens": 100, "cost_usd": 0.05, "cost_source": "estimated"}, "build")
        snap = b.charge({"input_tokens": 100, "cost_usd": 0.01, "cost_source": "reported"},
                        "fix_round")
        self.assertAlmostEqual(snap.cost_usd, 0.06)
        self.assertAlmostEqual(snap.cost_usd_estimated, 0.05)
        self.assertEqual([c["cost_source"] for c in snap.charges],
                         ["estimated", "reported"])

    def test_a_charge_with_no_cost_is_marked_unpriced(self) -> None:
        snap = Budget().charge({"input_tokens": 500}, "wisdom")
        self.assertEqual(snap.charges[-1]["cost_source"], "unpriced")
        self.assertEqual(snap.cost_usd, 0.0)

    def test_snapshot_carries_the_estimate_split(self) -> None:
        b = Budget(limit_tokens=1000)
        b.charge({"input_tokens": 100, "cost_usd": 0.02, "cost_source": "estimated"}, "build")
        d = b.snapshot().as_dict()
        self.assertEqual(d["cost_usd"], 0.02)
        self.assertEqual(d["cost_usd_estimated"], 0.02)


if __name__ == "__main__":
    unittest.main()
