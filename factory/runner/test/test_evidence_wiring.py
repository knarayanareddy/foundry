"""Platform-transform wiring tests — journal, ledger, and budget in the runner.

Offline: StubForge + SimGit + StubAgent (the standard harness). These pin the
integration contract from `docs/factory/platform-transform.md`:

- every run leaves a verifiable journal (G1) and a verified ledger (G10);
- the finishing ticket comment anchors the ledger head hash;
- the budget gate (G3/R-014) stops a run BEFORE charging the next agent stage;
- budget state lands in `state.json`; decisions land in the ledger;
- defaults stay backward compatible: unlimited budget, no behavior change.
"""
import json
import os
import tempfile
import unittest

from factory.runner.agent import AgentResult, StubAgent
from factory.runner.budget import SIM_BUDGET_TOKENS
from factory.runner.forge import StubForge
from factory.runner.gitops import SimGit
from factory.runner.journal import read_journal, verify_chain
from factory.runner.ledger import LEDGER_NAME, verify_ledger
from factory.runner.runner import (
    LABEL_DONE,
    LABEL_NEEDS_HELP,
    LABEL_READY,
    Runner,
    RunnerConfig,
)

SCOPED_BODY = (
    "## What/Why\nSomething useful.\n\n"
    "## Acceptance criteria\n- [ ] Criterion one\n\n"
    "## Must not break\n- Existing behavior\n"
    "\n## Allowed files\n- pulse/digest.py\n- tests/test_digest.py\n"
)


class WiringHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.evidence = os.path.join(self.tmp.name, "runs")

    def make_runner(self, forge, git=None, agent=None, checks=(True, "ok"),
                    index_store=None, memory_log=None, **cfg_kwargs):
        git = git or SimGit()
        agent = agent or StubAgent()
        cfg = RunnerConfig(owner="owner", evidence_dir=self.evidence, **cfg_kwargs)
        runner = Runner(cfg, forge, git, agent, evidence_dir=self.evidence,
                        index_store=index_store, memory_log=memory_log)
        runner.config.check_runner = lambda: checks
        return runner, git, agent

    def seed(self, forge, number=7, body=SCOPED_BODY):
        return forge.seed_ticket(number, "owner", "Digest: blockers-first ordering",
                                 body, labels=[LABEL_READY])

    def run_dir(self, prefix="run-issue-7"):
        dirs = [d for d in os.listdir(self.evidence) if d.startswith(prefix)]
        self.assertEqual(len(dirs), 1, dirs)
        return os.path.join(self.evidence, dirs[0])

    def clean_review_hook(self):
        class Hook(StubForge):
            def create_pr(self, branch, title, body, head_sha):
                from factory.runner.forge import Review
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [Review(sha=head_sha,
                                                    status="completed", findings=[])])
                return pr
        return Hook()


class JournalLedgerWiringTests(WiringHarness):
    def test_happy_run_leaves_verifiable_journal_and_ledger(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)

        run_dir = self.run_dir()
        journal_path = os.path.join(run_dir, "journal.jsonl")
        ledger_path = os.path.join(run_dir, LEDGER_NAME)
        self.assertTrue(os.path.exists(journal_path))
        self.assertTrue(os.path.exists(ledger_path))

        # G1: the journal is a complete, intact chain
        events = read_journal(journal_path, strict=True)
        self.assertEqual(verify_chain(events), [])
        self.assertGreater(len(events), 5)
        kinds = {e["kind"] for e in events}
        self.assertIn("log", kinds)
        self.assertIn("state", kinds)

        # G10: the ledger verifies, and its head file matches
        ok, problems, count = verify_ledger(ledger_path)
        self.assertTrue(ok, problems)
        self.assertGreater(count, 0)

    def test_ledger_records_the_decision_trail_of_a_happy_run(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(forge)
        runner.tick()
        ledger_path = os.path.join(self.run_dir(), LEDGER_NAME)
        entries = read_journal(ledger_path, strict=False)
        trail = [(e["kind"], e.get("stage"), e.get("outcome")) for e in entries]
        self.assertIn(("run", "start", None), trail)
        self.assertIn(("admission", None, "allowed"), trail)
        self.assertIn(("push", "push", "pushed"), trail)
        self.assertIn(("pr", None, "opened"), trail)
        self.assertIn(("gate", "review", "pass"), trail)
        self.assertIn(("finish", None, LABEL_DONE), trail)

    def test_finish_comment_anchors_the_ledger_head(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(forge)
        runner.tick()
        finish_comments = [c for c in forge.comments[7] if "run finished" in c]
        self.assertEqual(len(finish_comments), 1)
        comment = finish_comments[0]
        self.assertIn("Ledger head:", comment)
        # the anchored hash is the real head of the real ledger
        ledger_path = os.path.join(self.run_dir(), LEDGER_NAME)
        head_file = os.path.join(os.path.dirname(ledger_path), "ledger.head")
        with open(head_file, encoding="utf-8") as fh:
            head = json.load(fh)
        self.assertIn(head["head"], comment)
        self.assertIn(LEDGER_NAME, comment)  # the verify command is in the comment

    def test_scope_violation_is_a_ledger_decision(self) -> None:
        class DiffAwareGit(SimGit):
            touched: tuple[str, ...] = ()

            def create_branch(self, name, from_ref):
                super().create_branch(name, from_ref)
                self.touch(name, list(self.touched))

        git = type("G", (DiffAwareGit,),
                   {"touched": ("factory/runner/runner.py",)})()
        forge = StubForge()
        self.seed(forge)
        runner, _, _ = self.make_runner(forge, git=git)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        gates = [e for e in entries if e["kind"] == "gate"
                 and e.get("stage") == "scope" and e.get("outcome") == "violation"]
        self.assertEqual(len(gates), 1)
        self.assertIn("factory/runner/runner.py", gates[0]["payload"]["outside"])

    def test_refused_admission_is_a_ledger_decision(self) -> None:
        forge = StubForge()
        forge.seed_ticket(8, "owner", "Vague ticket", "## What/Why\nDo stuff.\n",
                          labels=[LABEL_READY])
        runner, _, _ = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        run_dir = self.run_dir(prefix="run-issue-8")
        entries = read_journal(os.path.join(run_dir, LEDGER_NAME), strict=False)
        refusals = [e for e in entries if e["kind"] == "admission"
                    and e.get("outcome") == "refused"]
        self.assertEqual(len(refusals), 1)


class BudgetWiringTests(WiringHarness):
    def _usage(self, tin, tout):
        return {"model": "simulated", "input_tokens": tin, "output_tokens": tout,
                "duration_sec": 1.0, "cost_usd": 0.01}

    def test_unlimited_by_default_and_state_records_the_meter(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        agent = StubAgent(scripts={7: {"open_questions": [],
                                       "usage": self._usage(1200, 340)}})
        runner, _, _ = self.make_runner(forge, agent=agent)
        self.assertEqual(runner.tick(), LABEL_DONE)
        run_dir = self.run_dir()
        with open(os.path.join(run_dir, "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        budget = state["budget"]
        self.assertIsNone(budget["limit_tokens"])  # unlimited default
        self.assertGreaterEqual(budget["spent_tokens"], 1540)  # wisdom + build charged
        self.assertEqual([c["stage"] for c in budget["charges"]],
                         ["wisdom", "build"])

    def test_exceeded_budget_stops_before_the_next_agent_stage(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        agent = StubAgent(scripts={7: {"open_questions": [],
                                       "usage": self._usage(400, 300)}})  # 700 tokens
        runner, git, agent = self.make_runner(forge, agent=agent, token_budget=500)
        outcome = runner.tick()
        self.assertEqual(outcome, LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [])           # nothing pushed
        self.assertFalse(forge.prs)                # no PR
        self.assertEqual(agent.calls, [("wisdom", 7)])  # implement never charged
        run_dir = self.run_dir()
        with open(os.path.join(run_dir, "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertEqual(state["budget"]["status"], "exceeded")
        entries = read_journal(os.path.join(run_dir, LEDGER_NAME), strict=False)
        exceeded = [e for e in entries if e["kind"] == "budget"
                    and e.get("outcome") == "exceeded"]
        self.assertEqual(len(exceeded), 1)
        self.assertEqual(exceeded[0]["stage"], "build")
        # the ticket comment says why
        self.assertTrue(any("budget exhausted" in c for c in forge.comments[7]))

    def test_warn_budget_logs_and_continues(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        agent = StubAgent(scripts={7: {"open_questions": [],
                                       "usage": self._usage(500, 350)}})  # 850 of 1000
        runner, git, _ = self.make_runner(forge, agent=agent, token_budget=1000)
        self.assertEqual(runner.tick(), LABEL_DONE)  # warn does not stop the run
        self.assertEqual(len(git.pushes), 1)
        run_dir = self.run_dir()
        with open(os.path.join(run_dir, "run-log.md"), encoding="utf-8") as fh:
            log_text = fh.read()
        self.assertIn("budget", log_text)
        self.assertIn("warn", log_text)

    def test_rates_turn_reported_tokens_into_a_priced_charge(self) -> None:
        """The agent reports tokens, not money — the run still knows its cost.

        Before this, a rate table could be configured and never applied, and no
        shipped profile carried one: every live run recorded $0 and the KPI
        page said the factory was free.
        """
        forge = self.clean_review_hook()
        self.seed(forge)
        agent = StubAgent(scripts={7: {"open_questions": [], "usage": {
            "input_tokens": 10000, "output_tokens": 2000}}})
        runner, _, _ = self.make_runner(
            forge, agent=agent, model_rates={"claude-sonnet-4-5": 0.009},
            agent_model="claude-sonnet-4-5-20250929")  # dated id, family rate
        self.assertEqual(runner.tick(), LABEL_DONE)
        with open(os.path.join(self.run_dir(), "state.json"), encoding="utf-8") as fh:
            budget = json.load(fh)["budget"]
        self.assertGreater(budget["cost_usd"], 0.0)
        self.assertAlmostEqual(budget["cost_usd"], budget["cost_usd_estimated"])
        self.assertTrue(all(c["cost_source"] == "estimated" for c in budget["charges"]))

    def test_an_unpriced_model_is_recorded_as_unpriced_not_free(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        agent = StubAgent(scripts={7: {"open_questions": [], "usage": {
            "model": "mystery-1", "input_tokens": 1000, "output_tokens": 100}}})
        runner, _, _ = self.make_runner(forge, agent=agent,
                                        model_rates={"claude-sonnet-4-5": 0.009})
        self.assertEqual(runner.tick(), LABEL_DONE)
        run_dir = self.run_dir()
        with open(os.path.join(run_dir, "state.json"), encoding="utf-8") as fh:
            budget = json.load(fh)["budget"]
        self.assertEqual(budget["cost_usd"], 0.0)
        self.assertTrue(all(c["cost_source"] == "unpriced" for c in budget["charges"]))
        with open(os.path.join(run_dir, "run-log.md"), encoding="utf-8") as fh:
            self.assertIn("no rate for model", fh.read())

    def test_profiles_style_budget_uses_the_sim_constant(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(forge, token_budget=SIM_BUDGET_TOKENS)
        self.assertEqual(runner.tick(), LABEL_DONE)
        with open(os.path.join(self.run_dir(), "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertEqual(state["budget"]["limit_tokens"], SIM_BUDGET_TOKENS)


if __name__ == "__main__":
    unittest.main()
