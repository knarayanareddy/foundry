"""Policy engine (§6 / R-016) — decisions as data, evaluated deny-by-default.

OpenJCockpit evaluates every workflow start and tool call with OPA (Rego), and
its dashboard authorizes every route by role with `anyRequest().denyAll()` —
an unmapped action is refused, including a newly added endpoint. Foundry is
stdlib Python with no Rego host, so this is the same pattern without the
runtime: policies are JSON files under `factory/policy/`, the engine evaluates
a context against them, and the result is a `Decision` — `allow`, `deny`, or
`escalate` (allow-with-obligations) — with reasons and obligations attached.

The contract, in the order it matters:

1. **Deny by default.** A context with no matching rule is a deny whose reason
   says so. An unmapped action fails closed exactly like an unmapped API route.
2. **Most restrictive wins.** If any matching rule denies, the decision denies;
   else if any escalates, it escalates; obligations from all matches are unioned.
3. **Fail loud at load.** A malformed policy file, an unknown effect, or an
   unknown condition key raises `PolicyError` when the engine is constructed —
   never a silent skip that weakens a rule nobody noticed was gone.
4. **The condition vocabulary is small and closed.** Eight keys, validated at
   load; adding a ninth means editing this module (a guarded path), which is
   the point — policy grows through review, not through a typo'd key that
   silently matches nothing.

What this is NOT: an OPA deployment. The Rego mapping is deliberate and named
(`docs/factory/platform-transform.md` §6): `when` conditions correspond to Rego
expressions, `evaluate` to `data.foundry.workflow.decision`, and swapping in a
real OPA host later is a backend change behind the same `Decision` shape.
Claiming more than the JSON evaluator delivers is the "tier claimed but not
built" failure mode governance §2b exists to prevent.

Stdlib only. No forge, no git, no network.
"""
from __future__ import annotations

import glob
import json
import os
from dataclasses import dataclass, field
from fnmatch import fnmatch

#: Decision effects, most restrictive first.
EFFECT_ALLOW = "allow"
EFFECT_ESCALATE = "escalate"
EFFECT_DENY = "deny"
_EFFECT_RANK = {EFFECT_DENY: 0, EFFECT_ESCALATE: 1, EFFECT_ALLOW: 2}

#: The closed condition vocabulary (validated at load; see module docstring).
CONDITION_KEYS = frozenset({
    "author_is_owner",        # context: author, owner
    "author_is_not_owner",    # context: author, owner
    "body_has_sections",      # context: body; list[str]; ALL present (ci)
    "body_missing_sections",  # context: body; list[str]; ANY missing
    "paths_match",            # context: changed_files; list[str] globs; ANY match
    "no_paths_match",         # context: changed_files; list[str] globs; NONE match
    "stage_is",               # context: stage; exact string
    "stage_prefix",           # context: stage; startswith string
    # R-019-era tool-call PEP (plan G1d/G2c): the streaming guard observes
    # every agent tool_use event and asks the engine about it.
    "tool_is",                # context: tool_name; exact string
    "tool_args_match",        # context: tool_args; fnmatch over JSON-serialized args
})

#: Actions the engine knows how to be asked about. Unknown actions still work
#: (deny-by-default answers them), but policies SHOULD only use these.
KNOWN_ACTIONS = ("admit", "stage", "push", "merge_pr", "tool_call")

DEFAULT_POLICY_DIR = os.path.join("factory", "policy")


class PolicyError(ValueError):
    """Malformed policy content — loud at load, never a silent skip."""


@dataclass(frozen=True)
class Decision:
    effect: str
    reasons: tuple[str, ...] = ()
    obligations: tuple[str, ...] = ()
    matched: tuple[str, ...] = ()  # ids of the rules that produced this

    @property
    def allowed(self) -> bool:
        return self.effect == EFFECT_ALLOW

    def as_dict(self) -> dict:
        return {"effect": self.effect, "reasons": list(self.reasons),
                "obligations": list(self.obligations), "matched": list(self.matched)}


@dataclass(frozen=True)
class Rule:
    id: str
    action: str
    effect: str
    when: dict = field(default_factory=dict)
    reasons: tuple[str, ...] = ()
    obligations: tuple[str, ...] = ()

    def matches(self, context: dict) -> bool:
        """All conditions must hold; a missing context key makes its
        condition FALSE (an unverifiable condition never matches — deny-by-
        default also applies to sloppy callers)."""
        for key, expected in self.when.items():
            if not _condition_holds(key, expected, context):
                return False
        return True


def serialize_tool_args(args) -> str:
    """The canonical serialisation `tool_args_match` matches against.

    Shared with the OPA backend (policy_opa.py) on purpose: both engines
    must match the SAME string, or shadow mode would disagree forever on
    serialisation alone. sort_keys makes it deterministic; default=str keeps
    non-serialisable objects from breaking the decision; the repr fallback
    mirrors a pathological args object that fails both.
    """
    try:
        return json.dumps(args, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(args)


def _glob_list(expected) -> list:
    """Normalise a glob-shaped `when` value to a list of patterns.

    A bare string is ONE pattern, never an iterable of its characters —
    `for g in "*git push*"` would otherwise yield `*`, `g`, `i`, ... and
    `fnmatch(anything, "*")` matches, silently turning every rule with a
    string pattern into a match-all (found by the G2a equivalence work;
    pinned in test_policy.py). Lists pass through unchanged.
    """
    if isinstance(expected, str):
        return [expected]
    if isinstance(expected, list):
        return expected
    return []


def _condition_holds(key: str, expected, context: dict) -> bool:
    if key == "author_is_owner":
        author = context.get("author")
        owner = context.get("owner")
        return bool(expected) and author is not None and owner is not None \
            and str(author).strip() == str(owner).strip()
    if key == "author_is_not_owner":
        author = context.get("author")
        owner = context.get("owner")
        return bool(expected) and author is not None and owner is not None \
            and str(author).strip() != str(owner).strip()
    if key == "body_has_sections":
        body = context.get("body")
        if not isinstance(body, str):
            return False
        lowered = body.lower()
        return all(str(s).lower() in lowered for s in _glob_list(expected))
    if key == "body_missing_sections":
        body = context.get("body")
        if not isinstance(body, str):
            return False
        lowered = body.lower()
        return any(str(s).lower() not in lowered for s in _glob_list(expected))
    if key in ("paths_match", "no_paths_match"):
        files = context.get("changed_files")
        if not isinstance(files, list):
            return False
        globs = _glob_list(expected)
        hit = any(fnmatch(str(f), str(g)) for f in files for g in globs)
        return hit if key == "paths_match" else not hit
    if key == "stage_is":
        stage = context.get("stage")
        return stage is not None and str(stage) == str(expected)
    if key == "stage_prefix":
        stage = context.get("stage")
        return stage is not None and str(stage).startswith(str(expected))
    if key == "tool_is":
        tool = context.get("tool_name")
        return tool is not None and str(tool) == str(expected)
    if key == "tool_args_match":
        args = context.get("tool_args")
        if args is None:
            return False
        serialized = serialize_tool_args(args)
        return any(fnmatch(serialized, str(g)) for g in _glob_list(expected))
    raise PolicyError(f"unknown condition key {key!r}")  # defensive; load validates


class PolicyEngine:
    """Loads `factory/policy/*.json` and evaluates decisions against them."""

    def __init__(self, policy_dir: str = DEFAULT_POLICY_DIR) -> None:
        self.policy_dir = policy_dir
        self.rules: list[Rule] = []
        self.defaults_cache: dict[str, dict] = {}
        self._load()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        if not os.path.isdir(self.policy_dir):
            raise PolicyError(f"policy directory {self.policy_dir!r} does not exist")
        files = sorted(glob.glob(os.path.join(self.policy_dir, "*.json")))
        if not files:
            raise PolicyError(f"no policy files in {self.policy_dir!r} — an empty "
                              f"policy set is a configuration error, not a factory")
        for path in files:
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except OSError as exc:
                raise PolicyError(f"cannot read policy {path}: {exc!r}") from exc
            except json.JSONDecodeError as exc:
                raise PolicyError(f"policy {path} is not valid JSON: {exc}") from exc
            if not isinstance(data, dict):
                raise PolicyError(f"policy {path}: must be a JSON object")
            if "policies" in data:
                entries = data["policies"]
                if not isinstance(entries, list):
                    raise PolicyError(f"policy {path}: 'policies' must be a list")
                for entry in entries:
                    self.rules.append(self._rule_from(path, entry))
            else:
                # A defaults file (e.g. budget.json): configuration, not rules.
                # Loaded here so a malformed defaults file also fails loud.
                self.defaults_cache[os.path.splitext(os.path.basename(path))[0]] = data

    @staticmethod
    def _rule_from(path: str, entry) -> Rule:
        if not isinstance(entry, dict):
            raise PolicyError(f"policy {path}: each entry must be an object")
        unknown = set(entry) - {"id", "action", "effect", "when", "reasons", "obligations"}
        if unknown:
            raise PolicyError(f"policy {path}: unknown rule keys {sorted(unknown)}")
        for key in ("id", "action", "effect"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise PolicyError(f"policy {path}: rule needs a non-empty '{key}'")
        effect = entry["effect"]
        if effect not in _EFFECT_RANK:
            raise PolicyError(f"policy {path} rule {entry['id']!r}: unknown effect "
                              f"{effect!r} (known: allow, escalate, deny)")
        when = entry.get("when", {})
        if not isinstance(when, dict):
            raise PolicyError(f"policy {path} rule {entry['id']!r}: 'when' must be an object")
        for key in when:
            if key not in CONDITION_KEYS:
                raise PolicyError(f"policy {path} rule {entry['id']!r}: unknown condition "
                                  f"key {key!r} (vocabulary: {sorted(CONDITION_KEYS)})")
        reasons = entry.get("reasons", [])
        obligations = entry.get("obligations", [])
        for name, value in (("reasons", reasons), ("obligations", obligations)):
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                raise PolicyError(f"policy {path} rule {entry['id']!r}: '{name}' "
                                  f"must be a list of strings")
        return Rule(id=entry["id"], action=entry["action"], effect=effect,
                    when=dict(when), reasons=tuple(reasons),
                    obligations=tuple(obligations))

    # ------------------------------------------------------------------
    def evaluate(self, action: str, context: dict | None = None) -> Decision:
        """The decision for `action` under `context`; deny by default."""
        context = context or {}
        matched = [r for r in self.rules if r.action == action and r.matches(context)]
        if not matched:
            return Decision(
                effect=EFFECT_DENY,
                reasons=(f"no policy allows '{action}' with the given context "
                         f"(deny by default — R-016)",),
                matched=(),
            )
        best = min(_EFFECT_RANK[r.effect] for r in matched)
        effect = {v: k for k, v in _EFFECT_RANK.items()}[best]
        reasons: list[str] = []
        obligations: list[str] = []
        for r in matched:
            for text in r.reasons:
                if text not in reasons:
                    reasons.append(text)
            for text in r.obligations:
                if text not in obligations:
                    obligations.append(text)
        if effect == EFFECT_DENY and not reasons:
            reasons.append(f"policy {action} denied")
        return Decision(effect=effect, reasons=tuple(reasons),
                        obligations=tuple(obligations),
                        matched=tuple(r.id for r in matched))

    def defaults(self, name: str) -> dict:
        """Non-decision defaults from `<policy_dir>/<name>.json` (e.g. budget)."""
        if name in self.defaults_cache:
            return self.defaults_cache[name]
        path = os.path.join(self.policy_dir, f"{name}.json")
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            raise PolicyError(f"defaults {path}: must be a JSON object")
        self.defaults_cache[name] = data
        return data
