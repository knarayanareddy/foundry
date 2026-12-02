"""Policy-engine tests (§6 / R-016) — decisions as data, deny by default.

Offline, stdlib only. These pin the shipped policy set (admission template,
stage allowlist, guarded-path escalation, merge-never), the deny-by-default
contract, loud failure on malformed policies, and the closed condition
vocabulary.
"""
import json
import os
import tempfile
import unittest

from factory.runner.policy import (
    CONDITION_KEYS,
    EFFECT_ALLOW,
    EFFECT_DENY,
    EFFECT_ESCALATE,
    KNOWN_ACTIONS,
    PolicyEngine,
    PolicyError,
)

CONFORMING_BODY = (
    "## What/Why\nSomething useful.\n\n"
    "## Acceptance criteria\n- [ ] Criterion one\n\n"
    "## Must not break\n- Existing behavior\n"
)


class ShippedPoliciesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = PolicyEngine("factory/policy")

    def test_conforming_owner_ticket_is_admitted(self) -> None:
        decision = self.engine.evaluate("admit", {
            "author": "owner", "owner": "owner", "body": CONFORMING_BODY})
        self.assertEqual(decision.effect, EFFECT_ALLOW)
        self.assertIn("admission.conforms", decision.matched)

    def test_missing_template_sections_are_denied_with_a_reason(self) -> None:
        decision = self.engine.evaluate("admit", {
            "author": "owner", "owner": "owner", "body": "## What/Why\ndo stuff\n"})
        self.assertEqual(decision.effect, EFFECT_DENY)
        self.assertTrue(any("template section" in r for r in decision.reasons),
                        decision.reasons)

    def test_stages_wisdom_build_and_fix_rounds_are_allowed(self) -> None:
        for stage in ("wisdom", "build", "fix_round", "fix_round_2"):
            decision = self.engine.evaluate("stage", {"stage": stage})
            self.assertEqual(decision.effect, EFFECT_ALLOW, stage)

    def test_unlisted_stage_is_denied_by_default(self) -> None:
        decision = self.engine.evaluate("stage", {"stage": "deploy-to-prod"})
        self.assertEqual(decision.effect, EFFECT_DENY)
        self.assertIn("deny by default", decision.reasons[0])

    def test_guarded_paths_escalate_with_visible_obligations(self) -> None:
        decision = self.engine.evaluate("push", {
            "changed_files": ["factory/runner/runner.py", "pulse/digest.py"]})
        self.assertEqual(decision.effect, EFFECT_ESCALATE)
        self.assertTrue(decision.obligations)
        self.assertIn("push.guarded-escalates", decision.matched)

    def test_plain_push_is_allowed(self) -> None:
        decision = self.engine.evaluate("push", {
            "changed_files": ["pulse/digest.py", "tests/test_digest.py"]})
        self.assertEqual(decision.effect, EFFECT_ALLOW)

    def test_merge_is_denied_to_everyone_always(self) -> None:
        for context in ({}, {"author": "owner", "owner": "owner"},
                        {"changed_files": ["pulse/digest.py"]}):
            decision = self.engine.evaluate("merge_pr", context)
            self.assertEqual(decision.effect, EFFECT_DENY)
            self.assertIn("merge.never", decision.matched)
        self.assertIn("AG1", decision.reasons[0])

    def test_unknown_action_is_denied_by_default(self) -> None:
        decision = self.engine.evaluate("delete-the-database", {})
        self.assertEqual(decision.effect, EFFECT_DENY)

    def test_missing_context_key_makes_its_condition_false(self) -> None:
        # no body in context -> the template-allow rule cannot match ->
        # deny by default (an unverifiable condition never allows)
        decision = self.engine.evaluate("admit", {"author": "owner", "owner": "owner"})
        self.assertEqual(decision.effect, EFFECT_DENY)

    def test_budget_defaults_load(self) -> None:
        defaults = self.engine.defaults("budget")
        self.assertEqual(defaults["default_token_budget"], 120000)
        self.assertEqual(defaults["budget_warn_fraction"], 0.8)


class GlobShapeTests(unittest.TestCase):
    """String-vs-list `when` values (found by the G2a equivalence work).

    A bare string in a glob-shaped condition is ONE pattern. Before the fix,
    `for g in expected` iterated a string's CHARACTERS, so `fnmatch(x, "*")`
    (the first char of `"*git push*"`) matched every context — the shipped
    tools.json denied every Bash call, benign or not.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def _engine(self, policies):
        with open(os.path.join(self.tmp, "p.json"), "w", encoding="utf-8") as fh:
            json.dump({"policies": policies}, fh)
        return PolicyEngine(self.tmp)

    def test_bare_string_is_one_glob_not_a_character_iterable(self) -> None:
        engine = self._engine([
            {"id": "base", "action": "tool_call", "effect": "allow",
             "when": {}, "reasons": ["observable"]},
            {"id": "t", "action": "tool_call", "effect": "deny",
             "when": {"tool_is": "Bash", "tool_args_match": "*git push*"},
             "reasons": ["no push"]},
        ])
        # benign call: the OLD behaviour matched via the '*' character and
        # denied it; now only the baseline allow matches
        benign = engine.evaluate("tool_call", {"tool_name": "Bash",
                                               "tool_args": {"command": "ls"}})
        self.assertEqual(benign.effect, EFFECT_ALLOW)
        self.assertEqual(benign.matched, ("base",))
        offender = engine.evaluate("tool_call", {"tool_name": "Bash",
                                                 "tool_args": {"command": "git push"}})
        self.assertEqual(offender.effect, EFFECT_DENY)
        self.assertEqual(sorted(offender.matched), ["base", "t"])

    def test_string_and_list_shapes_are_equivalent(self) -> None:
        when_str = {"tool_args_match": "*secret*"}
        when_list = {"tool_args_match": ["*secret*"]}
        engine = self._engine([
            {"id": "a", "action": "act", "effect": "deny", "when": when_str,
             "reasons": ["s"]},
            {"id": "b", "action": "act", "effect": "deny", "when": when_list,
             "reasons": ["l"]},
        ])
        ctx = {"tool_name": "Bash", "tool_args": {"k": "a secret v"}}
        d = engine.evaluate("act", ctx)
        self.assertEqual(d.effect, EFFECT_DENY)
        self.assertEqual(sorted(d.matched), ["a", "b"])

    def test_paths_and_sections_accept_bare_strings_too(self) -> None:
        engine = self._engine([
            {"id": "p", "action": "push", "effect": "escalate",
             "when": {"paths_match": "LICENSE"}, "reasons": ["g"]},
            {"id": "s", "action": "admit", "effect": "deny",
             "when": {"body_missing_sections": "## Acceptance criteria"},
             "reasons": ["m"]},
        ])
        self.assertEqual(engine.evaluate("push", {"changed_files": ["LICENSE"]}).effect,
                         EFFECT_ESCALATE)
        # no allow rule in this mini-engine -> unmatched is the default deny
        self.assertEqual(engine.evaluate("push", {"changed_files": ["pulse/digest.py"]}).effect,
                         EFFECT_DENY)
        # a section string must not be split into characters either
        self.assertEqual(engine.evaluate("admit", {"body": "no sections here"}).effect,
                         EFFECT_DENY)
        # section present -> the deny condition does not hold -> default deny
        self.assertEqual(engine.evaluate(
            "admit", {"body": "## Acceptance criteria done"}).effect,
            EFFECT_DENY)
        # ...and the same engine with an allow rule admits it
        engine2 = self._engine([
            {"id": "s", "action": "admit", "effect": "deny",
             "when": {"body_missing_sections": "## Acceptance criteria"},
             "reasons": ["m"]},
            {"id": "ok", "action": "admit", "effect": "allow",
             "when": {"body_has_sections": "## Acceptance criteria"},
             "reasons": ["y"]},
        ])
        self.assertEqual(engine2.evaluate(
            "admit", {"body": "## Acceptance criteria done"}).effect, EFFECT_ALLOW)

    def test_shipped_tools_json_denies_only_real_offenders(self) -> None:
        engine = PolicyEngine("factory/policy")
        for cmd, want in (("ls -la", EFFECT_ALLOW),
                          ("cat factory/runner/policy.py", EFFECT_ALLOW),
                          ("git push origin main", EFFECT_DENY),
                          ("gh pr merge 3 --squash", EFFECT_DENY),
                          ("gh api repos/x/y", EFFECT_DENY),
                          ("rm -rf /", EFFECT_DENY),
                          ("echo 'git push' # just a string", EFFECT_DENY)):
            d = engine.evaluate("tool_call", {"tool_name": "Bash",
                                              "tool_args": {"command": cmd}})
            self.assertEqual(d.effect, want, cmd)
        # non-Bash tools are never caught by the Bash deny rules
        d = engine.evaluate("tool_call", {"tool_name": "Read",
                                          "tool_args": {"path": "LICENSE"}})
        self.assertEqual(d.effect, EFFECT_ALLOW)


class EngineMechanicsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write_policy(self, name: str, data) -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)
        return path

    def test_malformed_json_fails_loudly(self) -> None:
        self.write_policy("broken.json", "{not json")
        with self.assertRaises(PolicyError):
            PolicyEngine(self.tmp.name)

    def test_unknown_effect_fails_loudly(self) -> None:
        self.write_policy("bad.json", {"policies": [
            {"id": "x", "action": "admit", "effect": "maybe", "when": {}}]})
        with self.assertRaises(PolicyError):
            PolicyEngine(self.tmp.name)

    def test_unknown_condition_key_fails_loudly(self) -> None:
        self.write_policy("bad.json", {"policies": [
            {"id": "x", "action": "admit", "effect": "allow",
             "when": {"author_is_buddy_of": True}}]})
        with self.assertRaises(PolicyError):
            PolicyEngine(self.tmp.name)

    def test_unknown_rule_key_fails_loudly(self) -> None:
        self.write_policy("bad.json", {"policies": [
            {"id": "x", "action": "admit", "effect": "allow", "when": {},
             "severity": "high"}]})
        with self.assertRaises(PolicyError):
            PolicyEngine(self.tmp.name)

    def test_empty_policy_dir_fails_loudly(self) -> None:
        with self.assertRaises(PolicyError):
            PolicyEngine(self.tmp.name)  # exists but has no *.json
        with self.assertRaises(PolicyError):
            PolicyEngine(os.path.join(self.tmp.name, "nope"))

    def test_most_restrictive_wins_and_obligations_union(self) -> None:
        self.write_policy("multi.json", {"policies": [
            {"id": "allow-all", "action": "push", "effect": "allow", "when": {},
             "reasons": ["fine"], "obligations": ["state rollback"]},
            {"id": "escalate-guarded", "action": "push", "effect": "escalate",
             "when": {"paths_match": ["factory/**"]},
             "reasons": ["trust root"], "obligations": ["human review"]},
        ]})
        engine = PolicyEngine(self.tmp.name)
        decision = engine.evaluate("push", {"changed_files": ["factory/x.py"]})
        self.assertEqual(decision.effect, EFFECT_ESCALATE)
        self.assertEqual(set(decision.obligations), {"state rollback", "human review"})
        plain = engine.evaluate("push", {"changed_files": ["pulse/x.py"]})
        self.assertEqual(plain.effect, EFFECT_ALLOW)

    def test_denial_beats_escalation(self) -> None:
        self.write_policy("multi.json", {"policies": [
            {"id": "escalate", "action": "push", "effect": "escalate", "when": {}},
            {"id": "deny-secret", "action": "push", "effect": "deny",
             "when": {"paths_match": ["**/*secret*"]}},
        ]})
        engine = PolicyEngine(self.tmp.name)
        decision = engine.evaluate("push", {"changed_files": ["keys/api_secret.pem"]})
        self.assertEqual(decision.effect, EFFECT_DENY)

    def test_condition_vocabulary_is_closed(self) -> None:
        # The pin includes the R-016-era tool-call PEP keys (plan G1d): the
        # vocabulary is closed, and widening it is a deliberate, tested act.
        self.assertEqual(CONDITION_KEYS, frozenset({
            "author_is_owner", "author_is_not_owner",
            "body_has_sections", "body_missing_sections",
            "paths_match", "no_paths_match",
            "stage_is", "stage_prefix",
            "tool_is", "tool_args_match"}))
        self.assertIn("tool_call", KNOWN_ACTIONS)


if __name__ == "__main__":
    unittest.main()
