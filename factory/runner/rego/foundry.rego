package foundry

# foundry.rego — the generic decision evaluator for the OPA backend (R-021,
# plan G2a). This is the swap point policy.py was built for: the SAME rules,
# the SAME closed condition vocabulary, the SAME deny-by-default contract,
# and the SAME Decision shape out the other side.
#
# Design note (deviation from the plan sketch, deliberate): the plan named
# hand-translated per-action files (admission/stages/paths/tools.rego).
# Hand translation duplicates every policy in two languages and creates
# drift at birth — the exact failure shadow mode exists to catch. Instead,
# the JSON policy files remain the single source of truth and
# factory/runner/policy_opa.py feeds the validated rules to this evaluator
# per call (`opa eval -d factory/runner/rego --input <doc>`). The two
# engines can then only disagree on decision LOGIC, which the equivalence
# harness (factory/runner/test/test_policy_opa.py) and shadow mode police.
#
# Input document:
#   {"action": str,
#    "context": {...},          # the action's context; the backend adds
#                               # "tool_args_json" (the backend serialises
#                               # tool_args EXACTLY like policy.py does)
#    "rules": [                 # PolicyEngine's validated rules, serialised
#       {"id": str, "action": str, "effect": "allow"|"escalate"|"deny",
#        "when": {cond-key: expected}, "reasons": [str], "obligations": [str]}
#    ]}
#
# Mirrors PolicyEngine.evaluate exactly:
#   1. matched = rules whose action equals AND whose `when` conditions ALL hold
#      (a missing context key makes its condition false — deny-by-default also
#      applies to sloppy callers);
#   2. no match -> deny with the standard "no policy allows" reason;
#   3. most restrictive effect wins (deny > escalate > allow);
#   4. reasons/obligations are unioned across ALL matched rules (the Python
#      backend normalises order/dupes before comparing or consuming);
#   5. deny with no reasons across matches -> "policy <action> denied";
#   6. matched = the ids of ALL matched rules, not only the winning effect.

decision := out if {
    matched := [r | some r in input.rules; r.action == input.action; when_holds(r.when, input.context)]
    out := decide(input.action, matched)
}

# --- decision assembly (mirrors PolicyEngine.evaluate) -------------------

decide(action, matched) := out if {
    count(matched) > 0
    ranked := [RANK[r.effect] | some r in matched]
    effect := EFFECT_BY_RANK[min(ranked)]
    reasons := [msg | some r in matched; some msg in r.reasons]
    obligations := [obl | some r in matched; some obl in r.obligations]
    out := {"effect": effect,
            "reasons": final_reasons(action, effect, reasons),
            "obligations": obligations,
            "matched": [r.id | some r in matched]}
}

decide(action, matched) := out if {
    count(matched) == 0
    out := {"effect": "deny",
            "reasons": [sprintf("no policy allows '%s' with the given context (deny by default — R-016)", [action])],
            "obligations": [],
            "matched": []}
}

# A deny decision always carries at least one reason (policy.py appends
# "policy <action> denied" when every matched deny rule had none).
final_reasons(action, effect, reasons) := reasons if effect != "deny"
final_reasons(action, effect, reasons) := reasons if {
    effect == "deny"
    count(reasons) > 0
}
final_reasons(action, effect, reasons) := [sprintf("policy %s denied", [action])] if {
    effect == "deny"
    count(reasons) == 0
}

RANK := {"deny": 0, "escalate": 1, "allow": 2}
EFFECT_BY_RANK := {0: "deny", 1: "escalate", 2: "allow"}

#: Whitespace str.strip() removes on CPython (space, tab, LF, CR, FF, VT).
WS := " \t\n\r\f"

# --- condition vocabulary (mirrors policy.py CONDITION_KEYS, closed) -----

when_holds(when, ctx) if {
    every k in object.keys(when) { cond_holds(k, when[k], ctx) }
}

# author_is_owner / author_is_not_owner — `expected` is a boolean in policy
# data; a bare guard reproduces Python's bool(expected) for true/false.
cond_holds(key, expected, ctx) if {
    key == "author_is_owner"
    expected
    ctx.author != null
    ctx.owner != null
    trim(sprintf("%v", [ctx.author]), WS) == trim(sprintf("%v", [ctx.owner]), WS)
}

cond_holds(key, expected, ctx) if {
    key == "author_is_not_owner"
    expected
    ctx.author != null
    ctx.owner != null
    trim(sprintf("%v", [ctx.author]), WS) != trim(sprintf("%v", [ctx.owner]), WS)
}

# body_has_sections / body_missing_sections — case-insensitive substring
# checks; a non-string body makes BOTH conditions false (policy.py returns
# False before inspecting the sections).
cond_holds(key, expected, ctx) if {
    key == "body_has_sections"
    is_string(ctx.body)
    every s in glob_list(expected) { contains(lower(ctx.body), lower(sprintf("%v", [s]))) }
}

cond_holds(key, expected, ctx) if {
    key == "body_missing_sections"
    is_string(ctx.body)
    missing := [s | some s in glob_list(expected); not contains(lower(ctx.body), lower(sprintf("%v", [s])))]
    count(missing) > 0
}

# paths_match / no_paths_match — glob.match(pattern, null, name) reproduces
# Python fnmatch(name, pattern) for the shapes the vocabulary uses (verified
# against CPython fnmatch for every shipped pattern; a bare string is ONE
# pattern, never a character iterable — see policy.py _glob_list).
cond_holds(key, expected, ctx) if {
    key == "paths_match"
    is_array(ctx.changed_files)
    hits := [f | some f in ctx.changed_files; some g in glob_list(expected); glob.match(sprintf("%v", [g]), null, sprintf("%v", [f]))]
    count(hits) > 0
}

cond_holds(key, expected, ctx) if {
    key == "no_paths_match"
    is_array(ctx.changed_files)
    hits := [f | some f in ctx.changed_files; some g in glob_list(expected); glob.match(sprintf("%v", [g]), null, sprintf("%v", [f]))]
    count(hits) == 0
}

# stage_is / stage_prefix — to_string mirrors Python's str() coercion; a
# missing (undefined) stage fails the `!= null` guard, matching `is not None`.
cond_holds(key, expected, ctx) if {
    key == "stage_is"
    ctx.stage != null
    sprintf("%v", [ctx.stage]) == sprintf("%v", [expected])
}

cond_holds(key, expected, ctx) if {
    key == "stage_prefix"
    ctx.stage != null
    startswith(sprintf("%v", [ctx.stage]), sprintf("%v", [expected]))
}

# tool_is — same shape as stage_is over ctx.tool_name.
cond_holds(key, expected, ctx) if {
    key == "tool_is"
    ctx.tool_name != null
    sprintf("%v", [ctx.tool_name]) == sprintf("%v", [expected])
}

# tool_args_match — the backend pre-serialises ctx.tool_args with the exact
# policy.py call (json.dumps(sort_keys=True, default=str), repr fallback) and
# passes it as ctx.tool_args_json; tool_args absent-or-null makes the
# condition false, matching policy.py.
cond_holds(key, expected, ctx) if {
    key == "tool_args_match"
    is_string(ctx.tool_args_json)
    hits := [g | some g in glob_list(expected); glob.match(sprintf("%v", [g]), null, ctx.tool_args_json)]
    count(hits) > 0
}

# glob_list — string -> [string]; list -> itself; anything else -> [] (never
# a character iterable: `for c in "*x*"` would yield '*', 'x', ... and
# fnmatch(x, "*") matches everything).
glob_list(expected) := out if {
    is_string(expected)
    out := [expected]
}

glob_list(expected) := out if {
    is_array(expected)
    out := expected
}

glob_list(expected) := [] if {
    not is_string(expected)
    not is_array(expected)
}
