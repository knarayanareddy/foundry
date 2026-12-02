"""First-party review tests — a review pass that cries wolf gets ignored.

The properties that matter: every rule fires on the thing it names and stays
quiet otherwise, the verdict follows the findings rather than the author's
wishes, silence is never an approval, the threshold can be tightened for CI
without changing what the report says, and the verdict can be put on the same
hash chain as the rest of the evidence.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from factory.review import (PROTECTED_PATHS, ReviewError, apply_threshold,
                            changed_files, diff_from_git, ledger_event, main,
                            record, render, review_diff)
from factory.runner.gates import GatePolicy
from factory.runner.ledger import HEAD_NAME, LEDGER_NAME, Ledger, read_head, verify_ledger


def _diff(path: str, *lines: str, op: str = "+") -> str:
    body = "".join(f"{op}{line}\n" for line in lines)
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n{body}")


def _multi(*diffs: str) -> str:
    return "".join(diffs)


def _rules(report) -> list[str]:
    return [f.rule for f in report.findings]


def _capture(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class RuleTests(unittest.TestCase):
    def test_a_clean_small_change_approves(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1") +
                             _diff("tests/test_digest.py", "assert True"))
        self.assertEqual(report.verdict, "approve")
        self.assertEqual(report.findings, [])

    def test_secret_shape_blocks(self) -> None:
        token = "ghp_" + "a" * 36
        report = review_diff(_diff("pulse/digest.py", f'token = "{token}"'))
        self.assertEqual(report.verdict, "changes-requested")
        self.assertIn("secret-shape", _rules(report))
        self.assertEqual(report.findings[0].severity, "High")

    def test_the_secret_is_never_echoed_in_full(self) -> None:
        token = "ghp_" + "b" * 36
        report = review_diff(_diff("pulse/digest.py", f'token = "{token}"'))
        blob = json.dumps(report.as_dict())
        self.assertNotIn(token, blob)
        self.assertIn("masked", blob)

    def test_protected_path_is_medium_and_blocks(self) -> None:
        report = review_diff(_diff(".github/workflows/ci.yml", "runs-on: ubuntu-latest"))
        self.assertIn("protected-path", _rules(report))
        finding = next(f for f in report.findings if f.rule == "protected-path")
        self.assertEqual((finding.severity, finding.disposition), ("Medium", "open"))

    def test_extra_protected_globs_are_honoured(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1"), protected=("pulse/*",))
        self.assertIn("protected-path", _rules(report))

    def test_source_without_a_test_change_blocks(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1"))
        finding = next(f for f in report.findings if f.rule == "no-test-change")
        self.assertEqual(finding.severity, "Medium")
        self.assertIn("pulse/digest.py", finding.detail)

    def test_a_test_change_alongside_source_is_enough(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1") +
                             _diff("tests/test_digest.py", "y = 2"))
        self.assertNotIn("no-test-change", _rules(report))

    def test_dependency_change_needs_a_human(self) -> None:
        for path in ("requirements.txt", "pyproject.toml", "package.json"):
            report = review_diff(_diff(path, "newdep==1.0"))
            self.assertIn("dependency-change", _rules(report), path)

    def test_debug_leftovers_are_flagged_not_blocked(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "    breakpoint()") +
                             _diff("tests/test_digest.py", "x = 1"))
        finding = next(f for f in report.findings if f.rule == "debug-leftover")
        self.assertEqual((finding.severity, finding.disposition), ("Low", "flag"))
        self.assertEqual(report.verdict, "flag-human")

    def test_print_is_not_a_debug_finding(self) -> None:
        """Half of this repository is CLIs; flagging `print` is noise, and noise
        is how a review report gets ignored."""
        report = review_diff(_diff("factory/thing.py", '    print("done")') +
                             _diff("tests/test_thing.py", "x = 1"))
        self.assertNotIn("debug-leftover", _rules(report))

    def test_todo_needs_a_ticket_reference(self) -> None:
        loose = review_diff(_diff("pulse/digest.py", "# TODO: fix this later") +
                            _diff("tests/test_digest.py", "x = 1"))
        self.assertIn("todo-without-ticket", _rules(loose))
        referenced = review_diff(_diff("pulse/digest.py", "# TODO(#42): fix this later") +
                                 _diff("tests/test_digest.py", "x = 1"))
        self.assertNotIn("todo-without-ticket", _rules(referenced))

    def test_rule_definitions_do_not_flag_themselves(self) -> None:
        """The pass's own regex table contains `breakpoint()` and `TODO`;
        a pattern is not a use of it."""
        report = review_diff(_diff("factory/review.py",
                                  '_DEBUG = re.compile(r"(breakpoint\\(\\)|TODO)")') +
                             _diff("tests/test_review.py", "x = 1"))
        self.assertNotIn("debug-leftover", _rules(report))
        self.assertNotIn("todo-without-ticket", _rules(report))

    def test_broad_except_is_flagged(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "    except Exception:") +
                             _diff("tests/test_digest.py", "x = 1"))
        self.assertIn("broad-except", _rules(report))

    def test_oversized_diff_names_its_size(self) -> None:
        report = review_diff(_diff("pulse/digest.py", *["x = 1"] * 900))
        finding = next(f for f in report.findings if f.rule == "oversized-diff")
        self.assertIn("900 added line(s)", finding.detail)

    def test_too_many_files(self) -> None:
        report = review_diff(_multi(*[_diff(f"pulse/m{i}.py", "x = 1") for i in range(45)]))
        self.assertIn("too-many-files", _rules(report))

    def test_binary_change_is_reported(self) -> None:
        diff = ("diff --git a/logo.png b/logo.png\n"
                "new file mode 100644\nBinary files /dev/null and b/logo.png differ\n")
        report = review_diff(diff)
        self.assertIn("binary-file", _rules(report))

    def test_entropy_noise_is_summarised_not_enumerated(self) -> None:
        import string
        rng = __import__("random").Random(7)
        alphabet = string.ascii_letters + string.digits
        lines = [f"value_{i} = '{''.join(rng.choice(alphabet) for _ in range(48))}'"
                 for i in range(12)]
        report = review_diff(_diff("pulse/digest.py", *lines) +
                             _diff("tests/test_digest.py", "x = 1"))
        entropy = [f for f in report.findings if f.rule == "high-entropy"]
        self.assertLessEqual(len(entropy), 4)      # 3 listed + 1 summary
        self.assertTrue(any("more high-entropy" in f.title for f in entropy))


class VerdictTests(unittest.TestCase):
    """Silence is not approval, and a verdict follows the findings."""

    def test_empty_diff_is_nothing_to_review_not_approve(self) -> None:
        report = review_diff("")
        self.assertEqual(report.verdict, "nothing-to-review")
        self.assertEqual(report.findings, [])
        self.assertIn("not an approval", report.notes[0])

    def test_deleted_only_diff_is_nothing_to_review(self) -> None:
        diff = ("diff --git a/pulse/old.py b/pulse/old.py\n"
                "--- a/pulse/old.py\n+++ /dev/null\n@@ -1,1 +0,0 @@\n-x = 1\n")
        self.assertEqual(review_diff(diff).verdict, "nothing-to-review")

    def test_flagged_only_change_asks_a_human(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "    breakpoint()") +
                             _diff("tests/test_digest.py", "x = 1"))
        self.assertEqual(report.verdict, "flag-human")
        self.assertEqual(report.blocking, [])
        self.assertTrue(report.flagged)

    def test_policy_decides_what_blocks(self) -> None:
        strict = GatePolicy(fix_severities=frozenset({"High", "Medium", "Low"}))
        report = review_diff(_diff("pulse/digest.py", "    breakpoint()") +
                             _diff("tests/test_digest.py", "x = 1"), policy=strict)
        self.assertEqual(report.verdict, "changes-requested")
        self.assertTrue(report.blocking)

    def test_a_lax_policy_flags_instead_of_blocking(self) -> None:
        lax = GatePolicy(fix_severities=frozenset())
        report = review_diff(_diff("pulse/digest.py", "    breakpoint()") +
                             _diff("tests/test_digest.py", "y = 2"), policy=lax)
        self.assertEqual(report.verdict, "flag-human")
        self.assertEqual(report.blocking, [])

    def test_threshold_high_only_blocks_secrets(self) -> None:
        big = review_diff(_diff("pulse/digest.py", *["x = 1"] * 900))
        self.assertEqual(big.verdict, "changes-requested")
        relaxed = apply_threshold(big, "high")
        self.assertEqual(relaxed.verdict, "flag-human")
        secret = review_diff(_diff("pulse/digest.py", f'token = "{"ghp_" + "c" * 36}"'))
        self.assertEqual(apply_threshold(secret, "high").verdict, "changes-requested")

    def test_threshold_none_never_blocks_but_never_hides(self) -> None:
        secret = review_diff(_diff("pulse/digest.py", f'token = "{"ghp_" + "d" * 36}"'))
        report = apply_threshold(secret, "none")
        self.assertEqual(report.blocking, [])
        self.assertEqual(len(report.findings), len(secret.findings))


class DiffParsingTests(unittest.TestCase):
    def test_changed_files_are_parsed_from_headers(self) -> None:
        self.assertEqual(changed_files(_diff("pulse/a.py", "x = 1")), ["pulse/a.py"])
        multi = _diff("pulse/a.py", "x = 1") + _diff("docs/b.md", "y")
        self.assertEqual(changed_files(multi), ["docs/b.md", "pulse/a.py"])

    def test_a_deleted_file_is_still_a_change(self) -> None:
        # deleting a file is a change a reviewer must see, even though it adds
        # no lines — the "nothing to review" verdict comes from the added lines,
        # not from pretending the deletion did not happen
        diff = ("diff --git a/pulse/gone.py b/pulse/gone.py\n--- a/pulse/gone.py\n"
                "+++ /dev/null\n@@ -1 +0,0 @@\n-x = 1\n")
        self.assertEqual(changed_files(diff), ["pulse/gone.py"])


class RenderTests(unittest.TestCase):
    def test_report_leads_with_the_verdict_and_lists_blockers(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1"))
        text = render(report)
        self.assertTrue(text.startswith("review: changes-requested"))
        self.assertIn("blocking (must be fixed or disputed before merge)", text)

    def test_clean_report_says_what_it_does_not_claim(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1") +
                             _diff("tests/test_digest.py", "y = 2"))
        text = render(report)
        self.assertIn("no findings", text)
        self.assertIn("narrow claim", text)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _write(self, text: str) -> str:
        path = os.path.join(self.tmp, "change.diff")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_blocking_findings_exit_one(self) -> None:
        path = self._write(_diff("pulse/digest.py", "x = 1"))
        code, out, _ = _capture(["--diff", path])
        self.assertEqual(code, 1)
        self.assertIn("changes-requested", out)

    def test_clean_diff_exits_zero(self) -> None:
        path = self._write(_diff("pulse/digest.py", "x = 1") +
                           _diff("tests/test_digest.py", "y = 2"))
        code, out, _ = _capture(["--diff", path])
        self.assertEqual(code, 0)
        self.assertIn("approve", out)

    def test_fail_on_high_turns_size_into_a_flag(self) -> None:
        path = self._write(_diff("pulse/digest.py", *["x = 1"] * 900))
        self.assertEqual(_capture(["--diff", path])[0], 1)
        code, out, _ = _capture(["--diff", path, "--fail-on", "high"])
        self.assertEqual(code, 0)
        self.assertIn("fail-on: high", out)

    def test_json_is_deterministic_and_sorted(self) -> None:
        path = self._write(_diff("pulse/digest.py", "x = 1") +
                           _diff("requirements.txt", "x==1"))
        first = _capture(["--diff", path, "--json"])
        second = _capture(["--diff", path, "--json"])
        self.assertEqual(first, second)
        payload = json.loads(first[1])
        self.assertEqual(sorted(payload), ["added_lines", "blocking", "changed_files",
                                           "findings", "flagged", "notes", "scanned_secrets",
                                           "verdict"])

    def test_missing_diff_file_is_a_usage_error(self) -> None:
        code, _, err = _capture(["--diff", os.path.join(self.tmp, "nope.diff")])
        self.assertEqual(code, 2)
        self.assertIn("cannot read diff", err)

    def test_bad_base_ref_is_a_usage_error(self) -> None:
        code, _, err = _capture(["--base", "no-such-ref-anywhere"])
        self.assertEqual(code, 2)
        self.assertIn("git diff", err)

    def test_record_writes_evidence(self) -> None:
        path = self._write(_diff("pulse/digest.py", "x = 1"))
        target = os.path.join(self.tmp, "evidence", "review.json")
        code, _, _ = _capture(["--diff", path, "--record", target])
        self.assertEqual(code, 1)
        with open(target, encoding="utf-8") as fh:
            payload = json.load(fh)
        self.assertEqual(payload["verdict"], "changes-requested")
        self.assertEqual(payload["source"], path)


class GitTests(unittest.TestCase):
    """`--base` must see the working tree, or nobody runs it before committing."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "review@example.invalid")
        self._git("config", "user.name", "review test")
        self._write("pulse/digest.py", "x = 1\n")
        self._git("add", "-A")
        self._git("commit", "-qm", "base")

    def _git(self, *args: str) -> str:
        out = subprocess.run(["git", *args], cwd=self.tmp, check=True,
                             capture_output=True, text=True)
        return out.stdout

    def _write(self, name: str, text: str) -> None:
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_uncommitted_change_is_reviewed_without_a_base(self) -> None:
        self._write("pulse/digest.py", "x = 2\n")
        diff = diff_from_git(None, cwd=self.tmp)
        self.assertIn("+x = 2", diff)
        self.assertIn("no-test-change", _rules(review_diff(diff)))

    def test_base_reviews_the_branch_plus_the_working_tree(self) -> None:
        self._git("checkout", "-q", "-b", "work")
        self._write("pulse/added.py", "y = 1\n")
        self._git("add", "-A")
        self._git("commit", "-qm", "committed")
        self._write("pulse/digest.py", "x = 3\n")      # still uncommitted
        diff = diff_from_git("main", cwd=self.tmp)
        self.assertIn("+y = 1", diff)
        self.assertIn("+x = 3", diff)


class LedgerTests(unittest.TestCase):
    """A review that lives only on stdout is not evidence."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.run_dir = os.path.join(self.tmp, "run-1")
        os.makedirs(self.run_dir)
        Ledger(self.run_dir, "run-1").append("run", stage="claim", outcome="allow")

    def test_verdict_lands_on_the_hash_chain(self) -> None:
        report = review_diff(_diff("pulse/digest.py", "x = 1"))
        event = ledger_event(self.run_dir, report)
        self.assertEqual(event["kind"], "review")
        self.assertEqual(event["outcome"], "changes-requested")
        self.assertEqual(event["payload"]["blocking"], ["no-test-change"])
        path = os.path.join(self.run_dir, LEDGER_NAME)
        ok, problems, entries = verify_ledger(path, os.path.join(self.run_dir, HEAD_NAME))
        self.assertTrue(ok, problems)
        self.assertEqual(entries, 2)
        self.assertEqual(read_head(path)["count"], 2)

    def test_missing_run_directory_is_a_usage_error(self) -> None:
        path = os.path.join(self.tmp, "change.diff")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_diff("pulse/digest.py", "x = 1"))
        code, _, err = _capture(["--diff", path, "--ledger", os.path.join(self.tmp, "nope")])
        self.assertEqual(code, 2)
        self.assertIn("no such run directory", err)


class SelfReviewTests(unittest.TestCase):
    """The pass reviews its own diff without embarrassment."""

    def test_this_module_is_reviewable_by_its_own_rules(self) -> None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "review.py")
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        diff = _diff("factory/review.py", *lines) + _diff("tests/test_review.py", "x = 1")
        report = review_diff(diff)
        blocking = [f.rule for f in report.findings if f.disposition == "open"]
        self.assertNotIn("debug-leftover", blocking)
        self.assertNotIn("secret-shape", [f.rule for f in report.findings])


if __name__ == "__main__":
    unittest.main()
