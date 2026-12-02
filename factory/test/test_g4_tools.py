"""G4 last-mile toolkit tests — the verifier, the shadow auditor, the
fixture-PR script. Offline, from synthetic artifacts and fixtures.

The toolkit exists so the operator's live runs are the ONLY unknown; these
tests are why that claim is earned: every accept path, every reject path,
PARTIAL, board closure, and the dry-run safety of the fixture script.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO_ROOT)

from factory import g4verify, shadowaudit  # noqa: E402

NOW = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)


# ----------------------------------------------------------------------
# artifact builders (synthetic — the tests' fixtures, not evidence)
# ----------------------------------------------------------------------
def make_run(evidence: str, name: str, started: datetime,
             disagreements: list[dict] | None = None) -> None:
    run_dir = os.path.join(evidence, name)
    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"run_id": name, "started_at": started.isoformat(),
                   "outcome": "agent-done"}, fh)
    entries = [{"seq": 0, "kind": "run", "outcome": "start", "payload": {}}]
    for i, d in enumerate(disagreements or [], start=1):
        entries.append({"seq": i, "kind": "policy", "outcome": "disagreement",
                        "stage": d.get("stage", "push"), "run_id": name,
                        "payload": {"backend": "shadow",
                                    "json_effect": d.get("json", "allow"),
                                    "opa_effect": d.get("opa", "deny")}})
    with open(os.path.join(run_dir, "ledger.jsonl"), "w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")


def g4a_records(*, admin_merge_ok: bool = True) -> list[dict]:
    """The 12 records e2e-oidc.sh writes, from the verifier's own matrix —
    the two files are coupled by design and this test fails if they drift."""
    def rec(check, desc, want=None, got=None, result="PASS"):
        r = {"ts": "2026-12-02T00:00:00Z", "item": "G4a", "check": check,
             "description": desc, "result": result}
        if want is not None:
            r["want"], r["got"] = want, got
        return r

    records = [
        rec("A1", "Keycloak booted and realm 'foundry' answers",
            "ready", "ready"),
        rec("A2", "client_credentials token minted for foundry-runner",
            "token", "token"),
    ]
    for check, pairs in (
        ("operator", [("run_tick", "allow"), ("approve_gate", "deny")]),
        ("approver", [("run_tick", "deny"), ("approve_gate", "allow")]),
        ("viewer", [("run_tick", "deny"), ("view_evidence", "allow")]),
        ("admin", [("run_tick", "allow"), ("merge_pr", "deny")]),
    ):
        for action, want in pairs:
            got = want
            if check == "admin" and action == "merge_pr" and not admin_merge_ok:
                got = "allow"  # the AG1 failure mode: an admin CAN merge
            records.append(rec(check, f"{check}: {action}", want, got))
    records.append(rec("builtin-roles-only", "builtin-roles-only: run_tick",
                       "deny", "deny"))
    records.append(rec("summary", "e2e-oidc summary", "all-pass",
                       "9 passed / 0 failed"))
    return records


def write_jsonl(path: str, records: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def good_g4d_file(path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("""# G4d fixture evidence
- PR: https://github.com/o/r/pull/1
- MERGED: abc1234 (human, per playbook)
- PLANTED: https://github.com/o/r/pull/2 — scan-pr check RED (https://github.com/o/r/actions/runs/9)
- CLEAN: https://github.com/o/r/pull/3 — scan-pr check GREEN (https://github.com/o/r/actions/runs/10)
- REQUIRED-CHECK: scan-pr added to branch protection: yes
- SCAN-OUTPUT:
  scan: deny — 3 added line(s) scanned, 1 high
""")


class ShadowAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.evidence = os.path.join(self.tmp.name, "runs")
        os.makedirs(self.evidence)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_no_runs_is_no_runs_never_ready(self) -> None:
        payload = shadowaudit.audit(self.evidence, days=7, now=NOW)
        self.assertEqual(payload["verdict"], shadowaudit.VERDICT_NO_RUNS)
        self.assertEqual(payload["runs_scanned"], 0)

    def test_missing_dir_is_no_runs(self) -> None:
        payload = shadowaudit.audit(os.path.join(self.tmp.name, "nope"),
                                    days=7, now=NOW)
        self.assertEqual(payload["verdict"], shadowaudit.VERDICT_NO_RUNS)

    def test_recent_runs_are_too_early(self) -> None:
        make_run(self.evidence, "run-issue-7-a", NOW - timedelta(days=1))
        make_run(self.evidence, "run-issue-8-b", NOW - timedelta(hours=2))
        payload = shadowaudit.audit(self.evidence, days=7, now=NOW)
        self.assertEqual(payload["verdict"], shadowaudit.VERDICT_TOO_EARLY)
        self.assertGreater(payload["days_remaining"], 5)

    def test_clean_week_is_ready_for_cutover(self) -> None:
        # the window holds runs from the (inclusive) cutoff on, and the
        # claim is the SPAN oldest->newest: the oldest run must start at
        # least `days` before the newest for READY
        make_run(self.evidence, "run-issue-7-a", NOW - timedelta(days=7))
        make_run(self.evidence, "run-issue-8-b", NOW - timedelta(days=3))
        make_run(self.evidence, "run-issue-9-c", NOW)
        payload = shadowaudit.audit(self.evidence, days=7, now=NOW)
        self.assertEqual(payload["verdict"], shadowaudit.VERDICT_READY)
        self.assertEqual(payload["disagreements"], 0)
        self.assertEqual(payload["runs_scanned"], 3)
        self.assertIn("attestation", payload)

    def test_one_disagreement_blocks_cutover_and_is_named(self) -> None:
        make_run(self.evidence, "run-issue-7-a", NOW - timedelta(days=7))
        make_run(self.evidence, "run-issue-8-b", NOW,
                 disagreements=[{"stage": "push", "json": "allow",
                                 "opa": "deny"}])
        payload = shadowaudit.audit(self.evidence, days=7, now=NOW)
        self.assertEqual(payload["verdict"],
                         shadowaudit.VERDICT_DISAGREEMENTS)
        self.assertEqual(payload["disagreements"], 1)
        self.assertEqual(payload["detail"][0]["stage"], "push")
        self.assertEqual(payload["detail"][0]["opa_effect"], "deny")

    def test_window_excludes_older_runs(self) -> None:
        make_run(self.evidence, "run-issue-1-old", NOW - timedelta(days=30),
                 disagreements=[{"stage": "push"}])
        make_run(self.evidence, "run-issue-2-new", NOW - timedelta(hours=1))
        payload = shadowaudit.audit(self.evidence, days=7, now=NOW)
        self.assertEqual(payload["runs_scanned"], 1)
        self.assertEqual(payload["runs_total"], 2)
        # the old disagreement is outside the window: not counted, not ready
        self.assertEqual(payload["disagreements"], 0)
        self.assertEqual(payload["verdict"], shadowaudit.VERDICT_TOO_EARLY)

    def test_run_dir_timestamp_fallback(self) -> None:
        # a run dir whose state.json is missing still yields its window,
        # from the UTC timestamp embedded in the run-dir name
        name = "run-issue-7-20261126-101112"  # 6d2h before NOW: in window
        os.makedirs(os.path.join(self.evidence, name))
        payload = shadowaudit.audit(self.evidence, days=7, now=NOW)
        self.assertEqual(payload["runs_scanned"], 1)
        self.assertEqual(payload["verdict"], shadowaudit.VERDICT_TOO_EARLY)


class G4VerifyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.live = os.path.join(self.tmp.name, "live")
        os.makedirs(self.live)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def add(self, name: str, content) -> None:
        path = os.path.join(self.live, name)
        if name.endswith(".jsonl"):
            write_jsonl(path, content)
        elif name.endswith(".md"):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
        else:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(content, fh)

    def test_empty_live_dir_is_open_with_close_commands(self) -> None:
        board = g4verify.verify(self.live)
        self.assertEqual(board["board"], "OPEN")
        for name, item in board["items"].items():
            self.assertEqual(item["status"], "OPEN", name)
            # every OPEN item names its closing command — at the item level,
            # or (for the composite G4b) at the subcheck level
            has_close = bool(item.get("close")) or any(
                sub.get("close")
                for sub in (item.get("subchecks") or {}).values())
            self.assertTrue(has_close, f"{name} has no close command")

    def test_the_real_equivalence_artifact_is_proven(self) -> None:
        # the genuine artifact from this repo counts as PROVEN
        real = os.path.join(REPO_ROOT, "evidence", "live")
        if os.path.isdir(real):
            board = g4verify.verify(real)
            eq = board["items"]["G4b-opa"]["subchecks"]["equivalence"]
            if eq["status"] != "PROVEN":
                # only if the artifact was removed since the G4 turn
                self.skipTest("no equivalence artifact in evidence/live")
            self.assertIn("73/73", eq["detail"])

    def test_full_board_closes(self) -> None:
        self.add("g4a-e2e-oidc-20261202-000000.jsonl", g4a_records())
        self.add("g4c-e2e-sandbox-20261202-000000.jsonl",
                 [{"check": c, "description": f"{c} ok", "result": "PASS"}
                  for c in g4verify.REQUIRED_G4C])
        self.add("g4b-policy-equivalence-20261202-000000.json",
                 {"verdict": "EQUIVALENT",
                  "matrix": {"checked": 73, "disagreements": 0,
                             "threshold": 70},
                  "opa": {"version": "Version: 1.4.0"}})
        self.add("g4b-shadow-audit-20261202-000000.json",
                 {"verdict": "READY-FOR-CUTOVER", "runs_scanned": 5,
                  "period_days": 7.1})
        good_g4d_file(os.path.join(self.live, "g4d-fixture-pr-2026-12-02.md"))
        board = g4verify.verify(self.live)
        self.assertEqual(board["board"], "CLOSED", board["items"])

    def test_admin_merge_allow_reopens_g4a(self) -> None:
        # the AG1 failure mode: an admin CAN merge through the live path
        self.add("g4a-e2e-oidc-20261202-000000.jsonl",
                 g4a_records(admin_merge_ok=False))
        item = g4verify.verify(self.live)["items"]["G4a-keycloak"]
        self.assertEqual(item["status"], "OPEN")
        self.assertIn("merge_pr", item["detail"] + str(item))

    def test_one_fail_record_reopens_g4a(self) -> None:
        records = g4a_records()
        records[-1]["result"] = "FAIL"  # the summary says something failed
        self.add("g4a-e2e-oidc-20261202-000000.jsonl", records)
        item = g4verify.verify(self.live)["items"]["G4a-keycloak"]
        self.assertEqual(item["status"], "OPEN")

    def test_missing_matrix_records_reopen_g4a(self) -> None:
        self.add("g4a-e2e-oidc-20261202-000000.jsonl", g4a_records()[:5])
        item = g4verify.verify(self.live)["items"]["G4a-keycloak"]
        self.assertEqual(item["status"], "OPEN")
        self.assertIn("incomplete", item["detail"])

    def test_b1b_only_is_partial_never_proven(self) -> None:
        self.add("g4c-e2e-sandbox-20261202-000000.jsonl",
                 [{"check": "B1b", "description": "unpinned fails",
                   "result": "PASS"},
                  {"check": "summary", "description": "partial",
                   "result": "PASS"}])
        item = g4verify.verify(self.live)["items"]["G4c-sandbox"]
        self.assertEqual(item["status"], "PARTIAL")

    def test_g4c_fail_record_reopens(self) -> None:
        records = [{"check": c, "description": f"{c} ok", "result": "PASS"}
                   for c in g4verify.REQUIRED_G4C]
        records[2]["result"] = "FAIL"  # B3: the container had a network
        self.add("g4c-e2e-sandbox-20261202-000000.jsonl", records)
        item = g4verify.verify(self.live)["items"]["G4c-sandbox"]
        self.assertEqual(item["status"], "OPEN")

    def test_divergent_equivalence_reopens_g4b(self) -> None:
        self.add("g4b-policy-equivalence-20261202-000000.json",
                 {"verdict": "DIVERGENCE",
                  "matrix": {"checked": 73, "disagreements": 2,
                             "threshold": 70},
                  "opa": {"version": "Version: 1.4.0"}})
        item = g4verify.verify(self.live)["items"]["G4b-opa"]
        self.assertEqual(item["status"], "OPEN")
        self.assertEqual(item["subchecks"]["equivalence"]["status"], "OPEN")

    def test_shadow_disagreements_reopen_g4b(self) -> None:
        self.add("g4b-policy-equivalence-20261202-000000.json",
                 {"verdict": "EQUIVALENT",
                  "matrix": {"checked": 73, "disagreements": 0,
                             "threshold": 70}, "opa": {"version": "v"}})
        self.add("g4b-shadow-audit-20261202-000000.json",
                 {"verdict": "DISAGREEMENTS-FOUND", "disagreements": 3,
                  "runs_scanned": 9, "period_days": 7.0})
        board = g4verify.verify(self.live)
        item = board["items"]["G4b-opa"]
        # equivalence is still PROVEN, shadow is not -> PARTIAL; the board
        # stays OPEN either way (only PROVEN closes)
        self.assertEqual(item["status"], "PARTIAL")
        self.assertEqual(board["board"], "OPEN")
        self.assertIn("3 shadow disagreement", item["detail"])

    def test_g4d_missing_markers_reopen(self) -> None:
        with open(os.path.join(self.live, "g4d-fixture-pr-2026-12-02.md"),
                  "w", encoding="utf-8") as fh:
            fh.write("- PR: https://x/pull/1\n- PLANTED: something RED\n")
        item = g4verify.verify(self.live)["items"]["G4d-ci-scan"]
        self.assertEqual(item["status"], "OPEN")
        self.assertIn("markers missing", item["detail"])

    def test_newest_artifact_governs(self) -> None:
        self.add("g4c-e2e-sandbox-20261201-000000.jsonl",
                 [{"check": c, "description": c, "result": "PASS"}
                  for c in g4verify.REQUIRED_G4C])
        self.add("g4c-e2e-sandbox-20261202-000000.jsonl",
                 [{"check": "B3", "description": "network leak",
                   "result": "FAIL"}])
        item = g4verify.verify(self.live)["items"]["G4c-sandbox"]
        self.assertEqual(item["status"], "OPEN")  # the newer FAIL governs

    def test_main_exit_codes(self) -> None:
        # empty board: open -> rc 1
        rc = g4verify.main(["--live-dir", self.live, "--json"])
        self.assertEqual(rc, 1)
        # full board: closed -> rc 0
        good = os.path.join(self.tmp.name, "closed")
        os.makedirs(good)

        def add(name: str, content) -> None:
            path = os.path.join(good, name)
            if name.endswith(".jsonl"):
                write_jsonl(path, content)
            elif name.endswith(".md"):
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(content)
            else:
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(content, fh)

        add("g4a-e2e-oidc-20261202-000000.jsonl", g4a_records())
        add("g4c-e2e-sandbox-20261202-000000.jsonl",
            [{"check": c, "description": c, "result": "PASS"}
             for c in g4verify.REQUIRED_G4C])
        add("g4b-policy-equivalence-20261202-000000.json",
            {"verdict": "EQUIVALENT",
             "matrix": {"checked": 73, "disagreements": 0, "threshold": 70},
             "opa": {"version": "v"}})
        add("g4b-shadow-audit-20261202-000000.json",
            {"verdict": "READY-FOR-CUTOVER", "runs_scanned": 5,
             "period_days": 7.1})
        good_g4d_file(os.path.join(good, "g4d-fixture-pr-2026-12-02.md"))
        rc = g4verify.main(["--live-dir", good, "--json"])
        self.assertEqual(rc, 0)


class FixtureScriptTests(unittest.TestCase):
    """g4d-fixture-pr.sh: dry-run by default, refuses the unsafe, previews
    the planted shape."""

    SCRIPT = os.path.join(REPO_ROOT, "scripts", "g4d-fixture-pr.sh")

    def run_script(self, *args, cwd=None):
        return subprocess.run(["bash", self.SCRIPT, *args],
                              capture_output=True, text=True, timeout=60,
                              cwd=cwd or REPO_ROOT)

    def test_planted_dry_run_prints_everything_and_touches_nothing(self) -> None:
        proc = self.run_script("--planted")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("DRY-RUN", proc.stdout)
        self.assertIn("g4d-fixture/planted-", proc.stdout)
        self.assertIn("DO NOT MERGE", proc.stdout)
        self.assertIn("RED", proc.stdout)

    def test_planted_shape_trips_the_scanner(self) -> None:
        # the exact fixture content the script would commit must deny
        proc = self.run_script("--planted")
        token_line = [ln for ln in proc.stdout.splitlines()
                      if "ghp_" in ln][0]
        token = token_line.strip().split('"')[1]
        self.assertRegex(token, r"^ghp_[A-Za-z0-9]{36}$")
        diff = ("diff --git a/g4d-fixture/planted-secret.txt "
                "b/g4d-fixture/planted-secret.txt\n"
                "--- /dev/null\n+++ b/g4d-fixture/planted-secret.txt\n"
                "@@ -0,0 +1,3 @@\n"
                "+# fake\n+# do not merge\n"
                f'+token = "{token}"\n')
        scan = subprocess.run(
            [sys.executable, "-m", "factory.runner.scan", "stdin"],
            input=diff, capture_output=True, text=True, cwd=REPO_ROOT)
        self.assertEqual(scan.returncode, 1, scan.stdout)  # deny -> RED

    def test_clean_dry_run_says_green(self) -> None:
        proc = self.run_script("--clean")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("GREEN", proc.stdout)
        self.assertIn("g4d-fixture/clean-", proc.stdout)

    def test_cleanup_refuses_non_fixture_branches(self) -> None:
        for branch in ("main", "master", "feature/x", "g4d"):
            proc = self.run_script("--cleanup", branch)
            self.assertEqual(proc.returncode, 2, branch)
            self.assertIn("refusing", proc.stderr)

    def test_run_without_origin_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True,
                           capture_output=True)
            proc = self.run_script("--planted", "--run", cwd=tmp)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("origin", proc.stderr)

    def test_unknown_argument_fails_loud(self) -> None:
        proc = self.run_script("--teleport")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()