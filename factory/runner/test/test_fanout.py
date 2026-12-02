"""Fan-out sweep tests (G3a / R-025) — fully offline: StubForge + StubAgent + SimGit.

Plan-06 G3a's offline list, verbatim in spirit:

1. a concurrency harness with stub agents (barriers, not sleeps): N=3 sweep
   produces N independent chains;
2. budget race — concurrent charges sum exactly;
3. push lock serialization — two runs, one push order (plus the named
   refusal when the lock cannot be taken);
4. parallel_safe enforcement — a write stage flagged parallel fails loud;
5. global ceiling stops the sweep mid-flight with ledger events.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest

from ..agent import StubAgent
from ..budget import Budget
from ..forge import Review, StubForge
from ..gitops import SimGit
from ..journal import JOURNAL_NAME, verify_chain
from ..ledger import HEAD_NAME, LEDGER_NAME, verify_ledger
from ..runner import (LABEL_DONE, LABEL_NEEDS_HELP, LABEL_READY, LABEL_WORKING,
                      Runner, RunnerConfig, main)
from ..teams import ParallelUnsafeError, require_parallel_safe

CONFORMING_BODY = (
    "## What/Why\nSomething useful.\n\n"
    "## Acceptance criteria\n- [ ] Criterion one\n- [ ] Criterion two\n\n"
    "## Must not break\n- Existing behavior\n"
)
SCOPED_BODY = CONFORMING_BODY + "\n## Allowed files\n- pulse/digest.py\n- tests/test_digest.py\n"


class BarrierAgent(StubAgent):
    """Concurrency harness agent: every wisdom stage syncs on a barrier.

    The plan's "barriers, not sleeps" — the runs genuinely overlap at the
    stage boundary, and the test never depends on timing.
    """

    def __init__(self, parties: int, scripts=None) -> None:
        super().__init__(scripts=scripts)
        self.barrier = threading.Barrier(parties)

    def wisdom(self, ticket_body, ticket_number, context=""):
        self.barrier.wait(timeout=30)
        return super().wisdom(ticket_body, ticket_number, context)


class FanoutHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.evidence = os.path.join(self.tmp.name, "runs")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_runner(self, forge, git=None, agent=None, checks=(True, "ok"),
                    **config_overrides):
        git = git or SimGit()
        agent = agent or StubAgent()
        cfg = RunnerConfig(owner="owner", evidence_dir=self.evidence,
                           **config_overrides)
        runner = Runner(cfg, forge, git, agent, evidence_dir=self.evidence)
        runner.config.check_runner = lambda: checks
        return runner, git, agent

    def seed(self, forge, numbers=(7, 8, 9)) -> None:
        for n in numbers:
            forge.seed_ticket(n, "owner", f"Ticket number {n}", SCOPED_BODY,
                              labels=[LABEL_READY])

    def clean_review_hook(self):
        """A StubForge that scripts a clean completed review per PR."""

        class Hook(StubForge):
            def create_pr(self, branch, title, body, head_sha):
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [
                    Review(sha=head_sha, status="completed", findings=[]),
                ])
                return pr
        return Hook()

    # -- readers used by the assertions ----------------------------------
    def run_dirs(self, prefix="run-issue-"):
        return sorted(d for d in os.listdir(self.evidence)
                      if d.startswith(prefix))

    def ledger_entries(self, run_dir: str) -> list[dict]:
        path = os.path.join(self.evidence, run_dir, LEDGER_NAME)
        with open(path, encoding="utf-8") as fh:
            return [json.loads(ln) for ln in fh if ln.strip()]

    def journal_events(self, run_dir: str) -> list[dict]:
        path = os.path.join(self.evidence, run_dir, JOURNAL_NAME)
        with open(path, encoding="utf-8") as fh:
            return [json.loads(ln) for ln in fh if ln.strip()]

    def sweep_summaries(self) -> list[dict]:
        return [json.load(open(os.path.join(self.evidence, f), encoding="utf-8"))
                for f in sorted(os.listdir(self.evidence))
                if f.startswith("sweep-") and f.endswith(".json")]


class IndependentChainsTests(FanoutHarness):
    """G3a: N=3 sweep, N=3 workers — three runs, three chains, no sharing."""

    def test_parallel_sweep_produces_independent_chains(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(forge, agent=BarrierAgent(3))
        result = runner.sweep_fanout(parallel=3)

        self.assertEqual(result["outcome"], "done", result["errors"])
        self.assertEqual(result["tickets"],
                         {"7": LABEL_DONE, "8": LABEL_DONE, "9": LABEL_DONE})
        self.assertEqual(len(forge.prs), 3)
        self.assertEqual(len(git.pushes), 3)

        # one run dir per ticket; each has its OWN journal and ledger
        dirs = self.run_dirs()
        self.assertEqual(len(dirs), 3)
        tickets_seen = set()
        for d in dirs:
            path = os.path.join(self.evidence, d)
            self.assertTrue(os.path.exists(os.path.join(path, JOURNAL_NAME)))
            self.assertTrue(os.path.exists(os.path.join(path, LEDGER_NAME)))
            self.assertTrue(os.path.exists(os.path.join(path, HEAD_NAME)))
            # chain verifies on its own — no shared head, no interleaving
            ok, problems, count = verify_ledger(
                os.path.join(path, LEDGER_NAME),
                os.path.join(path, HEAD_NAME))
            self.assertTrue(ok, problems)
            self.assertGreater(count, 1)
            events = self.journal_events(d)
            self.assertEqual(verify_chain(events), [])
            numbers = [e for e in self.ledger_entries(d)
                       if e["kind"] == "run"]
            self.assertEqual(len(numbers), 1)  # one chain per ticket, exactly
            tickets_seen.add(numbers[0]["payload"]["ticket"])
        self.assertEqual(tickets_seen, {7, 8, 9})

        # the sweep's own artifact
        summaries = self.sweep_summaries()
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["outcome"], "done")
        self.assertEqual(summaries[0]["parallel"], 3)
        self.assertEqual(sorted(summaries[0]["tickets"]), ["7", "8", "9"])

    def test_sweep_lock_blocks_concurrent_tick(self) -> None:
        """The sweep holds the runner lock for its duration — a tick that
        arrives mid-sweep reports 'locked' instead of double-claiming."""
        forge = self.clean_review_hook()
        self.seed(forge, numbers=(7,))
        runner, _, _ = self.make_runner(forge)
        token = runner._acquire_lock("external-run", 7)
        self.assertTrue(token)
        try:
            result = runner.sweep_fanout(parallel=2)
            self.assertEqual(result["outcome"], "locked")
            self.assertTrue(result["errors"])
        finally:
            runner._release_lock()

    def test_max_tickets_caps_the_sweep(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(forge)
        result = runner.sweep_fanout(parallel=3, max_tickets=2)
        self.assertEqual(result["outcome"], "done")
        self.assertEqual(sorted(result["tickets"]), ["7", "8"])
        self.assertEqual(len(forge.prs), 2)


class BudgetRaceTests(unittest.TestCase):
    """G3a: concurrent charges sum exactly — the meter is atomic."""

    def test_concurrent_charges_sum_exactly(self) -> None:
        budget = Budget(limit_tokens=None)
        errors: list[str] = []

        def worker() -> None:
            try:
                for _ in range(50):
                    budget.charge({"input_tokens": 2}, "stage")
            except Exception as exc:  # pragma: no cover - would be a bug
                errors.append(repr(exc))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertEqual(budget.spent, 800)
        self.assertEqual(len(budget.charges), 400)

    def test_concurrent_charge_with_ceiling_never_loses_a_charge(self) -> None:
        budget = Budget(limit_tokens=10_000)
        threads = [threading.Thread(
            target=lambda: [budget.charge({"input_tokens": 10}, "s")
                            for _ in range(100)]) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(budget.spent, 4_000)


class PushLockSerializationTests(FanoutHarness):
    """G3a: two runs never push simultaneously; a held lock is a named refusal."""

    def test_concurrent_pushes_never_overlap(self) -> None:
        class TrackingGit(SimGit):
            """Counts how many pushes are in flight at once. The 10 ms hold
            widens the window — instrumentation, not synchronisation: if the
            lock failed, overlaps would appear here."""

            def __init__(self) -> None:
                super().__init__()
                self.active = 0
                self.overlaps = 0
                self.completed: list[str] = []
                self._lock = threading.Lock()

            def push(self, branch: str) -> str:
                with self._lock:
                    self.active += 1
                    if self.active > 1:
                        self.overlaps += 1
                time.sleep(0.01)
                try:
                    return super().push(branch)
                finally:
                    with self._lock:
                        self.active -= 1
                        self.completed.append(branch)

        forge = self.clean_review_hook()
        self.seed(forge)
        git = TrackingGit()
        runner, _, _ = self.make_runner(forge, git=git)
        result = runner.sweep_fanout(parallel=3)

        self.assertEqual(result["outcome"], "done", result["errors"])
        self.assertEqual(git.overlaps, 0)
        self.assertEqual(len(git.completed), 3)
        # the lock file is gone once the sweep is over — no stale holder
        self.assertFalse(os.path.exists(os.path.join(self.evidence, "push.lock")))

    def test_held_lock_is_a_named_refusal_not_a_double_push(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge, numbers=(7,))
        runner, git, _ = self.make_runner(forge)
        runner.config.push_lock_timeout_sec = 0.05
        # an external holder (another process, in spirit) takes the lock
        token = runner.push_lock.acquire(run_id="external", timeout=0.1)
        self.assertIsNotNone(token)
        try:
            outcome = runner.tick()
            self.assertEqual(outcome, LABEL_NEEDS_HELP)
            self.assertEqual(len(forge.prs), 0)   # nothing was pushed
            self.assertEqual(git.pushes, [])
            entries = self.ledger_entries(self.run_dirs()[0])
            timeouts = [e for e in entries
                        if e["kind"] == "push" and e["outcome"] == "lock-timeout"]
            self.assertEqual(len(timeouts), 1)   # named in the ledger, loudly
            # the refusal is in the ticket comment, not just the log
            comments = "\n".join(forge.comments[7])
            self.assertIn("push lock", comments)
        finally:
            runner.push_lock.release(token)
        # after release the lock is free again — a fresh ticket's run pushes
        # for real (ticket 7's branch already exists in SimGit; re-ticking it
        # would trip the pre-existing branch-collision, not the lock)
        runner.config.push_lock_timeout_sec = 2.0
        forge.seed_ticket(9, "owner", "Ticket number 9", SCOPED_BODY,
                          labels=[LABEL_READY])
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertEqual(len(git.pushes), 1)
        self.assertEqual(len(forge.prs), 1)


class ParallelSafeEnforcementTests(unittest.TestCase):
    """G3a: parallelism is across tickets, never within a run's write path."""

    def test_read_only_stages_pass_the_check(self) -> None:
        role = require_parallel_safe("delivery", "wisdom")
        self.assertEqual(role.name, "architect")
        self.assertTrue(role.parallel_safe)

    def test_write_stages_fail_loud(self) -> None:
        for stage in ("implement", "fix_round"):
            with self.assertRaises(ParallelUnsafeError) as ctx:
                require_parallel_safe("delivery", stage)
            self.assertIn(stage, str(ctx.exception))

    def test_solo_team_has_nothing_parallel_inside_a_run(self) -> None:
        with self.assertRaises(ParallelUnsafeError):
            require_parallel_safe("solo", "wisdom")

    def test_unknown_stage_and_team_fail_loud(self) -> None:
        with self.assertRaises(ParallelUnsafeError):
            require_parallel_safe("delivery", "no-such-stage")
        with self.assertRaises(ValueError):
            require_parallel_safe("no-such-team", "wisdom")


class GlobalCeilingTests(FanoutHarness):
    """G3a: the sweep's global ceiling stops it mid-flight — with ledger events."""

    def test_ceiling_stops_every_run_at_the_build_checkpoint(self) -> None:
        class BarrierAgent(StubAgent):
            """Every run's wisdom stage syncs on a barrier BEFORE it returns.

            The barrier makes the interleaving deterministic: all three runs
            pass their wisdom checkpoints (nothing has charged yet), all
            three are released together, and each charge (250) already
            exceeds the 200 ceiling on its own — so every build checkpoint
            sees EXCEEDED, no matter the order the charges land in.
            """

            def __init__(self, parties: int, scripts=None) -> None:
                super().__init__(scripts=scripts)
                self.barrier = threading.Barrier(parties)

            def wisdom(self, ticket_body, ticket_number, context=""):
                self.barrier.wait(timeout=30)
                return super().wisdom(ticket_body, ticket_number, context)

        scripts = {n: {"usage": {"input_tokens": 250}} for n in (7, 8, 9)}
        forge = self.clean_review_hook()
        self.seed(forge)
        agent = BarrierAgent(3, scripts=scripts)
        runner, _, _ = self.make_runner(forge, agent=agent,
                                        sweep_budget_tokens=200)
        result = runner.sweep_fanout(parallel=3)

        # the ceiling (200) cannot cover even ONE wisdom charge (250): every
        # run stops at the build checkpoint, nothing is pushed, no PR exists
        self.assertEqual(result["tickets"],
                         {"7": LABEL_NEEDS_HELP, "8": LABEL_NEEDS_HELP,
                          "9": LABEL_NEEDS_HELP})
        self.assertEqual(len(forge.prs), 0)
        self.assertEqual(result["sweep_budget"]["spent_tokens"], 750)
        self.assertEqual(result["sweep_budget"]["status"], "exceeded")
        for d in self.run_dirs():
            entries = self.ledger_entries(d)
            stopped = [e for e in entries
                       if e["kind"] == "budget"
                       and e["outcome"] == "sweep-exceeded"]
            self.assertEqual(len(stopped), 1, d)
            # each run saw the ceiling spent by however many charges had
            # landed when ITS checkpoint ran — 250, 500, or 750, always over
            self.assertIn(stopped[0]["payload"]["spent_tokens"], (250, 500, 750))
            ok, problems, _ = verify_ledger(
                os.path.join(self.evidence, d, LEDGER_NAME),
                os.path.join(self.evidence, d, HEAD_NAME))
            self.assertTrue(ok, problems)
        summaries = self.sweep_summaries()
        self.assertEqual(summaries[0]["sweep_budget"]["spent_tokens"], 750)

    def test_ceiling_skips_later_tickets_without_claiming_them(self) -> None:
        """A ticket the ceiling stops BEFORE it starts stays READY — an
        unclaimed ticket is not a run that needs help.

        Serial (parallel=1) so the order is the submission order: ticket 7
        spends 200 (wisdom 100 + build 100) against a 150 ceiling — its own
        checkpoints never see the overage because no checkpoint follows the
        build charge — and ticket 8's turn comes to an already-EXCEEDED
        meter: skipped at the door, label untouched.
        """
        forge = self.clean_review_hook()
        self.seed(forge, numbers=(7, 8))
        scripts = {n: {"usage": {"input_tokens": 100}} for n in (7, 8)}
        runner, _, _ = self.make_runner(
            forge, agent=StubAgent(scripts=scripts), sweep_budget_tokens=150)
        result = runner.sweep_fanout(parallel=1)

        self.assertEqual(result["tickets"],
                         {"7": LABEL_DONE, "8": "skipped-sweep-budget"})
        self.assertEqual(len(forge.prs), 1)  # only ticket 7 was pushed
        t8 = forge.get_ticket(8)
        self.assertIn(LABEL_READY, t8.labels)
        self.assertNotIn(LABEL_WORKING, t8.labels)
        self.assertEqual(result["sweep_budget"]["spent_tokens"], 200)
        # ticket 8 never got a run dir — it was skipped before any claim
        dirs = self.run_dirs()
        self.assertEqual(len(dirs), 1)
        self.assertTrue(dirs[0].startswith("run-issue-7"))


class CliWiringTests(FanoutHarness):
    """The sweep subcommand dispatches on --parallel; the net stays intact."""

    def test_sweep_without_parallel_is_the_stuck_job_net(self) -> None:
        # no repo, no profile: the stuck-job path runs against the local stub
        rc = main(["sweep", "--evidence-dir", self.evidence])
        self.assertEqual(rc, 0)

    def test_manifest_command_renders_jobs(self) -> None:
        rc = main(["manifest", "--profile", "k8s", "--jobs", "2",
                   "--evidence-dir", self.evidence])
        self.assertEqual(rc, 0)

    def test_manifest_without_profile_fails_loud(self) -> None:
        rc = main(["manifest", "--evidence-dir", self.evidence])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()