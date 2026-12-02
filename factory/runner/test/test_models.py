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
    RouteError,
    cost_for,
    load_rates,
    load_routes,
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
            self.assertGreater(rate, 0.0)


if __name__ == "__main__":
    unittest.main()
