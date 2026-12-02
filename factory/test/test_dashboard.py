"""Dashboard v1 — the page must not be able to lie, and must not be able to
write.

Two families of test: the pure renderers (deterministic, escaped, honest about
missing numbers) and the read-only server that serves them (routes, JSON, 404s,
405 on every write method, path traversal refused).
"""
import http.client
import json
import os
import re
import shutil
import tempfile
import threading
import unittest

from factory import dashboard as dash
from factory.runner import status
from factory.runner.replay import list_runs

EVIDENCE = "evidence"


def _runs() -> list[dict]:
    return list_runs(os.path.join(EVIDENCE, "runs"))


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.board = dash.board_view(EVIDENCE)
        cls.evals = dash.eval_view()

    def test_home_shows_the_numbers_a_buyer_asks_for(self) -> None:
        page = dash.render_home(self.board, self.evals, "2026-12-01 00:00 UTC")
        for label in ("done", "gate pass rate", "measured spend", "per done run",
                      "tokens charged", "evidence", "evals"):
            self.assertIn(label, page, label)
        self.assertIn("Recent runs", page)

    def test_home_links_every_row_to_its_run(self) -> None:
        page = dash.render_home(self.board, self.evals)
        shown = self.board["runs"][:dash.ROWS_HOME]
        self.assertTrue(shown)
        for row in shown:
            self.assertIn(f'href="/runs/{row["run_id"]}"', page)

    def test_home_is_deterministic(self) -> None:
        a = dash.render_home(self.board, self.evals, "fixed")
        b = dash.render_home(dash.board_view(EVIDENCE), dash.eval_view(), "fixed")
        self.assertEqual(a, b)

    def test_a_broken_chain_is_visible_not_averaged_away(self) -> None:
        board = json.loads(json.dumps(self.board))
        board["totals"]["broken_evidence"] = 2
        page = dash.render_home(board, self.evals)
        self.assertIn("2 broken", page)

    def test_eval_page_states_what_is_not_scored(self) -> None:
        page = dash.render_evals(self.evals)
        self.assertIn("never scored", page)
        self.assertIn("pass@1", page)

    def test_eval_view_scores_the_frozen_cases(self) -> None:
        self.assertEqual(self.evals["error"], "")
        self.assertEqual(len(self.evals["cases"]), 10)
        self.assertEqual(self.evals["totals"]["solved"], 10)

    def test_a_missing_cases_dir_is_reported_not_raised(self) -> None:
        view = dash.eval_view(cases_dir="/nonexistent/cases")
        self.assertTrue(view["error"])
        self.assertEqual(view["cases"], [])
        self.assertIn("bad", dash.render_evals(view))

    def test_run_page_carries_the_trace_and_raw_links(self) -> None:
        run_id = _runs()[0]["run_id"]
        view = dash.run_view(EVIDENCE, run_id)
        page = dash.render_run(view)
        self.assertIn(f"/evidence/runs/{run_id}/journal.jsonl", page)
        self.assertIn(f"/evidence/runs/{run_id}/ledger.jsonl", page)
        self.assertIn("Trace", page)
        self.assertIn("replay:", page)

    def test_html_in_a_value_is_escaped(self) -> None:
        view = dash.run_view(EVIDENCE, _runs()[0]["run_id"])
        view = dict(view, trace="<script>alert(1)</script>")
        page = dash.render_run(view)
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_a_run_id_that_is_not_on_disk_is_none(self) -> None:
        for bad in ("../../etc/passwd", "..", "nope", "", "evidence"):
            self.assertIsNone(dash.run_view(EVIDENCE, bad), bad)

    def test_runs_page_covers_every_run_on_disk(self) -> None:
        page = dash.render_runs(self.board)
        self.assertEqual(page.count('href="/runs/'), self.board["available"])


class ServerTests(unittest.TestCase):
    """The server that serves the page: read-only, or not useful."""

    @classmethod
    def setUpClass(cls) -> None:
        # the handler logs a line per request; the test log is not the access log
        cls._log = status.EvidenceHandler.log_message
        status.EvidenceHandler.log_message = lambda *a, **k: None
        cls.server = status.EvidenceServer("127.0.0.1", 0, EVIDENCE)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        status.EvidenceHandler.log_message = cls._log

    def _get(self, path: str, method: str = "GET"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, resp.getheader("Content-Type") or "", body
        finally:
            conn.close()

    def test_dashboard_is_the_home_page(self) -> None:
        code, ctype, body = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"gate pass rate", body)

    def test_runs_and_one_run(self) -> None:
        code, _, body = self._get("/runs")
        self.assertEqual(code, 200)
        run_id = _runs()[0]["run_id"]
        self.assertIn(run_id.encode(), body)
        code, _, run_page = self._get(f"/runs/{run_id}")
        self.assertEqual(code, 200)
        self.assertIn(b"Trace", run_page)

    def test_evals_page(self) -> None:
        code, _, body = self._get("/evals")
        self.assertEqual(code, 200)
        self.assertIn(b"Eval cases", body)

    def test_full_report_is_still_served_under_its_own_path(self) -> None:
        for path in ("/report", "/report.html"):
            code, _, body = self._get(path)
            self.assertEqual(code, 200, path)
            self.assertIn(b"<html", body[:200].lower())

    def test_json_endpoints_are_sorted_and_parseable(self) -> None:
        for path in ("/api/board.json", "/api/evals.json"):
            code, ctype, body = self._get(path)
            self.assertEqual(code, 200, path)
            self.assertIn("application/json", ctype)
            payload = json.loads(body)
            self.assertEqual(list(payload), sorted(payload), path)

    def test_one_run_json(self) -> None:
        run_id = _runs()[0]["run_id"]
        code, _, body = self._get(f"/api/run/{run_id}.json")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["run_id"], run_id)

    def test_unknown_run_is_404(self) -> None:
        for path in ("/runs/no-such-run", "/api/run/no-such-run.json"):
            self.assertEqual(self._get(path)[0], 404, path)

    def test_traversal_is_404_not_a_file(self) -> None:
        code, _, body = self._get("/evidence/../.github/workflows/ci.yml")
        self.assertEqual(code, 404)
        self.assertNotIn(b"permissions", body)

    def test_raw_evidence_is_served(self) -> None:
        run_id = _runs()[0]["run_id"]
        code, _, body = self._get(f"/evidence/runs/{run_id}/ledger.jsonl")
        self.assertEqual(code, 200)
        self.assertTrue(body.startswith(b"{"))

    def test_every_write_method_is_405(self) -> None:
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            code, _, _ = self._get("/", method=method)
            self.assertEqual(code, 405, method)

    def test_head_has_no_body_and_matches_get_length(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request("HEAD", "/")
            resp = conn.getresponse()
            head_len = resp.getheader("Content-Length")
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), b"")
        finally:
            conn.close()
        _, _, body = self._get("/")
        self.assertEqual(int(head_len), len(body))

    def test_unknown_route_is_404(self) -> None:
        self.assertEqual(self._get("/nope")[0], 404)


class EmptyEvidenceTests(unittest.TestCase):
    """A dashboard with nothing behind it must say so, not 500."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.makedirs(os.path.join(self.tmp, "runs"))

    def test_empty_evidence_renders_an_invitation(self) -> None:
        board = dash.board_view(self.tmp)
        self.assertEqual(board["available"], 0)
        page = dash.render_home(board, dash.eval_view())
        self.assertIn("make simulate", page)

    def test_no_run_is_found_in_an_empty_root(self) -> None:
        self.assertIsNone(dash.run_view(self.tmp, "run-whatever"))

    def test_navigation_is_on_every_page(self) -> None:
        board = dash.board_view(self.tmp)
        for page in (dash.render_home(board, dash.eval_view()),
                     dash.render_runs(board),
                     dash.render_evals(dash.eval_view())):
            for link in ('href="/runs"', 'href="/evals"', 'href="/report"'):
                self.assertIn(link, page)


if __name__ == "__main__":
    unittest.main()
