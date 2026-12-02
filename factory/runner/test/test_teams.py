"""Specialised-team tests (§4) — composition over the unchanged protocol.

Offline, stdlib only. These pin: solo passthrough, role-prompt construction
for real adapters (the `_run` seam), handoff artifacts, the stub delegation
path (honest rehearsal, not a fake performance), and loud failure on unknown
teams.
"""
import unittest

from factory.runner.agent import AgentResult, StubAgent
from factory.runner.teams import (
    DELIVERY_TEAM,
    TEAMS,
    TeamAgent,
    build_role_prompt,
    build_team,
    describe_team,
    get_team,
    team_names,
)

TICKET_BODY = "## What/Why\nDo the thing.\n\n## Acceptance criteria\n- [ ] x\n"


class _FakeRunnableBase:
    """A base adapter WITH the `_run` seam (like ClaudeAgent): every stage
    executes the prompt it is given and stamps provenance onto it."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.agent_version = "fake-1.0"

    def _run(self, prompt: str) -> AgentResult:
        self.prompts.append(prompt)
        from factory.runner.agent import prompt_sha
        return AgentResult(
            changed_files=["pulse/digest.py"], committed=True,
            notes=f"ran as given", agent_version=self.agent_version,
            prompt_sha=prompt_sha(prompt),
            usage={"input_tokens": 100, "output_tokens": 50},
        )

    def wisdom(self, ticket_body, ticket_number, context=""):  # pragma: no cover
        raise AssertionError("TeamAgent must use _run, not the protocol methods")

    def implement(self, ticket_body, ticket_number, context):  # pragma: no cover
        raise AssertionError("TeamAgent must use _run, not the protocol methods")

    def fix_round(self, ticket_body, ticket_number, findings):  # pragma: no cover
        raise AssertionError("TeamAgent must use _run, not the protocol methods")


class SoloTests(unittest.TestCase):
    def test_solo_returns_the_base_unchanged(self) -> None:
        base = StubAgent()
        self.assertIs(build_team("solo", base), base)

    def test_unknown_team_fails_loudly(self) -> None:
        with self.assertRaises(ValueError):
            build_team("crew-of-the-month", StubAgent())
        with self.assertRaises(ValueError):
            get_team("nope")

    def test_registry_shape(self) -> None:
        self.assertIn("solo", TEAMS)
        self.assertIn("delivery", TEAMS)
        self.assertEqual(team_names(), ["delivery", "solo"])
        self.assertEqual(describe_team("solo")["roles"], [])
        delivery = describe_team("delivery")
        stages = {r["stage"] for r in delivery["roles"]}
        self.assertEqual(stages, {"wisdom", "implement", "fix_round", "(auxiliary)"})


class DeliveryTeamTests(unittest.TestCase):
    def test_all_stages_execute_role_prompts(self) -> None:
        base = _FakeRunnableBase()
        team = build_team("delivery", base)
        self.assertIsInstance(team, TeamAgent)
        team.wisdom(TICKET_BODY, 7)
        team.implement(TICKET_BODY, 7, context="branch agent/issue-7; base abc")
        team.fix_round(TICKET_BODY, 7, findings=[{"id": 1, "severity": "High"}])
        self.assertEqual(len(base.prompts), 3)
        # each stage ran its OWN role prompt: persona, playbook, instructions
        self.assertIn("**architect**", base.prompts[0])
        self.assertIn("investigate.md", base.prompts[0])
        self.assertIn("**developer**", base.prompts[1])
        self.assertIn("implement.md", base.prompts[1])
        self.assertIn("**reviewer-liaison**", base.prompts[2])
        self.assertIn("resolve-findings.md", base.prompts[2])
        # findings ride the fix_round role prompt
        self.assertIn('"id": 1', base.prompts[2])
        # distinct roles -> distinct prompt shas (R-010 provenance)
        shas = team.role_prompts
        self.assertEqual(len(set(shas.values())), 3)

    def test_handoffs_flow_and_are_untrusted_wrapped(self) -> None:
        base = _FakeRunnableBase()
        team = build_team("delivery", base)
        team.wisdom(TICKET_BODY, 7)
        log = team.handoff_log()
        self.assertIn("wisdom", log)
        team.implement(TICKET_BODY, 7, context="branch x; base y")
        # the developer's prompt carries the QA checklist AND the architect handoff
        dev_prompt = team.role_prompts["implement"]
        self.assertIn("[qa checklist]", dev_prompt)
        self.assertIn("Handoff from architect", dev_prompt)
        self.assertIn("BEGIN UNTRUSTED", dev_prompt)  # handoff wrapped, not trusted
        # the ticket body is always wrapped untrusted
        self.assertIn("BEGIN UNTRUSTED TICKET TEXT", dev_prompt)

    def test_results_carry_the_team_marker(self) -> None:
        base = _FakeRunnableBase()
        team = build_team("delivery", base)
        result = team.wisdom(TICKET_BODY, 7)
        self.assertIn("[team:delivery]", result.notes)
        self.assertEqual(result.agent_version, "fake-1.0")  # provenance passthrough

    def test_role_prompt_is_pure_and_deterministic(self) -> None:
        architect = DELIVERY_TEAM.role_for("wisdom")
        p1 = build_role_prompt(architect, "wisdom", 7, TICKET_BODY, context="c")
        p2 = build_role_prompt(architect, "wisdom", 7, TICKET_BODY, context="c")
        self.assertEqual(p1, p2)
        self.assertIn("Role instructions:", p1)


class StubDelegationTests(unittest.TestCase):
    """The stub path is an honest rehearsal: it delegates, records the plan,
    and never pretends to be a real team performance."""

    def test_stub_implement_receives_augmented_context(self) -> None:
        base = StubAgent()
        team = build_team("delivery", base)
        team.wisdom(TICKET_BODY, 7)
        result = team.implement(TICKET_BODY, 7, context="branch x; base y")
        self.assertEqual(base.calls[-1], ("implement", 7))
        self.assertTrue(result.committed)
        self.assertIn("[team:delivery]", result.notes)
        # the stub's prompt sha covers the augmented context -> role-differentiated
        from factory.runner.agent import build_implement_prompt, prompt_sha
        # (we cannot see the context the stub built, but role_prompts records
        #  the team's intent and handoff_log the artifacts)
        self.assertIn("implement", team.role_prompts)

    def test_stub_wisdom_and_fix_round_delegate(self) -> None:
        base = StubAgent()
        team = build_team("delivery", base)
        team.wisdom(TICKET_BODY, 7)
        team.fix_round(TICKET_BODY, 7, findings=[{"id": 1}])
        self.assertEqual(base.calls, [("wisdom", 7), ("fix_round", 7)])

    def test_team_without_roles_for_a_stage_delegates(self) -> None:
        # a hypothetical team missing a stage role must still work
        from factory.runner.teams import TeamPlan
        plan = TeamPlan(name="partial", roles=(DELIVERY_TEAM.role_for("wisdom"),))
        base = StubAgent()
        team = TeamAgent(base, plan)
        self.assertTrue(team.implement(TICKET_BODY, 7, context="c").committed)
        self.assertTrue(team.fix_round(TICKET_BODY, 7, findings=[]).committed)


if __name__ == "__main__":
    unittest.main()
