"""The OPA policy backend (R-021, plan G2a) — the swap point policy.py was built for.

OpenJCockpit runs a real PDP: every workflow start and tool call is decided by
OPA/Rego, and its control tower fails closed without one. Foundry has no OPA
deployment (and must not grow one — a daemon is a service, services are
out of scope), so the PDP here is the `opa` **CLI**: one static binary,
`opa eval -d factory/runner/rego -f json --input <doc> data.foundry.decision`,
no network, no daemon, no server. The same `Decision` dataclass comes out the
other side; runner code never branches on the backend.

Three backends, one contract (profile key `policy_backend`):

* ``json``   — the stdlib evaluator in policy.py (default; today's behaviour).
* ``opa``    — the Rego evaluator in rego/foundry.rego decides. **Fail closed
  everywhere**: a missing binary, a crash, a timeout, or an unparseable
  answer is a deny with the failure named in the reasons — the PDP must
  answer or the answer is no (the AGG-fork pattern, minus OTel until N3).
* ``shadow`` — both engines evaluate; the JSON decision is authoritative and
  returned; every disagreement lands in ``pending`` for the runner to drain
  into journal + ledger (``policy/disagreement``). The migration path: cut
  over to ``opa`` only after a shadow period with zero disagreements (G4b).

Rules are NOT hand-translated into Rego. The JSON policy files stay the
single source of truth: this module serialises the validated ``PolicyEngine``
rules into the OPA input document, and the Rego evaluator implements the
decision logic. The two engines can therefore only disagree on logic — which
is exactly what the equivalence harness (test_policy_opa.py) and shadow mode
police. Hand translation would duplicate every policy in two languages and
create drift at birth.

Stdlib only. The `run` callable is injectable so the whole backend is
unit-testable without the binary; equivalence against a real `opa` runs
where one is installed and skips (loudly, by name) where one is not.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile

from .policy import (
    EFFECT_ALLOW,
    EFFECT_DENY,
    EFFECT_ESCALATE,
    Decision,
    PolicyEngine,
    serialize_tool_args,
)

#: Where the Rego evaluator lives, relative to this package.
REGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rego")

#: A cold `opa eval` is ~100 ms; 15 s is generous and still bounded — a hung
#: PDP fails closed at the next stage checkpoint, never blocks a run forever.
OPA_TIMEOUT_SEC = 15

_VALID_EFFECTS = (EFFECT_ALLOW, EFFECT_ESCALATE, EFFECT_DENY)


class PolicyBackendError(ValueError):
    """Backend misconfiguration that must fail at construction, not at eval."""


def _fail_closed(action: str, why: str) -> Decision:
    """The R-021 contract: the PDP must answer, or the answer is no."""
    return Decision(
        effect=EFFECT_DENY,
        reasons=(f"policy decision for '{action}' failed closed: {why} "
                 f"(R-021: the PDP must answer or the answer is no)",),
        obligations=(),
        matched=(),
    )


class OpaBackend:
    """Decide via the `opa` CLI. Never raises from evaluate(); fails closed."""

    def __init__(self, policy_dir: str, opa_binary: str = "opa",
                 run=subprocess.run, rego_dir: str = REGO_DIR) -> None:
        if not os.path.isdir(rego_dir):
            raise PolicyBackendError(
                f"OPA backend: Rego policy dir {rego_dir!r} not found")
        # The JSON engine still loads the rules (and validates them loud at
        # construction — a malformed policy file is a PolicyError here too).
        self.engine = PolicyEngine(policy_dir)
        self.opa_binary = opa_binary
        self.rego_dir = rego_dir
        self.run = run

    # ------------------------------------------------------------------
    def evaluate(self, action: str, context: dict | None = None) -> Decision:
        context = dict(context or {})
        # Mirror policy.py exactly: tool_args absent-or-null -> the
        # tool_args_match condition is false. The serialisation is shared
        # (serialize_tool_args), so both engines match the same string.
        if context.get("tool_args") is not None:
            context["tool_args_json"] = serialize_tool_args(context["tool_args"])
        document = {
            "action": action,
            "context": context,
            "rules": [{"id": r.id, "action": r.action, "effect": r.effect,
                       "when": r.when, "reasons": list(r.reasons),
                       "obligations": list(r.obligations)}
                      for r in self.engine.rules],
        }
        value, failure = self._eval(action, document)
        if failure is not None:
            return _fail_closed(action, failure)
        return _decision_from(value, action)

    # ------------------------------------------------------------------
    def _eval(self, action: str, document: dict) -> tuple[object, str | None]:
        """Run `opa eval`; return (value, None) or (None, why-failed)."""
        fd, path = tempfile.mkstemp(prefix="foundry-opa-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(document, fh)
            cmd = [self.opa_binary, "eval", "-d", self.rego_dir,
                   "-f", "json", "--input", path, "data.foundry.decision"]
            try:
                proc = self.run(cmd, capture_output=True, text=True,
                                timeout=OPA_TIMEOUT_SEC)
            except FileNotFoundError:
                return None, (f"the OPA binary {self.opa_binary!r} is not "
                              f"on PATH (install `opa` or set policy_backend=json)")
            except subprocess.TimeoutExpired:
                return None, f"`opa eval` timed out after {OPA_TIMEOUT_SEC}s"
            except OSError as exc:
                return None, f"`opa eval` could not run: {exc!r}"
            if proc.returncode != 0:
                return None, (f"`opa eval` exited {proc.returncode}: "
                              f"{(proc.stderr or '').strip()[:200]}")
            try:
                out = json.loads(proc.stdout)
            except (json.JSONDecodeError, ValueError, TypeError):
                return None, "`opa eval` returned unparseable output"
            if not isinstance(out, dict):
                return None, "`opa eval` output is not a JSON object"
            errors = out.get("errors")
            if errors:
                first = errors[0] if isinstance(errors, list) else errors
                message = first.get("message") if isinstance(first, dict) else first
                return None, f"OPA reported an error: {message}"
            try:
                value = out["result"][0]["expressions"][0]["value"]
            except (KeyError, IndexError, TypeError):
                return None, "`opa eval` output has no decision value"
            return value, None
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass


def _decision_from(value: object, action: str) -> Decision:
    """Parse the Rego decision object into a Decision; garbage fails closed."""
    if not isinstance(value, dict):
        return _fail_closed(action, f"OPA returned a non-object decision: {value!r:.80}")
    effect = value.get("effect")
    if effect not in _VALID_EFFECTS:
        return _fail_closed(action, f"OPA returned an unknown effect {effect!r}")
    reasons, obligations, matched = [], [], []
    for key, sink in (("reasons", reasons), ("obligations", obligations),
                      ("matched", matched)):
        if key not in value:
            return _fail_closed(action, f"OPA decision is missing '{key}'")
        raw = value[key]
        if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
            return _fail_closed(action, f"OPA returned a malformed '{key}'")
        sink.extend(raw)
    return Decision(effect=effect, reasons=tuple(reasons),
                    obligations=tuple(obligations), matched=tuple(matched))


def decisions_agree(left: Decision, right: Decision) -> bool:
    """Semantic equality: same effect, same reason/obligation/matched SETS.

    Order and duplicates are not decisions — the runners join reasons and
    obligations for humans, and both engines preserve their own natural
    order. Comparing sets is what makes shadow mode a drift detector rather
    than a noise generator.
    """
    return (left.effect == right.effect
            and sorted(set(left.reasons)) == sorted(set(right.reasons))
            and sorted(set(left.obligations)) == sorted(set(right.obligations))
            and sorted(set(left.matched)) == sorted(set(right.matched)))


class ShadowBackend:
    """JSON decides, OPA is asked too, disagreements are evidence.

    ``pending`` collects disagreement records (action, both decisions, or the
    shadow failure); the runner drains them into journal + ledger as
    ``policy/disagreement`` events. The shadow engine can never break a run:
    any exception from it is recorded, never raised.
    """

    def __init__(self, primary: PolicyEngine, shadow: OpaBackend,
                 on_disagreement=None) -> None:
        self.primary = primary
        self.shadow = shadow
        self.on_disagreement = on_disagreement
        self.pending: list[dict] = []

    def evaluate(self, action: str, context: dict | None = None) -> Decision:
        decision = self.primary.evaluate(action, context)
        context = dict(context or {})
        try:
            shadowed = self.shadow.evaluate(action, context)
            shadow_error = None
        except Exception as exc:  # the shadow must never break a run
            shadowed, shadow_error = None, f"{type(exc).__name__}: {exc}"
        if shadow_error is not None or not decisions_agree(decision, shadowed):
            record = {
                "action": action,
                "context": context,
                "json": decision.as_dict(),
                "opa": shadowed.as_dict() if shadowed is not None else None,
                "opa_error": shadow_error,
            }
            self.pending.append(record)
            if self.on_disagreement is not None:
                try:
                    self.on_disagreement(record)
                except Exception:  # a broken sink must not break decisions
                    pass
        return decision

    def drain(self) -> list[dict]:
        """Pop every pending disagreement (the runner's ledger sink)."""
        pending, self.pending = self.pending, []
        return pending


def build_policy_backend(policy_dir: str, backend: str = "json",
                         opa_binary: str = "opa",
                         on_disagreement=None):
    """The factory the runner calls: one policy_dir in, one engine out.

    Every backend answers ``evaluate(action, context) -> Decision``; runner
    code does not branch on which one it got.
    """
    if backend == "json":
        return PolicyEngine(policy_dir)
    if backend == "opa":
        return OpaBackend(policy_dir, opa_binary=opa_binary)
    if backend == "shadow":
        return ShadowBackend(PolicyEngine(policy_dir),
                             OpaBackend(policy_dir, opa_binary=opa_binary),
                             on_disagreement=on_disagreement)
    raise PolicyBackendError(
        f"unknown policy_backend {backend!r} (known: json, opa, shadow)")
