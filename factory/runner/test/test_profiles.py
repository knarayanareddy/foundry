"""Deployment-profile tests (§7) — the compose/k8s/vm split as runner configs.

Offline, stdlib only. These pin: every shipped profile loads and validates,
loud failure on unknown profiles/keys/malformed JSON, the profile→RunnerConfig
mapping, profile-aware preflight, and the end-to-end wiring (a delivery-team
run under the shipped policy + authz surfaces reaches `agent-done`).
"""
import json
import os
import re
import tempfile
import unittest

from factory.runner.models import COST_ESTIMATED, load_rates, price_usage
from factory.runner.profiles import (
    ProfileError,
    load_profile,
    profile_config_fields,
    profile_names,
    profile_problems,
)
from factory.runner.runner import (
    LABEL_DONE,
    LABEL_NEEDS_HELP,
    LABEL_READY,
    Runner,
    RunnerConfig,
    preflight,
)


def _always(x):  # which() stub: everything is present
    return f"/usr/bin/{x}"


def _nothing(x):  # which() stub: nothing is present
    return None


class ShippedProfilesTests(unittest.TestCase):
    def test_all_shipped_profiles_load(self) -> None:
        names = profile_names()
        self.assertEqual(names, ["ci", "ci-bootstrap", "k8s", "local", "vm"])
        for name in names:
            profile = load_profile(name)
            self.assertEqual(profile.name, name)

    def test_local_is_offline_and_unbudgeted(self) -> None:
        local = load_profile("local")
        self.assertEqual(local.agent, "stub")
        self.assertEqual(local.forge, "stub")
        self.assertIsNone(local.token_budget)
        self.assertIsNone(local.policy_dir)

    def test_prod_profiles_share_one_posture(self) -> None:
        for name in ("ci", "vm", "k8s"):
            p = load_profile(name)
            self.assertEqual(p.agent, "claude", name)
            self.assertEqual(p.forge, "gh", name)
            self.assertEqual(p.token_budget, 120000, name)  # the sim's BUDGET
            self.assertEqual(p.policy_dir, "factory/policy", name)
            self.assertEqual(p.authz_file, "factory/authz/roles.json", name)
            self.assertTrue(p.notes, name)

    def test_prod_profiles_carry_the_operator_gate(self) -> None:
        """R-022 (plan G2b): production profiles demand a verified operator
        token — the gate refuses ticks until `oidc login` has produced a
        cache. local stays open: it is the offline experiment profile."""
        for name in ("ci", "vm", "k8s"):
            p = load_profile(name)
            self.assertTrue(p.require_operator_token, name)
            self.assertTrue(p.token_file, name)
            self.assertTrue(p.oidc_jwks, name)
            self.assertTrue(p.oidc_issuer, name)
            self.assertTrue(p.oidc_audience, name)
        self.assertFalse(load_profile("local").require_operator_token)

    def test_config_fields_build_a_valid_runner_config(self) -> None:
        profile = load_profile("ci")
        fields = profile_config_fields(profile, owner="owner", repo="o/r")
        cfg = RunnerConfig(owner="owner", repo="o/r", **fields)
        self.assertEqual(cfg.team, "solo")
        self.assertEqual(cfg.token_budget, 120000)
        self.assertEqual(cfg.policy_dir, "factory/policy")
        self.assertEqual(cfg.profile, "ci")


class RateWiringTests(unittest.TestCase):
    """A rate table nothing loads prices nothing — the D4 failure again, for money."""

    CLAUDE_PROFILES = ("ci", "ci-bootstrap", "k8s", "vm")

    def test_every_live_claude_profile_carries_a_rate_table(self) -> None:
        for name in self.CLAUDE_PROFILES:
            with self.subTest(profile=name):
                profile = load_profile(name)
                self.assertEqual(profile.model_rates, "factory/models/rates.json")
                self.assertTrue(load_rates(profile.model_rates))

    def test_the_rate_table_prices_the_model_the_workflow_pins(self) -> None:
        """`FOUNDRY_AGENT_MODEL` is a dated id; the table names the family.

        If those two ever stop matching, every live charge silently becomes
        $0 — this test is the only thing that notices.
        """
        wf = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))))), ".github", "workflows",
            "factory-run.yml")
        with open(wf, encoding="utf-8") as fh:
            pinned = re.search(r"FOUNDRY_AGENT_MODEL:\s*([\w.-]+)", fh.read())
        self.assertIsNotNone(pinned, "FOUNDRY_AGENT_MODEL not found in factory-run.yml")
        rates = load_rates(load_profile("ci-bootstrap").model_rates)
        cost, source = price_usage({"input_tokens": 1000, "output_tokens": 1000},
                                   rates, model=pinned.group(1))
        self.assertEqual(source, COST_ESTIMATED, f"model {pinned.group(1)} is unpriced")
        self.assertGreater(cost, 0)

    """PR B: the live path runs a profile, and the first tick must not be stuck.

    `ci` demands an operator token, which an ephemeral Actions runner cannot
    hold before an identity provider exists — verified: a tick under `ci` on
    this repo ends `agent-needs-help` at "cannot read an operator token".
    `ci-bootstrap` is `ci` minus exactly that gate, so the first live run is
    metered and policy-checked instead of refused.
    """

    GUARDRAILS = ("token_budget", "policy_dir", "authz_file", "scan_allowlist",
                  "team", "checks_command", "max_fix_rounds", "sealed_dir")

    def test_bootstrap_is_ci_minus_the_operator_gate_only(self) -> None:
        ci = profile_config_fields(load_profile("ci"), owner="owner", repo="o/r")
        boot = profile_config_fields(load_profile("ci-bootstrap"), owner="owner",
                                     repo="o/r")
        for key in self.GUARDRAILS:
            self.assertEqual(ci[key], boot[key], f"{key} must not differ")
        self.assertTrue(ci["require_operator_token"])
        self.assertFalse(boot["require_operator_token"])
        # the gate is the only difference: identity settings are absent, not faked
        for key in ("token_file", "oidc_jwks", "oidc_issuer", "oidc_audience"):
            self.assertIsNone(boot[key], key)

    def test_bootstrap_still_demands_the_model_key_forge_and_repo(self) -> None:
        profile = load_profile("ci-bootstrap")
        ready = {"ANTHROPIC_API_KEY": "k", "GH_TOKEN": "t"}
        tools = {"git", "gh", "claude"}
        which = lambda name: f"/usr/bin/{name}" if name in tools else None
        self.assertEqual(profile_problems(profile, "o/r", ready, which), [])
        no_key = profile_problems(profile, "o/r", {"GH_TOKEN": "t"}, which)
        self.assertTrue(any("model key" in p for p in no_key), no_key)
        no_repo = profile_problems(profile, "", ready, which)
        self.assertTrue(any("repo" in p for p in no_repo), no_repo)

    def _tick(self, profile_name: str):
        from factory.runner.agent import StubAgent
        from factory.runner.forge import Review, StubForge
        from factory.runner.gitops import SimGit

        class Hook(StubForge):
            def create_pr(self, branch, title, body, head_sha):
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [Review(sha=head_sha,
                                                    status="completed", findings=[])])
                return pr

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        evidence = os.path.join(tmp.name, "runs")
        fields = profile_config_fields(load_profile(profile_name), owner="owner")
        fields["evidence_dir"] = evidence
        forge = Hook()
        forge.seed_ticket(7, "owner", "Digest: ordering",
                          "## What/Why\nx\n\n## Acceptance criteria\n- [ ] C\n\n"
                          "## Must not break\n- E\n", labels=[LABEL_READY])
        runner = Runner(RunnerConfig(owner="owner", **fields), forge, SimGit(),
                        StubAgent(), evidence_dir=evidence)
        runner.config.check_runner = lambda: (True, "simulated checks green")
        outcome = runner.tick()
        run_dir = os.path.join(evidence, [d for d in os.listdir(evidence)
                                          if d.startswith("run-issue-7")][0])
        with open(os.path.join(run_dir, "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        return outcome, state, forge

    def test_ci_profile_refuses_the_first_tick_without_a_token(self) -> None:
        outcome, state, forge = self._tick("ci")
        self.assertEqual(outcome, LABEL_NEEDS_HELP)
        self.assertIsNone(state.get("budget"))
        self.assertIn("operator token", forge.comments[7][-1])

    def test_bootstrap_profile_lets_the_first_tick_run_metered_and_governed(self) -> None:
        outcome, state, _ = self._tick("ci-bootstrap")
        self.assertEqual(outcome, LABEL_DONE)
        budget = state.get("budget") or {}
        self.assertEqual(budget.get("limit_tokens"), 120000)  # the ceiling is live
        controls = state.get("controls") or {}
        self.assertEqual(controls.get("profile"), "ci-bootstrap")
        self.assertEqual(controls.get("policy_dir"), "factory/policy")
        self.assertEqual(controls.get("authz_file"), "factory/authz/roles.json")
        self.assertFalse(controls.get("require_operator_token"))


class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name: str, data) -> None:
        with open(os.path.join(self.tmp.name, name), "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)

    def test_unknown_profile_lists_the_known_ones(self) -> None:
        self.write("local.json", {"agent": "stub"})
        with self.assertRaises(ProfileError) as ctx:
            load_profile("nope", profiles_dir=self.tmp.name)
        self.assertIn("local", str(ctx.exception))

    def test_unknown_key_fails_loudly(self) -> None:
        self.write("bad.json", {"agent": "stub", "teammm": "solo"})
        with self.assertRaises(ProfileError):
            load_profile("bad", profiles_dir=self.tmp.name)

    def test_malformed_json_fails_loudly(self) -> None:
        self.write("bad.json", "{oops")
        with self.assertRaises(ProfileError):
            load_profile("bad", profiles_dir=self.tmp.name)

    def test_invalid_values_fail_loudly(self) -> None:
        for bad in ({"agent": "gpt"}, {"forge": "gitlab"},
                    {"token_budget": 0}, {"token_budget": "many"},
                    {"budget_warn_fraction": 0}, {"max_fix_rounds": -1},
                    {"team": 7}, {"policy_dir": 7}):
            self.write("bad.json", bad)
            with self.assertRaises(ProfileError, msg=str(bad)):
                load_profile("bad", profiles_dir=self.tmp.name)
            os.remove(os.path.join(self.tmp.name, "bad.json"))

    def test_operator_gate_needs_identity_to_be_useful(self) -> None:
        """R-022: require_operator_token=true without token_file + oidc_jwks
        is a profile that would refuse every tick for lack of a verifier —
        fail loudly at load, not mysteriously at runtime."""
        self.write("bad.json", {"agent": "stub", "require_operator_token": True})
        with self.assertRaises(ProfileError) as ctx:
            load_profile("bad", profiles_dir=self.tmp.name)
        self.assertIn("token_file", str(ctx.exception))
        self.assertIn("oidc_jwks", str(ctx.exception))

    def test_research_keys_are_validated_and_passthrough(self) -> None:
        """R-024: codebase_index / org_memory are booleans that reach the
        RunnerConfig; a non-boolean fails loudly like every other key."""
        for key in ("codebase_index", "org_memory"):
            self.write("bad.json", {"agent": "stub", key: "yes"})
            with self.assertRaises(ProfileError, msg=key):
                load_profile("bad", profiles_dir=self.tmp.name)
            os.remove(os.path.join(self.tmp.name, "bad.json"))
        self.write("research.json", {"agent": "stub", "team": "solo",
                                     "codebase_index": True,
                                     "org_memory": True})
        profile = load_profile("research", profiles_dir=self.tmp.name)
        fields = profile_config_fields(profile, owner="owner")
        self.assertTrue(fields["codebase_index"])
        self.assertTrue(fields["org_memory"])
        cfg = RunnerConfig(owner="owner", **fields)
        self.assertTrue(cfg.codebase_index)
        self.assertTrue(cfg.org_memory)
        # and the shipped profiles keep the pre-G2d defaults
        for name in ("ci", "vm", "k8s", "local"):
            p = load_profile(name)
            self.assertFalse(p.codebase_index, name)
            self.assertFalse(p.org_memory, name)


class PreflightProfileTests(unittest.TestCase):
    def test_claude_profile_demands_its_cli_and_key(self) -> None:
        problems = preflight(repo="o/r", environ={}, which=_nothing,
                             profile_name="ci")
        joined = " ".join(problems)
        self.assertIn("claude", joined)
        self.assertIn("gh", joined)
        self.assertIn("model key", joined)

    def test_stub_profile_needs_no_credentials(self) -> None:
        problems = preflight(repo="", environ={}, which=_nothing,
                             profile_name="local")
        # only the git check survives; no gh/claude/key demands
        self.assertEqual(problems, ["git not found on PATH"])

    def test_missing_policy_dir_is_a_problem(self) -> None:
        profile = load_profile("ci")
        broken = type(profile)(**{**profile.__dict__, "policy_dir": "nope",
                                  "authz_file": "nope.json"})
        problems = profile_problems(broken, repo="o/r",
                                    environ={"GH_TOKEN": "x", "ANTHROPIC_API_KEY": "y"},
                                    which=_always)
        self.assertTrue(any("policy_dir" in p for p in problems))
        self.assertTrue(any("authz_file" in p for p in problems))

    def test_unknown_profile_in_preflight_fails_loudly(self) -> None:
        problems = preflight(profile_name="definitely-not-a-profile")
        self.assertTrue(any("unknown profile" in p for p in problems))


class EndToEndWiringTests(unittest.TestCase):
    """A delivery-team run under the shipped policy + authz surfaces, offline."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.evidence = os.path.join(self.tmp.name, "runs")

    def test_delivery_team_with_policy_and_authz_reaches_done(self) -> None:
        from factory.runner.agent import StubAgent
        from factory.runner.forge import Review, StubForge
        from factory.runner.gitops import SimGit

        forge = StubForge()

        class Hook(StubForge):
            def create_pr(self, branch, title, body, head_sha):
                pr = super().create_pr(branch, title, body, head_sha)
                self.script_reviews(branch, [Review(sha=head_sha,
                                                    status="completed", findings=[])])
                return pr

        forge = Hook()
        body = ("## What/Why\nTeam leads need blockers on top.\n\n"
                "## Acceptance criteria\n- [ ] Blockers sort first\n\n"
                "## Must not break\n- Existing digest format\n")
        forge.seed_ticket(7, "owner", "Digest: blockers-first ordering", body,
                          labels=[LABEL_READY])
        cfg = RunnerConfig(owner="owner", evidence_dir=self.evidence,
                           team="delivery", policy_dir="factory/policy",
                           authz_file="factory/authz/roles.json",
                           token_budget=120000)
        runner = Runner(cfg, forge, SimGit(), StubAgent(),
                        evidence_dir=self.evidence)
        runner.config.check_runner = lambda: (True, "simulated checks green")
        self.assertEqual(runner.tick(), LABEL_DONE)
        # the team actually composed: role prompts recorded, handoffs flowed
        self.assertIn("wisdom", runner.agent.role_prompts)
        self.assertIn("implement", runner.agent.role_prompts)
        self.assertIn("wisdom", runner.agent.handoff_log())
        # the policy engine was live and the push carried no obligations
        # (pulse/digest.py is not guarded)
        self.assertIsNotNone(runner.policy_engine)
        # the ledger verified end to end
        from factory.runner.ledger import verify_ledger
        run_dirs = [d for d in os.listdir(self.evidence) if d.startswith("run-issue-7")]
        ok, problems, count = verify_ledger(
            os.path.join(self.evidence, run_dirs[0], "ledger.jsonl"))
        self.assertTrue(ok, problems)
        self.assertGreater(count, 3)


if __name__ == "__main__":
    unittest.main()
