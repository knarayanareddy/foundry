"""Model-routing tests (G1c) — per-stage routes and reported-cost arithmetic.

Offline, stdlib only. Routes and rates are plain JSON files; the module
resolves stage→model (with at most one fallback per stage) and prices
reported usage. Unpriced models return None — never an invented zero.
"""
import json
import os
import tempfile
import unittest

from factory.runner.models import (
    COST_ESTIMATED,
    COST_REPORTED,
    COST_UNPRICED,
    RouteError,
    cost_for,
    load_rates,
    load_routes,
    price_usage,
    rate_for,
)

ROUTES = {
    "routes": [
        {"stage": "wisdom", "model": "claude-opus-4-6",
         "fallback": "claude-sonnet-4-5"},
        {"stage": "build", "model": "claude-sonnet-4-5"},
    ],
}

RATES = {"rates": {"claude-opus-4-6": 0.045, "claude-sonnet-4-5": 0.009}}


def _write(tmp, name, data):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return path


class RoutesTests(unittest.TestCase):
    def test_stage_resolution_and_fallback(self) -> None:
        tmp = tempfile.mkdtemp()
        routes = load_routes(_write(tmp, "routes.json", ROUTES))
        self.assertEqual(routes.model_for("wisdom"), "claude-opus-4-6")
        self.assertEqual(routes.fallback_for("wisdom"), "claude-sonnet-4-5")
        self.assertEqual(routes.model_for("build"), "claude-sonnet-4-5")
        self.assertIsNone(routes.fallback_for("build"))
        # unrouted stage -> None (caller keeps the CLI default model)
        self.assertIsNone(routes.model_for("fix_round"))

    def test_malformed_routes_fail_loud(self) -> None:
        tmp = tempfile.mkdtemp()
        with self.assertRaises((RouteError, OSError)):
            load_routes(os.path.join(tmp, "nope.json"))
        bad_shapes = [
            {"stages": {}},                                # not {"routes": [...]}
            {"routes": [{"stage": "wisdom", "model": "m", "extra": 1}]},
            {"routes": [{"stage": "nonsense", "model": "m"}]},
            {"routes": [{"stage": "build"}]},              # no model
            {"routes": [{"stage": "build", "model": "m"},
                        {"stage": "build", "model": "n"}]},  # duplicate
            {"routes": ["not-an-object"]},
        ]
        for i, data in enumerate(bad_shapes):
            with self.subTest(shape=i):
                with self.assertRaises(RouteError):
                    load_routes(_write(tmp, f"bad{i}.json", data))

    def test_shipped_data_file_is_loadable_and_sane(self) -> None:
        shipped = os.path.join(os.path.dirname(__file__), "..", "..",
                               "models", "routes.json")
        routes = load_routes(os.path.normpath(shipped))
        for stage in ("wisdom", "build", "fix_round"):
            self.assertIsInstance(routes.model_for(stage), str)
        # as_dict round-trips the stage entries
        self.assertEqual(set(routes.as_dict()["routes"]), {"wisdom", "build",
                                                           "fix_round"})


class RatesTests(unittest.TestCase):
    def test_cost_arithmetic_is_per_1k_tokens(self) -> None:
        tmp = tempfile.mkdtemp()
        rates = load_rates(_write(tmp, "rates.json", RATES))
        self.assertAlmostEqual(cost_for("claude-sonnet-4-5", 1000, rates), 0.009)
        self.assertAlmostEqual(cost_for("claude-opus-4-6", 2500, rates), 0.1125)
        self.assertAlmostEqual(cost_for("claude-opus-4-6", 1_000_000, rates), 45.0)

    def test_unpriced_or_empty_returns_none_never_zero(self) -> None:
        tmp = tempfile.mkdtemp()
        rates = load_rates(_write(tmp, "rates.json", RATES))
        self.assertIsNone(cost_for("claude-future-1", 1000, rates))
        self.assertIsNone(cost_for(None, 1000, rates))
        self.assertIsNone(cost_for("claude-sonnet-4-5", 0, rates))
        self.assertIsNone(cost_for("claude-sonnet-4-5", -5, rates))

    def test_malformed_rates_fail_loud(self) -> None:
        tmp = tempfile.mkdtemp()
        for data in ({"rates": {"m": "cheap"}},        # not a number
                     {"rates": {"m": -1}},              # negative
                     {"rates": []},                     # not an object
                     {"prices": {"m": 1}}):             # wrong top-level key
            with self.subTest(data=data):
                with self.assertRaises(RouteError):
                    load_rates(_write(tmp, "r.json", data))
        with self.assertRaises((RouteError, OSError)):
            load_rates(os.path.join(tmp, "nope.json"))

    def test_shipped_data_file_is_loadable(self) -> None:
        shipped = os.path.join(os.path.dirname(__file__), "..", "..",
                               "models", "rates.json")
        rates = load_rates(os.path.normpath(shipped))
        self.assertTrue(rates)
        for model, rate in rates.items():
            if isinstance(rate, dict):
                self.assertTrue(set(rate) <= {"input", "output"}, model)
                self.assertTrue(all(v > 0 for v in rate.values()), model)
            else:
                self.assertGreater(rate, 0.0, model)


class PricingTests(unittest.TestCase):
    """`price_usage` is what the runner charges from — it must never invent money."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.rates = load_rates(_write(self.tmp, "rates.json", RATES))

    def test_dated_model_id_prices_from_its_family(self) -> None:
        """The CLI is invoked with a dated id; the table names the family.

        Exact-match-only pricing silently charged every live run $0, which is
        exactly the failure this rule exists for.
        """
        self.assertEqual(rate_for("claude-sonnet-4-5-20250929", self.rates), 0.009)
        cost, source = price_usage({"input_tokens": 1000}, self.rates,
                                   model="claude-sonnet-4-5-20250929")
        self.assertAlmostEqual(cost, 0.009)
        self.assertEqual(source, COST_ESTIMATED)

    def test_prefix_must_end_on_a_segment_boundary(self) -> None:
        self.assertIsNone(rate_for("claude-sonnet-45", self.rates))
        self.assertIsNone(rate_for("claude-sonnet-4", self.rates))

    def test_longest_prefix_wins(self) -> None:
        rates = load_rates(_write(self.tmp, "two.json",
                                  {"rates": {"m": 1.0, "m-pro": 2.0}}))
        self.assertEqual(rate_for("m-pro-2026", rates), 2.0)
        self.assertEqual(rate_for("m-mini", rates), 1.0)
        self.assertEqual(rate_for("m", rates), 1.0)  # exact beats prefix

    def test_a_reported_cost_beats_any_estimate(self) -> None:
        cost, source = price_usage({"input_tokens": 1_000_000, "cost_usd": 0.25},
                                   self.rates, model="claude-sonnet-4-5")
        self.assertAlmostEqual(cost, 0.25)
        self.assertEqual(source, COST_REPORTED)

    def test_unpriced_is_none_and_named_not_zero(self) -> None:
        for usage in ({"input_tokens": 1000}, {}, {"input_tokens": "n/a"}):
            with self.subTest(usage=usage):
                cost, source = price_usage(usage, self.rates, model="claude-future-9")
                self.assertIsNone(cost)
                self.assertEqual(source, COST_UNPRICED)

    def test_no_tokens_is_unpriced_even_when_the_model_has_a_rate(self) -> None:
        cost, source = price_usage({"input_tokens": 0, "output_tokens": 0},
                                   self.rates, model="claude-sonnet-4-5")
        self.assertIsNone(cost)
        self.assertEqual(source, COST_UNPRICED)

    def test_split_rate_prices_input_and_output_separately(self) -> None:
        rates = load_rates(_write(self.tmp, "split.json",
                                  {"rates": {"m": {"input": 0.003, "output": 0.015}}}))
        cost, source = price_usage({"input_tokens": 1000, "output_tokens": 1000},
                                   rates, model="m")
        self.assertAlmostEqual(cost, 0.018)
        self.assertEqual(source, COST_ESTIMATED)
        # one side missing is still priced on the side the contract states
        cost2, _ = price_usage({"output_tokens": 2000}, rates, model="m")
        self.assertAlmostEqual(cost2, 0.030)

    def test_malformed_split_rates_fail_loud(self) -> None:
        for data in ({"rates": {"m": {"in": 1}}},        # unknown side
                     {"rates": {"m": {}}},                # empty split
                     {"rates": {"m": {"input": -1}}},     # negative side
                     {"rates": {"m": {"input": "free"}}}):
            with self.subTest(data=data):
                with self.assertRaises(RouteError):
                    load_rates(_write(self.tmp, "bad-split.json", data))


if __name__ == "__main__":
    unittest.main()
