"""Board tests — the last-N-runs table must be honest before it is pretty.

The board is the first thing anyone opens, so the properties that matter are:
newest-first ordering across mixed evidence (journaled and pre-chain runs), the
cost split labelled as measured or estimated, a broken chain shown loudly rather
than hidden, and deterministic output so two boards can be diffed.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest

from factory.board import collect, main, render_html, render_markdown
from factory.runner.journal import Journal
from factory.runner.ledger import Ledger


def _run(root, run_id, outcome="agent-done", stages=None, budget=None,
         journal=True, ledger=True):
    run_dir = os.path.join(root, run_id)
    os.makedirs(run_dir, exist_ok=True)
    if journal:
        j = Journal(run_dir, run_id)
        j.append("log", message=f"claimed {run_id}")
        j.append("budget", stage="build", spent_tokens=(budget or {}).get("spent_tokens", 0),
                 status="ok")
    if ledger:
        led = Ledger(run_dir, run_id)
        led.append("run", stage="claim", outcome="allow")
        led.append("gate", stage="build", outcome=outcome)
    state = {"run_id": run_id, "ticket": 7, "outcome": outcome,
             "stages": stages if stages is not None else {"claim": "ok", "build": "ok"}}
    if budget is not None:
        state["budget"] = budget
    with open(os.path.join(run_dir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    with open(os.path.join(run_dir, "run-log.md"), "w", encoding="utf-8") as fh:
        fh.write("- claim\n")
    return run_dir


def _capture(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(*a, **kw)
    return code, out.getvalue(), err.getvalue()


class BoardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.evidence = self.tmp.name

    def test_rows_are_newest_first_across_mixed_evidence(self) -> None:
        """A pre-chain run must not sort above every journaled run.

        The ids and ISO timestamps are different shapes; mixing them in one
        string key put `run-issue-9-…` above all evidence with a real clock.
        """
        _run(self.evidence, "run-issue-9-20261201-231025", journal=False, ledger=False)
        _run(self.evidence, "run-issue-7-20261202-065314")
        board = collect(self.evidence, rows=5)
        self.assertEqual([r["run_id"] for r in board["runs"]],
                         ["run-issue-7-20261202-065314",
                          "run-issue-9-20261201-231025"])

    def test_runs_flag_limits_rows_and_totals(self) -> None:
        for day in (1, 2, 3):
            _run(self.evidence, f"run-issue-{day}-20261202-00000{day}",
                 outcome="agent-done" if day < 3 else "agent-needs-help")
        board = collect(self.evidence, rows=2)
        self.assertEqual(board["rows"], 2)
        self.assertEqual(board["available"], 3)
        self.assertEqual(board["totals"]["runs"], 2)
        # ids time-stamp at 00:00:0N, so the window is the two newest runs.
        self.assertEqual([r["run_id"] for r in board["runs"]],
                         ["run-issue-3-20261202-000003", "run-issue-2-20261202-000002"])
        self.assertEqual({r["outcome"] for r in board["runs"]},
                         {"agent-done", "agent-needs-help"})

    def test_totals_describe_the_selected_window(self) -> None:
        _run(self.evidence, "run-issue-1-20261202-000001", outcome="agent-done",
             budget={"spent_tokens": 1000, "limit_tokens": 120000, "status": "ok",
                     "cost_usd": 0.10, "cost_usd_estimated": 0.10})
        _run(self.evidence, "run-issue-2-20261202-000002", outcome="agent-needs-help",
             budget={"spent_tokens": 3000, "limit_tokens": 120000, "status": "warn",
                     "cost_usd": 0.30, "cost_usd_estimated": 0.30})
        t = collect(self.evidence)["totals"]
        self.assertEqual(t["runs"], 2)
        self.assertEqual(t["done"], 1)
        self.assertEqual(t["needs_help"], 1)
        self.assertEqual(t["gate_pass_rate"], 0.5)
        self.assertEqual(t["tokens"], 4000)
        self.assertAlmostEqual(t["cost_usd"], 0.4)
        self.assertAlmostEqual(t["cost_per_done_run_usd"], 0.4)

    def test_rounds_come_from_recorded_stage_names(self) -> None:
        _run(self.evidence, "run-issue-5-20261202-000005",
             stages={"claim": "ok", "build": "ok", "fix_round_1": "ok", "fix_round_2": "ok"})
        _run(self.evidence, "run-issue-6-20261202-000006", stages={"claim": "ok"})
        rows = {r["run_id"]: r for r in collect(self.evidence)["runs"]}
        self.assertEqual(rows["run-issue-5-20261202-000005"]["rounds"], 2)
        self.assertEqual(rows["run-issue-6-20261202-000006"]["rounds"], 0)

    def test_cost_cell_labels_the_estimated_share(self) -> None:
        _run(self.evidence, "run-issue-1-20261202-000001",
             budget={"spent_tokens": 1000, "status": "ok",
                     "cost_usd": 0.20, "cost_usd_estimated": 0.05})
        _run(self.evidence, "run-issue-2-20261202-000002",
             budget={"spent_tokens": 500, "status": "ok",
                     "cost_usd": 0.30, "cost_usd_estimated": 0.0})
        text = render_markdown(collect(self.evidence))
        self.assertIn("$0.20 ($0.05 est.)", text)   # a priced run says so
        self.assertIn("$0.30", text)                # a measured run is not qualified

    def test_integrity_column_distinguishes_ok_chainless_and_broken(self) -> None:
        _run(self.evidence, "run-issue-1-20261202-000001")
        _run(self.evidence, "run-issue-2-20261202-000002", journal=False, ledger=False)
        broken = _run(self.evidence, "run-issue-3-20261202-000003")
        path = os.path.join(broken, "journal.jsonl")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace("claimed", "claimd", 1))
        rows = {r["run_id"]: r for r in collect(self.evidence)["runs"]}
        self.assertEqual(rows["run-issue-1-20261202-000001"]["journal"], "ok")
        self.assertEqual(rows["run-issue-2-20261202-000002"]["journal"], "absent")
        self.assertEqual(rows["run-issue-3-20261202-000003"]["journal"], "broken")
        self.assertIn("BROKEN (journal)", render_markdown(collect(self.evidence)))

    def test_a_broken_chain_fails_the_command(self) -> None:
        broken = _run(self.evidence, "run-issue-3-20261202-000003")
        with open(os.path.join(broken, "ledger.jsonl"), encoding="utf-8") as fh:
            text = fh.read()
        with open(os.path.join(broken, "ledger.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(text.replace("agent-done", "agent-donex", 1))
        code, out, _ = _capture(main, ["--dir", self.evidence])
        self.assertEqual(code, 1)
        self.assertIn("broken", out.lower())
        self.assertIn("BROKEN", out)

    def test_unreadable_evidence_is_reported_not_dropped(self) -> None:
        os.makedirs(os.path.join(self.evidence, "run-issue-4-empty"))
        _run(self.evidence, "run-issue-1-20261202-000001")
        board = collect(self.evidence)
        self.assertEqual(board["rows"], 1)
        self.assertEqual(len(board["skipped"]), 1)
        self.assertIn("run-issue-4-empty", board["skipped"][0])
        self.assertIn("Unreadable evidence", render_markdown(board))

    def test_empty_evidence_dir_is_a_valid_empty_board(self) -> None:
        code, out, _ = _capture(main, ["--dir", self.evidence])
        self.assertEqual(code, 0)
        self.assertIn("last 0", out)

    def test_html_is_static_and_escaped(self) -> None:
        _run(self.evidence, "run-issue-1-20261202-000001",
             outcome="agent-done<script>alert(1)</script>")
        page = render_html(collect(self.evidence))
        self.assertIn("<!doctype html>", page.lower())
        self.assertNotIn("<script", page.lower())          # escaped, not executed
        self.assertIn("&lt;script&gt;", page)

    def test_output_is_deterministic_and_json_is_sorted(self) -> None:
        _run(self.evidence, "run-issue-1-20261202-000001")
        first = _capture(main, ["--dir", self.evidence, "--json"])
        second = _capture(main, ["--dir", self.evidence, "--json"])
        self.assertEqual(first, second)
        self.assertEqual(first[1].strip(), json.dumps(json.loads(first[1]), indent=2,
                                                      sort_keys=True))
        self.assertEqual(_capture(main, ["--dir", self.evidence]),
                         _capture(main, ["--dir", self.evidence]))

    def test_out_writes_the_page_and_keeps_stdout_to_one_line(self) -> None:
        _run(self.evidence, "run-issue-1-20261202-000001")
        target = os.path.join(self.tmp.name, "out", "runs.html")
        code, out, _ = _capture(main, ["--dir", self.evidence, "--html", "--out", target])
        self.assertEqual(code, 0)
        self.assertEqual(len(out.strip().splitlines()), 1)
        with open(target, encoding="utf-8") as fh:
            page = fh.read()
        self.assertIn("run-issue-1-20261202-000001", page)

    def test_zero_rows_is_a_usage_error(self) -> None:
        code, _, err = _capture(main, ["--dir", self.evidence, "--runs", "0"])
        self.assertEqual(code, 2)
        self.assertIn("--runs must be >= 1", err)


if __name__ == "__main__":
    unittest.main()
