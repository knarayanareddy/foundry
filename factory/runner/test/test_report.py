"""Evidence-report + serve tests (G3b) — offline, from fixture runs.

Plan-06 G3b's offline list: render from fixture runs (chain, gauges, events
present); the output HTML contains zero external references (the
preview-sandbox rule, tested); serve-mode smoke (GET / returns 200,
GET /evidence/... serves, POST returns 405).

The fixtures are REAL runs: a two-ticket fan-out sweep through the actual
Runner writes real journals, ledgers, head anchors, and a sweep summary —
then one ledger is tampered with, and the page must show the chain broken.
A viewer that cannot tell a broken chain from a verified one is worse than
no viewer.
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

from ..agent import StubAgent
from ..forge import Review, StubForge
from ..gitops import SimGit
from ..ledger import LEDGER_NAME
from ..report import collect_runs, collect_sweeps, render_report
from ..runner import LABEL_DONE, LABEL_READY, Runner, RunnerConfig
from ..status import EvidenceServer

CONFORMING_BODY = (
    "## What/Why\nSomething useful.\n\n"
    "## Acceptance criteria\n- [ ] Criterion one\n\n"
    "## Must not break\n- Existing behavior\n"
)
SCOPED_BODY = CONFORMING_BODY + "\n## Allowed files\n- pulse/digest.py\n- tests/test_digest.py\n"

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))


class ReportFixture(unittest.TestCase):
    """Builds a real evidence dir: two swept runs (N=2, parallel) + a sweep
    summary, then tampers with one run's ledger tail."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.evidence = os.path.join(self.tmp.name, "evidence")
        self.runs = os.path.join(self.evidence, "runs")
        os.makedirs(self.runs)

        class Hook(StubForge):
            def create_pr(self, branch, title, body, head_sha):
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [
                    Review(sha=head_sha, status="completed", findings=[]),
                ])
                return pr

        forge = Hook()
        for n in (7, 8):
            forge.seed_ticket(n, "owner", f"Ticket number {n}", SCOPED_BODY,
                              labels=[LABEL_READY])
        git = SimGit()
        cfg = RunnerConfig(owner="owner", evidence_dir=self.runs,
                           sweep_budget_tokens=10_000)
        runner = Runner(cfg, forge, git, StubAgent(), evidence_dir=self.runs)
        runner.config.check_runner = lambda: (True, "ok")
        self.result = runner.sweep_fanout(parallel=2)
        assert self.result["outcome"] == "done", self.result

        # tamper: corrupt the LAST ledger line of ticket 8's run — the chain
        # must render as BROKEN, the other as verified
        run_dirs = sorted(d for d in os.listdir(self.runs)
                          if d.startswith("run-issue-8"))
        self.assertEqual(len(run_dirs), 1)
        ledger_path = os.path.join(self.runs, run_dirs[0], LEDGER_NAME)
        with open(ledger_path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertTrue(lines)
        entry = json.loads(lines[-1])
        entry["outcome"] = "tampered"  # hash no longer matches the content
        lines[-1] = json.dumps(entry, sort_keys=True, separators=(",", ":"))
        with open(ledger_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        self.broken_run = run_dirs[0]
        self.good_run = sorted(d for d in os.listdir(self.runs)
                               if d.startswith("run-issue-7"))[0]
        self.html = render_report(self.runs, generated_at="2026-12-02 00:00 UTC")

    def tearDown(self) -> None:
        self.tmp.cleanup()


class RenderTests(ReportFixture):
    def test_chain_gauges_and_events_present(self) -> None:
        # both runs are on the page, with their ids
        self.assertIn(self.good_run, self.html)
        self.assertIn(self.broken_run, self.html)
        # ledger chain visualization: hashes, head anchor, verify status
        self.assertIn("ledger chain", self.html)
        self.assertIn("chain verified", self.html)
        self.assertIn("head anchor", self.html)
        # the tampered chain is shown BROKEN — the viewer cannot be fooled
        self.assertIn("CHAIN BROKEN", self.html)
        # budget gauge with real numbers from the sweep's runs
        self.assertIn("tokens", self.html)
        self.assertIn("gauge", self.html)
        # journal timeline + dispositions + sweep results
        self.assertIn("journal timeline", self.html)
        self.assertIn("finish:", self.html)
        self.assertIn(LABEL_DONE, self.html)  # the done badge renders verbatim
        self.assertIn("Fan-out sweeps", self.html)
        self.assertIn(self.result["sweep_id"], self.html)
        # summary line counts the runs and the broken chain
        self.assertIn("2</strong> run(s)", self.html)
        self.assertIn("chains broken", self.html)

    def test_newest_first_ordering(self) -> None:
        runs = collect_runs(self.runs)
        self.assertEqual(len(runs), 2)
        # run ids embed UTC timestamps + a uuid; both tickets were swept in
        # the same second, so order by id is stable — and the PAGE must show
        # the newer card first (card headers are the <code>run-id</code> in
        # the h3; the summary's broken-chain list is plain text, not a card)
        ids = [r["run_id"] for r in runs]
        self.assertEqual(ids, sorted(ids, reverse=True))
        card_8 = self.html.index(f"<code>{self.broken_run}</code>")
        card_7 = self.html.index(f"<code>{self.good_run}</code>")
        self.assertLess(card_8, card_7)

    def test_collect_sweeps_reads_the_summary(self) -> None:
        sweeps = collect_sweeps(self.runs)
        self.assertEqual(len(sweeps), 1)
        self.assertEqual(sweeps[0]["sweep_id"], self.result["sweep_id"])
        self.assertEqual(sorted(sweeps[0]["tickets"]), ["7", "8"])

    def test_zero_external_references(self) -> None:
        lowered = self.html.lower()
        for pattern in ("<script", "<link", "<img", "src=", "href=",
                        "@import", "url(", "javascript:", "<iframe",
                        "<object", "<embed"):
            self.assertNotIn(pattern, lowered,
                             f"external-reference pattern leaked: {pattern}")

    def test_empty_evidence_dir_renders_honestly(self) -> None:
        empty = tempfile.mkdtemp()
        page = render_report(empty)
        self.assertIn("No runs yet", page)
        self.assertIn("No fan-out sweeps", page)

    def test_tampered_chain_verification_is_not_cached_as_ok(self) -> None:
        # collect_run re-verifies on every render — the fixture's tamper is
        # visible in the data structure itself, not just the HTML
        runs = {r["name"]: r for r in collect_runs(self.runs)}
        self.assertFalse(runs[self.broken_run]["ledger_ok"])
        self.assertTrue(runs[self.good_run]["ledger_ok"])


class ServeTests(ReportFixture):
    def setUp(self) -> None:
        super().setUp()
        self.server = EvidenceServer("127.0.0.1", 0, self.evidence, self.runs)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)
        super().tearDown()

    def test_root_serves_the_dashboard(self) -> None:
        """`/` became the dashboard in roadmap 7; the full report moved to
        `/report` and is still served (asserted next)."""
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/html", resp.headers["Content-Type"])
            body = resp.read().decode("utf-8")
        self.assertIn("factory dashboard", body)
        self.assertIn(self.good_run, body)

    def test_report_is_served_under_its_own_path(self) -> None:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/report", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        self.assertIn("Foundry evidence report", body)
        self.assertIn(self.good_run, body)

    def test_evidence_files_serve_as_text(self) -> None:
        url = (f"http://127.0.0.1:{self.port}/evidence/runs/"
               f"{self.good_run}/{LEDGER_NAME}")
        with urllib.request.urlopen(url, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/plain", resp.headers["Content-Type"])
            lines = [ln for ln in resp.read().decode("utf-8").splitlines()
                     if ln.strip()]
        self.assertTrue(lines)
        json.loads(lines[0])  # real ledger content, parseable

    def test_traversal_outside_the_root_is_404(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/evidence/runs/../../__init__.py")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 404)
        resp.read()
        conn.close()

    def test_unknown_path_is_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/nope", timeout=10)
        self.assertEqual(ctx.exception.code, 404)

    def test_write_methods_are_405(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/", b"tamper attempt")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 405)
        self.assertEqual(resp.getheader("Allow"), "GET, HEAD")
        resp.read()
        conn.request("DELETE", f"/evidence/runs/{self.good_run}/{LEDGER_NAME}")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 405)
        resp.read()
        conn.close()
        # the evidence is untouched — structurally read-only
        self.assertTrue(os.path.exists(
            os.path.join(self.runs, self.good_run, LEDGER_NAME)))


class StatusPageScriptTests(unittest.TestCase):
    """`scripts/status_page.py` writes BOTH pages, and honours the flags."""

    def test_script_writes_kpi_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = os.path.join(tmp, "runs")
            os.makedirs(runs)
            # one real run so the pages have something to render
            evidence = os.path.join(tmp, "ev")
            os.makedirs(evidence)
            from ..runner import RunLog
            log = RunLog("run-issue-99-scripted", runs)
            log.line("claim", "scripted fixture")
            log.ledger_event("run", stage="start", ticket=99)
            log.record("outcome", "agent-done")
            log.record("budget", {"spent_tokens": 10, "limit_tokens": None,
                                  "fraction": None, "status": "ok",
                                  "cost_usd": 0.0, "charges": []})
            status_out = os.path.join(tmp, "status.html")
            report_out = os.path.join(tmp, "report.html")
            proc = subprocess.run(
                [sys.executable,
                 os.path.join(REPO_ROOT, "scripts", "status_page.py"),
                 "--runs-dir", runs,
                 "--monitor-dir", os.path.join(tmp, "monitoring"),
                 "--status-out", status_out,
                 "--report-out", report_out],
                capture_output=True, text=True, timeout=120, cwd=REPO_ROOT)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            for path in (status_out, report_out):
                self.assertTrue(os.path.exists(path), path)
                with open(path, encoding="utf-8") as fh:
                    page = fh.read()
                self.assertIn("<!doctype html>", page.lower())
                self.assertNotIn("<script", page.lower())
            with open(report_out, encoding="utf-8") as fh:
                report = fh.read()
            self.assertIn("run-issue-99-scripted", report)
            self.assertIn("chain verified", report)


if __name__ == "__main__":
    unittest.main()