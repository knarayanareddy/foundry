"""Scan-gate tests (R-019, plan G1a) — the secrets firewall before the push.

Offline, stdlib only. Two layers: the pure scanner (patterns, entropy,
allowlist, masking) and the runner wiring (deny/warn/skip decisions, ledger
events, and the one forbidden outcome — a silent pass).
"""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from factory.runner.scan import (
    ScanError,
    ScanReport,
    added_lines,
    added_lines_with_file,
    main as scan_main,
    scan_diff,
    shannon_entropy,
    verdict,
)
from factory.runner.test.test_evidence_wiring import (
    LABEL_DONE,
    LABEL_NEEDS_HELP,
    SCOPED_BODY,
    WiringHarness,
)
from factory.runner.journal import read_journal
from factory.runner.ledger import LEDGER_NAME

CLEAN_DIFF = """\
diff --git a/pulse/digest.py b/pulse/digest.py
--- a/pulse/digest.py
+++ b/pulse/digest.py
@@ -10,6 +10,7 @@ def digest(store):
     rows = store.fetch()
+    rows = sorted(rows, key=lambda r: r.id)
     return rows
"""

SECRET_DIFF = """\
diff --git a/pulse/digest.py b/pulse/digest.py
@@ -10,6 +10,7 @@ def digest(store):
     rows = store.fetch()
+    token = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
     return rows
"""

MEDIUM_DIFF = """\
diff --git a/pulse/digest.py b/pulse/digest.py
@@ -10,6 +10,7 @@ def digest(store):
     rows = store.fetch()
+    blob = "xK9%mL2$vN8#pQ1&wZ4@rT7!jH5^cD3*fG6"
     return rows
"""


class ScannerUnitTests(unittest.TestCase):
    def test_every_known_pattern_class_is_caught(self) -> None:
        secrets = [
            ("github-token", "ghp_" + "a" * 36),
            ("github-pat-fine", "github_pat_" + "A" * 30),
            ("anthropic-key", "sk-ant-" + "b" * 30),
            ("aws-access-key", "AKIA" + "A" * 16),
            ("slack-token", "xoxb-" + "c" * 20),
            ("google-api-key", "AIza" + "d" * 33),
            ("pem-private-key", "-----BEGIN RSA PRIVATE KEY-----"),
            ("jwt", "eyJ" + "e" * 20 + "." + "y" * 20 + "." + "z" * 10),
            ("url-credentials", "https://user:hunter2@example.com/repo"),
        ]
        for rule, secret in secrets:
            with self.subTest(rule=rule):
                report = scan_diff(f"+ {secret}\n")
                self.assertEqual(len(report.high), 1, report.as_dict())
                self.assertEqual(report.high[0].rule, rule)

    def test_verdict_levels(self) -> None:
        self.assertEqual(verdict(scan_diff(CLEAN_DIFF))[0], "clean")
        self.assertEqual(verdict(scan_diff(SECRET_DIFF))[0], "deny")
        decision, obligations = verdict(scan_diff(MEDIUM_DIFF))
        self.assertEqual(decision, "warn")
        self.assertTrue(any("entropy" in o for o in obligations))

    def test_findings_never_contain_the_secret(self) -> None:
        report = scan_diff(SECRET_DIFF)
        raw = json.dumps([f.__dict__ for f in report.findings])
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", raw)
        self.assertIn("ghp", report.findings[0].masked)  # prefix + length only

    def test_entropy_filter_benign_shapes(self) -> None:
        # pure hex (a SHA), pure digits, and ordinary code stay clean
        for line in ("a3f5b7c9e1d3f5a7b9c1e3f5a7b9c1d3f5a7b9c1",
                     "12345678901234567890123456789012345678",
                     "    return sorted(rows, key=lambda r: r.id)"):
            with self.subTest(line=line[:20]):
                self.assertEqual(verdict(scan_diff(f"+ {line}\n"))[0], "clean")
        # a genuinely random-looking run is medium, never high
        self.assertEqual(verdict(scan_diff(MEDIUM_DIFF))[0], "warn")

    def test_added_lines_skips_removals_and_numbers_hunks(self) -> None:
        lines = added_lines(SECRET_DIFF)
        self.assertEqual([text for _, text in lines],
                         ['    token = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"'])
        # hunk header @@ -10,6 +10,7 @@ -> new side starts at 10; the context
        # line is 10, the added line is 11
        self.assertEqual(lines[0][0], 11)

    def test_allowlist_suppresses_but_reports(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        allow = os.path.join(tmp, "allow.json")
        with open(allow, "w", encoding="utf-8") as fh:
            json.dump({"entries": [{"pattern": "ghp_", "reason": "fixture"}]}, fh)
        report = scan_diff(SECRET_DIFF, allowlist_path=allow)
        self.assertEqual(report.high, [])            # suppressed from the verdict
        self.assertEqual(len(report.findings), 1)    # but still reported
        self.assertTrue(report.findings[0].allowlisted)
        self.assertEqual(report.findings[0].reason, "fixture")
        self.assertEqual(verdict(report)[0], "clean")

    def test_malformed_allowlist_fails_loud(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        bad = os.path.join(tmp, "allow.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with self.assertRaises(ScanError):
            scan_diff(CLEAN_DIFF, allowlist_path=bad)
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump({"entries": [{"pattern": "x"}]}, fh)  # no reason
        with self.assertRaises(ScanError):
            scan_diff(CLEAN_DIFF, allowlist_path=bad)
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump({"entries": [{"pattern": "[", "reason": "r"}]}, fh)
        with self.assertRaises(ScanError):
            scan_diff(CLEAN_DIFF, allowlist_path=bad)

    @property
    def shipped(self) -> str:
        return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..",
                                             "scan-allowlist.json"))

    def test_shipped_allowlist_is_valid_and_covers_fixtures(self) -> None:
        report = scan_diff(SECRET_DIFF, allowlist_path=self.shipped)
        # the shipped allowlist targets test-fixture tokens; ghp_abc... is not
        # one of them, so it must still deny (the allowlist is narrow by design)
        self.assertEqual(len(report.high), 1)

    def test_shipped_allowlist_never_waives_a_real_shaped_token(self) -> None:
        """The waiver names fakes; a real shape that merely starts like one denies.

        The shipped file once carried an unscoped `ghp_x` entry meant for the
        short literal `"ghp_x"` in the credential tests. A real 40-character
        token whose random suffix begins with x matched it and was silently
        waived — roughly one run in sixty, which is how the G4d fixture test
        (random fake token per run) failed intermittently in CI.
        """
        token = "ghp_x" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        for path in ("pulse/digest.py", "factory/runner/test/test_runner.py"):
            report = scan_diff(self._diff_for(path).replace(
                "ghp_abcdefghijklmnopqrstuvwxyz0123456789", token),
                allowlist_path=self.shipped)
            self.assertEqual(len(report.high), 1, path)
            self.assertEqual(verdict(report)[0], "deny", path)

    def test_shipped_allowlist_waives_the_fixtures_it_names(self) -> None:
        """Scope must not break the cases the entries exist for."""
        report = scan_diff(self._diff_for("factory/runner/test/test_runner.py"),
                           allowlist_path=self.shipped)
        self.assertEqual(report.high, [])   # the gate's own masking tests

    def test_every_shipped_entry_names_the_files_it_waives(self) -> None:
        with open(self.shipped, encoding="utf-8") as fh:
            entries = json.load(fh)["entries"]
        self.assertTrue(entries)
        for entry in entries:
            self.assertTrue(entry.get("paths"), f"unscoped waiver: {entry}")
            self.assertTrue(entry.get("reason"), entry)

    def test_findings_carry_the_file_they_came_from(self) -> None:
        """`line 42` with no path is unactionable in a multi-file diff."""
        lines = added_lines_with_file(SECRET_DIFF)
        self.assertEqual(lines[0][0], "pulse/digest.py")
        report = scan_diff(SECRET_DIFF)
        self.assertEqual(report.findings[0].path, "pulse/digest.py")
        buf = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(SECRET_DIFF)), redirect_stdout(buf):
            scan_main(["stdin"])
        self.assertIn("pulse/digest.py", buf.getvalue())

    @staticmethod
    def _diff_for(path: str) -> str:
        """SECRET_DIFF re-headed onto `path` (the fixture diff carries no +++)."""
        return SECRET_DIFF.replace("a/pulse/digest.py b/pulse/digest.py",
                                   f"a/{path} b/{path}")

    def _allowlist(self, entry: dict) -> str:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "allow.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"entries": [entry]}, fh)
        return path

    def test_path_scoped_entry_waives_only_inside_that_path(self) -> None:
        """A waiver names a fixture; it does not blind the pattern."""
        allow = self._allowlist({"pattern": "ghp_", "reason": "fixture",
                                 "paths": ["factory/runner/test/test_scan.py"]})
        inside = scan_diff(SECRET_DIFF, allowlist_path=allow)  # pulse/digest.py
        self.assertEqual(len(inside.high), 1, "an unrelated path must still deny")
        waived = scan_diff(self._diff_for("factory/runner/test/test_scan.py"),
                           allowlist_path=allow)
        self.assertEqual(waived.high, [])
        self.assertTrue(waived.findings[0].allowlisted)

    def test_scoped_entry_accepts_globs(self) -> None:
        allow = self._allowlist({"pattern": "ghp_", "reason": "fixture",
                                 "paths": ["factory/runner/test/*.py"]})
        globbed = self._diff_for("factory/runner/test/test_thing.py")
        self.assertEqual(scan_diff(globbed, allowlist_path=allow).high, [])

    def test_malformed_paths_fail_loud(self) -> None:
        for bad in ("factory/x.py", [""], [1]):
            allow = self._allowlist({"pattern": "ghp_", "reason": "r", "paths": bad})
            with self.assertRaises(ScanError):
                scan_diff(CLEAN_DIFF, allowlist_path=allow)

    def test_cli_exit_codes(self) -> None:
        with mock.patch("sys.stdin", io.StringIO(SECRET_DIFF)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = scan_main(["stdin"])
        self.assertEqual(code, 1)
        with mock.patch("sys.stdin", io.StringIO(CLEAN_DIFF)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = scan_main(["stdin", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["decision"], "clean")
        code = scan_main([])
        self.assertEqual(code, 2)

    def test_offline_dep_check_degrades_loudly(self) -> None:
        from factory.runner.scan import check_manifests
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old = os.getcwd()
        os.chdir(tmp)
        try:
            with open("requirements.txt", "w", encoding="utf-8") as fh:
                fh.write("requests==2.31.0\n")
            findings, degraded = check_manifests(transport=None,
                                                cache_path="no-such-cache.json")
            self.assertEqual(findings, [])
            self.assertIn("no network", degraded)  # named, never a silent pass
            # a stubbed transport IS used when provided
            seen = []
            def fake_transport(url):
                seen.append(url)
                return b'{"vulns": []}'
            findings, degraded = check_manifests(transport=fake_transport,
                                                cache_path="no-such-cache.json")
            self.assertTrue(seen)
        finally:
            os.chdir(old)


class ScanGateWiringTests(WiringHarness):
    """The gate inside a real tick: deny, warn, skip — all ledger-visible."""

    def _scan_entry(self, run_dir):
        entries = read_journal(os.path.join(run_dir, LEDGER_NAME), strict=False)
        return [e for e in entries if e.get("kind") == "gate"
                and e.get("stage") == "scan"]

    def test_planted_secret_denies_the_push(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, diff_provider=lambda base, br: SECRET_DIFF)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [], "a denied scan must never push")
        events = self._scan_entry(self.run_dir())
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["outcome"], "denied")
        payload = events[0].get("payload", {})
        self.assertEqual(payload.get("high"), 1)
        # masked evidence only: the raw ledger must not contain the secret
        raw = open(os.path.join(self.run_dir(), LEDGER_NAME),
                   encoding="utf-8").read()
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", raw)

    def test_clean_diff_pushes_and_records_clean(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, diff_provider=lambda base, br: CLEAN_DIFF)
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertEqual(len(git.pushes), 1)
        events = self._scan_entry(self.run_dir())
        self.assertEqual(events[0]["outcome"], "clean")

    def test_medium_entropy_rides_as_a_push_obligation(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, diff_provider=lambda base, br: MEDIUM_DIFF)
        self.assertEqual(runner.tick(), LABEL_DONE)
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        push = [e for e in entries if e.get("kind") == "push"]
        self.assertTrue(push)
        obligations = push[0].get("payload", {}).get("obligations", [])
        self.assertTrue(any("entropy" in o for o in obligations), push[0])

    def test_unavailable_diff_is_a_named_skip_not_a_silent_pass(self) -> None:
        # SimGit has no diff() and no provider: the scan cannot run, and the
        # run says so — ledger skip event + a mandatory human-review obligation.
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)  # skip does not block a demo
        events = self._scan_entry(self.run_dir())
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["outcome"], "skipped")
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        push = [e for e in entries if e.get("kind") == "push"]
        obligations = push[0].get("payload", {}).get("obligations", [])
        self.assertTrue(any("SKIPPED" in o for o in obligations), push[0])

    def test_malformed_allowlist_refuses_to_push_unscanned(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        bad = os.path.join(tmp, "allow.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, scan_allowlist=bad,
            diff_provider=lambda base, br: CLEAN_DIFF)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [])
        events = self._scan_entry(self.run_dir())
        self.assertEqual(events[0]["outcome"], "error")

    def test_default_allowlist_loads_in_the_wired_path(self) -> None:
        # the shipped factory/scan-allowlist.json must load in a real run
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(
            forge, diff_provider=lambda base, br: CLEAN_DIFF)
        self.assertEqual(runner.tick(), LABEL_DONE)


if __name__ == "__main__":
    unittest.main()
