"""Synthetic-monitor tests — real HTTP against an ephemeral Pulse instance."""
import json
import os
import tempfile
import unittest

from factory.monitor import CHECKS, record, run_checks, start_pulse_temp


class MonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_token = os.environ.get("PULSE_API_TOKEN")

    def tearDown(self) -> None:
        if self._saved_token is None:
            os.environ.pop("PULSE_API_TOKEN", None)
        else:
            os.environ["PULSE_API_TOKEN"] = self._saved_token

    def test_self_check_passes_all(self) -> None:
        base_url, token, (store, server) = start_pulse_temp()
        try:
            results = run_checks(base_url, token)
        finally:
            server.server_close()
            store.close()
        failures = [r for r in results if not r["ok"]]
        self.assertEqual(failures, [], msg=str(results))
        self.assertTrue(set(CHECKS) <= {r["name"] for r in results})

    def test_wrong_token_is_detected(self) -> None:
        base_url, _token, (store, server) = start_pulse_temp()
        try:
            results = {r["name"]: r for r in run_checks(base_url, "wrong-token")}
        finally:
            server.server_close()
            store.close()
        # the auth boundary holds; the write checks fail because the token is wrong
        self.assertTrue(results["entries_rejects_wrong_token"]["ok"])
        self.assertFalse(results["entry_created"]["ok"])

    def test_record_writes_json_evidence(self) -> None:
        tmp = tempfile.mkdtemp()
        results = [{"name": "x", "ok": True, "detail": ""}]
        path = record(results, "test", "http://example", out_dir=tmp)
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["passed"], 1)
        self.assertEqual(payload["mode"], "test")


if __name__ == "__main__":
    unittest.main()
