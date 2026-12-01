"""Sealed-envelope acceptance tests (factory-research R2) — anti-gaming for the
gates themselves.

Sealed checks are the owner's private acceptance commands (`evidence/sealed/
ticket-<N>.txt`, one shell command per line): never prompted, never logged
(contents OR output — only pass/fail + line number), enforced by the runner at
GATE 3 and re-enforced after every fix round. These tests pin the sealing
property: enforcement works, and the salt never leaks into logs or comments.

Source: factory-research/04-roadmap.md R2 (dark-factory "sealed-envelope"
pattern); the AgentDojo lesson that gates an agent can see are gates an agent
can game.
"""
import os
import tempfile
import unittest

from factory.runner.agent import StubAgent
from factory.runner.forge import Finding, Review, StubForge
from factory.runner.gates import GatePolicy
from factory.runner.gitops import SimGit
from factory.runner.runner import (
    LABEL_DONE,
    LABEL_NEEDS_HELP,
    LABEL_READY,
    Runner,
    RunnerConfig,
)

CONFORMING_BODY = (
    "## What/Why\nSomething useful.\n\n"
    "## Acceptance criteria\n- [ ] Criterion one\n\n"
    "## Must not break\n- Existing behavior\n"
)
SCOPED_BODY = CONFORMING_BODY + (
    "\n## Allowed files\n- pulse/digest.py\n- tests/test_digest.py\n"
)

SALT = "SEAL_SALT_9f3a"  # a marker that must NEVER appear in logs or comments


class CleanReviewForge(StubForge):
    """StubForge scripting one clean completed review per PR."""

    def __init__(self) -> None:
        super().__init__()
        self.rekey_reviews = True  # fix rounds advance the head; model fresh reviews

    def create_pr(self, branch, title, body, head_sha):
        pr = super().create_pr(branch, title, body, head_sha)
        self.script_reviews(branch, [
            Review(sha=head_sha, status="completed", findings=[]),
        ])
        return pr


class SealedEnvelopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.evidence = os.path.join(self.tmp.name, "runs")
        self.sealed = os.path.join(self.tmp.name, "sealed")
        os.makedirs(self.sealed, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_runner(self, forge) -> Runner:
        cfg = RunnerConfig(owner="owner", evidence_dir=self.evidence,
                           sealed_dir=self.sealed)
        runner = Runner(cfg, forge, SimGit(), StubAgent(),
                        policy=GatePolicy(max_fix_rounds=2),
                        evidence_dir=self.evidence)
        runner.config.check_runner = lambda: (True, "ok")
        return runner

    def seed(self, forge, number=7, body=SCOPED_BODY):
        forge.seed_ticket(number, "owner", "Digest: sealed acceptance", body,
                          labels=[LABEL_READY])

    def write_sealed(self, number, lines) -> None:
        with open(os.path.join(self.sealed, f"ticket-{number}.txt"), "w",
                  encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    def run_log_text(self) -> str:
        dirs = [d for d in os.listdir(self.evidence) if d.startswith("run-issue-")]
        self.assertTrue(dirs, "no run directory was produced")
        with open(os.path.join(self.evidence, dirs[0], "run-log.md"),
                  encoding="utf-8") as fh:
            return fh.read()

    def all_comments(self, forge) -> str:
        return "\n".join(c for cs in forge.comments.values() for c in cs)

    # -- enforcement ------------------------------------------------------
    def test_passing_sealed_checks_complete_the_run(self) -> None:
        forge = CleanReviewForge()
        self.seed(forge)
        self.write_sealed(7, [f'test "{SALT}" = "{SALT}"', "true"])
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertIn("2/2 sealed acceptance checks passed", self.run_log_text())
        self.assertTrue(forge.prs)
        self.assertEqual(forge.merge_attempts, 0)

    def test_failing_sealed_check_blocks_push_and_escalates(self) -> None:
        forge = CleanReviewForge()
        self.seed(forge)
        self.write_sealed(7, ["true", "false"])
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(forge.prs, {}, "a failed sealed check must block the PR")
        self.assertEqual(forge.merge_attempts, 0)
        self.assertIn("sealed acceptance check 2/2 failed",
                      self.all_comments(forge))
        self.assertIn("nothing was pushed", self.all_comments(forge))
        self.assertIn("FAILED at check 2/2", self.run_log_text())

    def test_no_sealed_file_proceeds_normally(self) -> None:
        forge = CleanReviewForge()
        self.seed(forge)  # no sealed file written
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertIn("no sealed acceptance checks", self.run_log_text())

    def test_comments_and_blank_lines_are_not_checks(self) -> None:
        forge = CleanReviewForge()
        self.seed(forge)
        self.write_sealed(7, ["# owner note, not a check", "", "true"])
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertIn("1/1 sealed acceptance checks passed", self.run_log_text())

    def test_sealed_checks_rerun_after_each_fix_round(self) -> None:
        class FindingForge(CleanReviewForge):
            def create_pr(self, branch, title, body, head_sha):
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [
                    Review(sha=head_sha, status="completed", findings=[
                        Finding(id=1, severity="Medium", ftype="Bug",
                                title="off-by-one", body="repro: n+1"),
                    ]),
                    Review(sha=head_sha, status="completed", findings=[]),
                ])
                return pr

        forge = FindingForge()
        self.seed(forge)
        self.write_sealed(7, ["true"])
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)
        # once at build GATE 3, once after the fix round's checks
        self.assertEqual(self.run_log_text().count("sealed acceptance checks passed"), 2)

    def test_failing_sealed_check_after_fix_round_blocks_the_push(self) -> None:
        class FindingForge(CleanReviewForge):
            def create_pr(self, branch, title, body, head_sha):
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [
                    Review(sha=head_sha, status="completed", findings=[
                        Finding(id=1, severity="Medium", ftype="Bug",
                                title="off-by-one", body="repro: n+1"),
                    ]),
                    Review(sha=head_sha, status="completed", findings=[]),
                ])
                return pr

        forge = FindingForge()
        self.seed(forge)
        # A check that passes once and fails the second time: the build round
        # removes the marker, so the post-fix-round re-run must fail and block.
        marker = os.path.join(self.tmp.name, "pre-fix")
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write("1")
        self.write_sealed(7, ["true", f"test -f {marker} && rm -f {marker}"])
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertIn("fix round", self.all_comments(forge))
        self.assertIn("sealed acceptance check", self.all_comments(forge))

    # -- sealing (the envelope itself) ------------------------------------
    def test_sealed_contents_and_output_never_leak(self) -> None:
        forge = CleanReviewForge()
        self.seed(forge)
        self.write_sealed(7, [f'echo "{SALT}"; true'])  # output must not leak
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertNotIn(SALT, self.run_log_text())
        self.assertNotIn(SALT, self.all_comments(forge))

    def test_failing_check_does_not_leak_contents_either(self) -> None:
        forge = CleanReviewForge()
        self.seed(forge)
        self.write_sealed(7, [f"exit 0", f'echo "{SALT}"; exit 1'])
        runner = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertNotIn(SALT, self.run_log_text())
        self.assertNotIn(SALT, self.all_comments(forge))
        self.assertIn("FAILED at check 2/2", self.run_log_text())


if __name__ == "__main__":
    unittest.main()
