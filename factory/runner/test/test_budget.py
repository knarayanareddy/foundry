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


if __name__ == "__main__":
    unittest.main()
