"""OPA backend tests (R-021, plan G2a) — the swap point, exercised three ways.

Offline, stdlib only, with one honest exception: the equivalence harness
against a REAL `opa` binary. It looks for $FOUNDRY_OPA or `opa` on PATH and
**skips by name when neither exists** — a skipped equivalence run is a
named gap (G4b runs it on the policy host), never a silent pass. Everything
else runs everywhere:

1. plumbing — OpaBackend against an injected fake `run` (command shape,
   input document, parsing, every fail-closed path);
2. shadow — ShadowBackend agreement/disagreement/error semantics;
3. integration — a fail-closed backend inside a real tick, and a shadow
   backend that never breaks a run but always records drift;
4. equivalence — the shipped policy set (plus a full-vocabulary fixture
   policy dir) through the JSON engine and the real OPA evaluator, compared
   as normalised decisions.
"""
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest

from factory.runner.policy import (
    EFFECT_ALLOW,
    EFFECT_DENY,
    EFFECT_ESCALATE,
    Decision,
    PolicyEngine,
    serialize_tool_args,
)
from factory.runner.policy_opa import (
    REGO_DIR,
    OpaBackend,
    PolicyBackendError,
    ShadowBackend,
    build_policy_backend,
    decisions_agree,
)
from factory.runner.test.test_evidence_wiring import (
    LABEL_DONE,
    LABEL_NEEDS_HELP,
    SCOPED_BODY,
    WiringHarness,
)
from factory.runner.ledger import LEDGER_NAME
from factory.runner.journal import read_journal

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SHIPPED_POLICY_DIR = os.path.join(REPO_ROOT, "factory", "policy")


def _find_opa():
    """$FOUNDRY_OPA, then PATH. None -> the equivalence harness skips."""
    env = os.environ.get("FOUNDRY_OPA")
    if env and os.path.exists(env):
        return env
    return shutil.which("opa")


OPA_BINARY = _find_opa()


class _FakeRun:
    """Stands in for subprocess.run; records the call, returns a canned result."""

    def __init__(self, stdout="", returncode=0, stderr="", exc=None):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.exc = exc
        self.calls = []
        self.inputs_seen = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        # read the --input document while it still exists
        if "--input" in cmd:
            path = cmd[cmd.index("--input") + 1]
            with open(path, encoding="utf-8") as fh:
                self.inputs_seen.append(json.load(fh))
        if self.exc is not None:
            raise self.exc
        return types.SimpleNamespace(stdout=self.stdout, stderr=self.stderr,
                                     returncode=self.returncode)


def _opa_result(value):
    return json.dumps({"result": [{"expressions": [{"value": value,
                                                    "text": "data.foundry.decision"}]}]})


def _decision_value(effect="allow", reasons=("r",), obligations=(), matched=("m",)):
    return {"effect": effect, "reasons": list(reasons),
            "obligations": list(obligations), "matched": list(matched)}


class PlumbingTests(unittest.TestCase):
    """OpaBackend without a binary: command, document, parsing, fail-closed."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        shutil.copytree(SHIPPED_POLICY_DIR, os.path.join(self.tmp, "policy"))
        self.policy_dir = os.path.join(self.tmp, "policy")

    def _backend(self, fake):
        return OpaBackend(self.policy_dir, opa_binary="opa-fake",
                          run=fake, rego_dir=REGO_DIR)

    def test_command_shape(self) -> None:
        fake = _FakeRun(stdout=_opa_result(_decision_value()))
        self._backend(fake).evaluate("stage", {"stage": "wisdom"})
        cmd = fake.calls[0]
        self.assertEqual(cmd[0], "opa-fake")
        self.assertEqual(cmd[1], "eval")
        self.assertEqual(cmd[cmd.index("-d") + 1], REGO_DIR)
        self.assertEqual(cmd[cmd.index("-f") + 1], "json")
        self.assertEqual(cmd[-1], "data.foundry.decision")
        self.assertIn("--input", cmd)

    def test_input_document_carries_action_context_and_rules(self) -> None:
        fake = _FakeRun(stdout=_opa_result(_decision_value()))
        self._backend(fake).evaluate("push", {"changed_files": ["LICENSE"]})
        doc = fake.inputs_seen[0]
        self.assertEqual(doc["action"], "push")
        self.assertEqual(doc["context"], {"changed_files": ["LICENSE"]})
        ids = {r["id"] for r in doc["rules"]}
        self.assertIn("push.guarded-escalates", ids)
        self.assertIn("merge.never", ids)
        for rule in doc["rules"]:
            self.assertEqual(set(rule), {"id", "action", "effect", "when",
                                         "reasons", "obligations"})

    def test_tool_args_are_serialised_exactly_like_the_json_engine(self) -> None:
        fake = _FakeRun(stdout=_opa_result(_decision_value()))
        args = {"command": "git push", "nested": {"b": 1, "a": [2, 3]}}
        self._backend(fake).evaluate("tool_call",
                                     {"tool_name": "Bash", "tool_args": args})
        doc = fake.inputs_seen[0]
        self.assertEqual(doc["context"]["tool_args_json"], serialize_tool_args(args))
        self.assertEqual(doc["context"]["tool_args_json"],
                         json.dumps(args, sort_keys=True))
        # absent or null tool_args -> no injected key (condition stays false)
        for ctx in ({"tool_name": "Bash"}, {"tool_name": "Bash", "tool_args": None}):
            fake2 = _FakeRun(stdout=_opa_result(_decision_value()))
            self._backend(fake2).evaluate("tool_call", ctx)
            self.assertNotIn("tool_args_json", fake2.inputs_seen[0]["context"])

    def test_decision_parsing_all_effects(self) -> None:
        for effect in (EFFECT_ALLOW, EFFECT_ESCALATE, EFFECT_DENY):
            fake = _FakeRun(stdout=_opa_result(
                _decision_value(effect=effect, reasons=("why",),
                                obligations=("do x",), matched=("rule.id",))))
            d = self._backend(fake).evaluate("push", {})
            self.assertEqual(d.effect, effect)
            self.assertEqual(d.reasons, ("why",))
            self.assertEqual(d.obligations, ("do x",))
            self.assertEqual(d.matched, ("rule.id",))

    def _assert_fail_closed(self, fake, needle):
        d = self._backend(fake).evaluate("stage", {"stage": "wisdom"})
        self.assertEqual(d.effect, EFFECT_DENY)
        self.assertIn("failed closed", d.reasons[0])
        self.assertIn(needle, d.reasons[0])
        self.assertEqual(d.matched, ())

    def test_every_failure_mode_fails_closed(self) -> None:
        cases = [
            (_FakeRun(exc=FileNotFoundError("opa")), "not on PATH"),
            (_FakeRun(exc=subprocess.TimeoutExpired(cmd="opa", timeout=15)), "timed out"),
            (_FakeRun(stdout="", returncode=1, stderr="rego compile error"), "exited 1"),
            (_FakeRun(stdout="not json at all"), "unparseable"),
            (_FakeRun(stdout='{"errors": [{"message": "type error"}]}'), "type error"),
            (_FakeRun(stdout='{"result": []}'), "no decision value"),
            (_FakeRun(stdout=_opa_result(_decision_value(effect="maybe"))), "unknown effect"),
            (_FakeRun(stdout=_opa_result({"effect": "allow", "reasons": "not-a-list",
                                          "obligations": [], "matched": []})),
             "malformed 'reasons'"),
            (_FakeRun(stdout=_opa_result({"effect": "allow",
                                          "obligations": [], "matched": []})),
             "missing 'reasons'"),  # a decision must carry every key
            (_FakeRun(stdout='"a string"'), "not a JSON object"),
        ]
        for fake, needle in cases:
            with self.subTest(needle=needle):
                self._assert_fail_closed(fake, needle)

    def test_temp_input_file_is_cleaned_up(self) -> None:
        fake = _FakeRun(stdout=_opa_result(_decision_value()))
        backend = self._backend(fake)
        before = {p for p in os.listdir(tempfile.gettempdir())
                  if p.startswith("foundry-opa-")}
        backend.evaluate("stage", {"stage": "wisdom"})
        after = {p for p in os.listdir(tempfile.gettempdir())
                 if p.startswith("foundry-opa-")}
        self.assertEqual(after - before, set())

    def test_malformed_policy_dir_still_fails_loud_at_construction(self) -> None:
        with open(os.path.join(self.policy_dir, "admission.json"), "w",
                  encoding="utf-8") as fh:
            fh.write("{broken")
        fake = _FakeRun(stdout=_opa_result(_decision_value()))
        with self.assertRaises(Exception):
            self._backend(fake)  # PolicyError from the shared loader


class ShadowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        shutil.copytree(SHIPPED_POLICY_DIR, os.path.join(self.tmp, "policy"))

    def _stub(self, decision=None, exc=None):
        if exc is not None:
            def evaluate(action, context=None):
                raise exc
            return types.SimpleNamespace(evaluate=evaluate)
        return types.SimpleNamespace(
            evaluate=lambda action, context=None: decision)

    def _shadow(self, shadow_stub, on_disagreement=None):
        primary = PolicyEngine(os.path.join(self.tmp, "policy"))
        return ShadowBackend(primary, shadow_stub,
                             on_disagreement=on_disagreement)

    def test_agreement_returns_primary_and_records_nothing(self) -> None:
        primary = PolicyEngine(os.path.join(self.tmp, "policy"))
        agree = primary.evaluate("stage", {"stage": "wisdom"})
        shadow = self._shadow(self._stub(decision=agree))
        d = shadow.evaluate("stage", {"stage": "wisdom"})
        self.assertEqual(d, agree)
        self.assertEqual(shadow.pending, [])

    def test_disagreement_keeps_primary_and_records_both(self) -> None:
        shadow = self._shadow(self._stub(decision=Decision(
            effect=EFFECT_DENY, reasons=("opa says no",), matched=())))
        d = shadow.evaluate("stage", {"stage": "wisdom"})
        self.assertEqual(d.effect, EFFECT_ALLOW, "JSON is authoritative")
        self.assertEqual(len(shadow.pending), 1)
        record = shadow.pending[0]
        self.assertEqual(record["action"], "stage")
        self.assertEqual(record["json"]["effect"], EFFECT_ALLOW)
        self.assertEqual(record["opa"]["effect"], EFFECT_DENY)
        self.assertIsNone(record["opa_error"])

    def test_order_and_duplicate_differences_are_agreement(self) -> None:
        primary = PolicyEngine(os.path.join(self.tmp, "policy"))
        real = primary.evaluate("push", {"changed_files": ["LICENSE"]})
        reordered = Decision(effect=real.effect,
                             reasons=tuple(reversed(real.reasons)),
                             obligations=real.obligations,
                             matched=tuple(reversed(real.matched)) + real.matched[:1])
        shadow = self._shadow(self._stub(decision=reordered))
        shadow.evaluate("push", {"changed_files": ["LICENSE"]})
        self.assertEqual(shadow.pending, [], "set comparison, not sequence")

    def test_shadow_error_is_recorded_not_raised(self) -> None:
        shadow = self._shadow(self._stub(exc=RuntimeError("opa exploded")))
        d = shadow.evaluate("stage", {"stage": "wisdom"})
        self.assertEqual(d.effect, EFFECT_ALLOW)
        self.assertEqual(len(shadow.pending), 1)
        self.assertIn("opa exploded", shadow.pending[0]["opa_error"])
        self.assertIsNone(shadow.pending[0]["opa"])

    def test_callback_fires_and_a_broken_callback_is_survivable(self) -> None:
        seen = []
        shadow = self._shadow(self._stub(decision=Decision(effect=EFFECT_DENY)),
                              on_disagreement=seen.append)
        shadow.evaluate("stage", {"stage": "wisdom"})
        self.assertEqual(len(seen), 1)

        def explode(record):
            raise RuntimeError("sink down")
        shadow2 = self._shadow(self._stub(decision=Decision(effect=EFFECT_DENY)),
                               on_disagreement=explode)
        d = shadow2.evaluate("stage", {"stage": "wisdom"})
        self.assertEqual(d.effect, EFFECT_ALLOW)
        self.assertEqual(len(shadow2.pending), 1)

    def test_drain_empties_pending(self) -> None:
        shadow = self._shadow(self._stub(decision=Decision(effect=EFFECT_DENY)))
        shadow.evaluate("stage", {"stage": "wisdom"})
        shadow.evaluate("stage", {"stage": "build"})
        self.assertEqual(len(shadow.pending), 2)
        drained = shadow.drain()
        self.assertEqual(len(drained), 2)
        self.assertEqual(shadow.pending, [])

    def test_build_policy_backend_selects_the_engine(self) -> None:
        policy_dir = os.path.join(self.tmp, "policy")
        self.assertIsInstance(build_policy_backend(policy_dir, "json"), PolicyEngine)
        opa = build_policy_backend(policy_dir, "opa", opa_binary="opa")
        self.assertIsInstance(opa, OpaBackend)
        shadow = build_policy_backend(policy_dir, "shadow", opa_binary="opa")
        self.assertIsInstance(shadow, ShadowBackend)
        with self.assertRaises(PolicyBackendError):
            build_policy_backend(policy_dir, "quantum")

    def test_decisions_agree_helper(self) -> None:
        a = Decision(effect=EFFECT_ALLOW, reasons=("x", "x"), matched=("m",))
        b = Decision(effect=EFFECT_ALLOW, reasons=("x",), matched=("m",))
        self.assertTrue(decisions_agree(a, b))
        c = Decision(effect=EFFECT_DENY, reasons=("x",), matched=("m",))
        self.assertFalse(decisions_agree(a, c))


class RegoStructureTests(unittest.TestCase):
    """Pins the evaluator file without needing the binary."""

    def setUp(self) -> None:
        with open(os.path.join(REGO_DIR, "foundry.rego"), encoding="utf-8") as fh:
            self.rego = fh.read()

    def test_package_and_entry_point(self) -> None:
        self.assertIn("package foundry", self.rego)
        self.assertIn("decision := out if", self.rego)

    def test_full_condition_vocabulary_is_mirrored(self) -> None:
        from factory.runner.policy import CONDITION_KEYS
        for key in sorted(CONDITION_KEYS):
            self.assertIn(f'key == "{key}"', self.rego, key)

    def test_deny_by_default_reason_is_identical(self) -> None:
        self.assertIn("deny by default — R-016", self.rego)
        self.assertIn("policy %s denied", self.rego)

    def test_rank_map_matches_policy_engine(self) -> None:
        self.assertIn('RANK := {"deny": 0, "escalate": 1, "allow": 2}', self.rego)


class FailClosedIntegrationTests(WiringHarness):
    """The backend contract inside a real tick."""

    def _policy_dir(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        dest = os.path.join(tmp, "policy")
        shutil.copytree(SHIPPED_POLICY_DIR, dest)
        return dest

    def test_missing_opa_binary_denies_the_run_and_says_why(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, policy_dir=self._policy_dir(), policy_backend="opa",
            opa_binary="definitely-not-opa")
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [], "a fail-closed PDP must never push")
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        # the FIRST policy question is admission — that is where a dead PDP
        # stops the run, and the ledger names the failure
        refused = [e for e in entries if e.get("kind") == "admission"
                   and e.get("outcome") == "refused"]
        self.assertTrue(refused, entries)
        reason = refused[0].get("payload", {}).get("reason", "")
        self.assertIn("failed closed", reason)
        self.assertIn("not on PATH", reason)

    def test_shadow_backend_never_breaks_a_run_but_records_drift(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        # every shadow call fails (no binary) -> disagreements everywhere,
        # JSON decisions stand -> the run completes normally
        runner, git, _ = self.make_runner(
            forge, policy_dir=self._policy_dir(), policy_backend="shadow",
            opa_binary="definitely-not-opa")
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertEqual(len(git.pushes), 1)
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        disagreements = [e for e in entries if e.get("kind") == "policy"
                         and e.get("outcome") == "disagreement"]
        self.assertTrue(disagreements, "shadow drift must be evidence")
        payload = disagreements[0].get("payload", {})
        self.assertEqual(payload.get("backend"), "shadow")
        # the dead PDP fails closed (deny), the JSON engine allowed: that IS
        # the disagreement — json stands, the drift is on the record
        self.assertEqual(payload.get("json_effect"), "allow")
        self.assertEqual(payload.get("opa_effect"), "deny")

    def test_real_opa_shadow_period_is_clean(self) -> None:
        if OPA_BINARY is None:
            self.skipTest("no opa binary ($FOUNDRY_OPA/PATH) — G4b runs this "
                          "on the policy host; plumbing is covered above")
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, policy_dir=self._policy_dir(), policy_backend="shadow",
            opa_binary=OPA_BINARY)
        self.assertEqual(runner.tick(), LABEL_DONE)
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        disagreements = [e for e in entries if e.get("outcome") == "disagreement"]
        self.assertEqual(disagreements, [],
                         "a clean policy set must produce zero disagreements")


class EquivalenceHarnessTests(unittest.TestCase):
    """JSON engine vs real OPA on the shipped + full-vocabulary policies."""

    @classmethod
    def setUpClass(cls) -> None:
        if OPA_BINARY is None:
            raise unittest.SkipTest(
                "no opa binary ($FOUNDRY_OPA/PATH) — the equivalence harness "
                "is a G4b proof on the policy host; every other test in this "
                "file covers the plumbing offline")
        cls.tmp = tempfile.mkdtemp()
        cls.policy_dir = os.path.join(cls.tmp, "policy")
        shutil.copytree(SHIPPED_POLICY_DIR, cls.policy_dir)
        # a fixture policy exercising the WHOLE condition vocabulary, both
        # string and list glob shapes, in both engines
        with open(os.path.join(cls.policy_dir, "vocabulary.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"policies": [
                {"id": "vocab.owner-admit", "action": "admit",
                 "effect": "allow",
                 "when": {"author_is_owner": True}, "reasons": ["owner may admit"]},
                {"id": "vocab.stranger-admit", "action": "admit",
                 "effect": "deny",
                 "when": {"author_is_not_owner": True}, "reasons": ["stranger"]},
                {"id": "vocab.sections", "action": "admit", "effect": "escalate",
                 "when": {"body_has_sections": ["## Acceptance criteria"]},
                 "reasons": ["has sections"], "obligations": ["read them"]},
                {"id": "vocab.push-plain-str", "action": "push",
                 "effect": "deny",
                 "when": {"paths_match": "SECRET.md"}, "reasons": ["secret file"]},
                {"id": "vocab.push-clean-list", "action": "push",
                 "effect": "allow",
                 "when": {"no_paths_match": ["SECRET.md", "LICENSE"]},
                 "reasons": ["clean"]},
                {"id": "vocab.stage-prefix", "action": "stage",
                 "effect": "escalate",
                 "when": {"stage_prefix": "fix_round"},
                 "reasons": ["capped round"], "obligations": ["count rounds"]},
                {"id": "vocab.tool-bash", "action": "tool_call",
                 "effect": "escalate",
                 "when": {"tool_is": "Bash", "tool_args_match": ["*sudo*", "rm *"]},
                 "reasons": ["dangerous bash"], "obligations": ["justify"]},
            ]}, fh)
        cls.json_engine = PolicyEngine(cls.policy_dir)
        cls.opa_backend = OpaBackend(cls.policy_dir, opa_binary=OPA_BINARY,
                                     rego_dir=REGO_DIR)

    @classmethod
    def tearDownClass(cls) -> None:
        if OPA_BINARY is not None and hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    BODY_OK = ("## What\nx\n## Acceptance criteria\n- [ ] a\n"
               "## Must not break\n- b\n")

    def _cases(self):
        cases = []
        # admission shapes (incl. the vocabulary fixture rules)
        for body in (self.BODY_OK, "## What\nnothing here\n", "", None, 42,
                     "## ACCEPTANCE CRITERIA\nupper case still counts\n"
                     "## must not break\nlower case too\n"):
            for author in ("owner", "stranger"):
                cases.append(("admit", {"author": author, "owner": "owner",
                                        "body": body}))
        # stage names
        for stage in ("wisdom", "build", "fix_round", "fix_round_2",
                      "fix_roundX", "deploy-to-prod", "", None, 42):
            cases.append(("stage", {"stage": stage, "author": "owner",
                                    "owner": "owner", "body": self.BODY_OK}))
        # push paths — every shipped glob shape
        for files in (["pulse/digest.py"], ["pulse/auth.py"], ["pulse/store.py"],
                      ["factory/runner/agent.py"], ["factory/x/y.py"],
                      [".github/workflows/ci.yml"], ["deploy/a/b.json"],
                      ["LICENSE"], ["SECURITY.md"], ["SECRET.md"],
                      ["LICENSE", "SECRET.md"], ["pulse/digest.py", "LICENSE"],
                      [], "not-a-list", None):
            cases.append(("push", {"changed_files": files, "stage": "push"}))
        # tool contexts — the deny shapes plus benign neighbours
        for args in ({"command": "ls -la"}, {"command": "git push origin main"},
                     {"command": "git push"}, {"command": "gh pr merge 3 --squash"},
                     {"command": "gh api repos/x/y"}, {"command": "rm -rf /"},
                     {"command": "echo hi && rm -rf /tmp/x"},
                     {"command": "sudo reboot"}, {"command": "GIT PUSH upper"},
                     {"command": "ls", "nested": {"b": 1, "a": [2, 3]}},
                     None):
            for tool in ("Bash", "Read"):
                cases.append(("tool_call", {"tool_name": tool, "tool_args": args}))
            cases.append(("tool_call", {"tool_name": "Bash"}))  # no args key
        # merge is always denied; unknown actions default-deny
        cases.append(("merge_pr", {}))
        cases.append(("merge_pr", {"changed_files": ["LICENSE"]}))
        cases.append(("frobnicate", {}))
        cases.append(("stage", {}))
        return cases

    def test_every_case_agrees_between_the_two_engines(self) -> None:
        checked = 0
        for action, context in self._cases():
            with self.subTest(action=action, context=str(context)[:80]):
                expected = self.json_engine.evaluate(action, context)
                actual = self.opa_backend.evaluate(action, context)
                self.assertTrue(
                    decisions_agree(expected, actual),
                    f"json={expected.as_dict()}\nopa ={actual.as_dict()}")
                self.assertEqual(expected.effect, actual.effect)
                checked += 1
        self.assertGreaterEqual(checked, 70, "the matrix must stay a matrix")

    def test_default_deny_reason_is_byte_identical(self) -> None:
        expected = self.json_engine.evaluate("frobnicate", {})
        actual = self.opa_backend.evaluate("frobnicate", {})
        self.assertEqual(expected.reasons, actual.reasons)


if __name__ == "__main__":
    unittest.main()
