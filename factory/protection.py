#!/usr/bin/env python3
"""Apply and verify the `protect-main` ruleset (governance §5).

Why this exists as code rather than a click path in a doc: the ruleset is the
one control that still holds when the factory itself is compromised, and a
control nobody re-reads is a claim. `--check` asks the API "is `main` protected
right now, exactly as §5 says?" and fails loudly when it is not; `--apply`
creates or updates the ruleset and then re-reads it, so "applied" is observed,
not assumed.

Read-only in `--check` mode: it needs `gh` and nothing else. `--apply` needs a
token that can write repo rulesets (repo admin / fine-grained `Administration:
write`) — the App token this repo's automation uses does not have that, which is
the honest reason §5 is still open there.

Usage:
    python3 -m factory.protection --check    # exit 1 if main is unprotected
    python3 -m factory.protection --apply    # create/update, then verify
    python3 -m factory.protection --print    # the JSON body, for the UI
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

RULESET_NAME = "protect-main"

# The checks that must be green before `main` moves. These are GitHub *job*
# names, not workflow file names (`ci.yml` publishes `test`), and renaming a
# job without renaming it here would silently unprotect the branch — a unit
# test cross-checks both sides, so that rename fails the build instead.
REQUIRED_CHECKS = ("test", "scan-pr")

# Solo repo: GitHub forbids self-approval, so an approving-review requirement
# would make `main` unmovable. §5 keeps the PR requirement (a human merges) and
# leaves the review count at 0 until a second reviewer exists.
APPROVALS = 0


def desired_ruleset(approvals: int = APPROVALS) -> dict:
    """The ruleset body §5 describes, as data.

    `approvals` is the one value that legitimately differs between repos (0 on a
    solo repo, ≥1 once a second reviewer exists); it is not checked back, because
    a checklist has no business overruling that choice.
    """
    return {
        "name": RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        # Nobody bypasses, admins included: `bypass_actors` empty is the
        # ruleset spelling of "include administrators".
        "bypass_actors": [],
        "rules": [
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": approvals,
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_review_thread_resolution": False,
                    "allowed_merge_methods": ["merge", "squash", "rebase"],
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "do_not_enforce_on_create": False,
                    "required_status_checks": [{"context": c} for c in REQUIRED_CHECKS],
                },
            },
        ],
    }


def _rule(rules: list[dict], kind: str) -> dict | None:
    for rule in rules:
        if rule.get("type") == kind:
            return rule
    return None


def problems(rulesets: list[dict]) -> list[str]:
    """Every way `main` deviates from §5, in words an operator can act on.

    `rulesets` is what `GET /repos/{owner}/{repo}/rulesets` returns, but each
    entry must already be the *detail* form (with `rules`) — the list endpoint
    omits them, so the caller fetches each by id.
    """
    match = [r for r in rulesets if r.get("name") == RULESET_NAME]
    if not match:
        return [f"no ruleset named {RULESET_NAME!r} — `main` is unprotected: "
                "any push can rewrite history, and nothing requires CI"]
    found: list[str] = []
    # A second, conflicting ruleset would make the first one a false comfort.
    if len(match) > 1:
        found.append(f"{len(match)} rulesets named {RULESET_NAME!r}; exactly one is expected")
    rs = match[0]
    if rs.get("enforcement") != "active":
        found.append(f"ruleset enforcement is {rs.get('enforcement')!r}, not 'active' (it does nothing)")
    if rs.get("target") != "branch":
        found.append(f"ruleset target is {rs.get('target')!r}, not 'branch'")
    include = (((rs.get("conditions") or {}).get("ref_name") or {}).get("include") or [])
    if "~DEFAULT_BRANCH" not in include:
        found.append("ruleset does not target ~DEFAULT_BRANCH "
                     f"(include={include!r}) — it may not cover `main` at all")
    exclude = (((rs.get("conditions") or {}).get("ref_name") or {}).get("exclude") or [])
    if exclude:
        found.append(f"ruleset excludes refs ({exclude!r}) — an excluded branch is unprotected")
    if rs.get("bypass_actors"):
        actors = [f"{a.get('actor_type')}:{a.get('actor_id')}" for a in rs["bypass_actors"]]
        found.append(f"ruleset lets actors bypass it ({', '.join(actors)}) — §5 says nobody, "
                     "admins included")

    rules = rs.get("rules") or []
    for kind, why in (("deletion", "branch deletion is allowed"),
                      ("non_fast_forward", "force-push is allowed (history can be rewritten)")):
        if _rule(rules, kind) is None:
            found.append(f"missing rule {kind!r}: {why}")
    if _rule(rules, "pull_request") is None:
        found.append("missing rule 'pull_request': commits can reach `main` without a human merging")
    checks = _rule(rules, "required_status_checks")
    if checks is None:
        found.append("missing rule 'required_status_checks': a red CI would not block a merge")
    else:
        params = checks.get("parameters") or {}
        have = {c.get("context") for c in params.get("required_status_checks") or []}
        missing = [c for c in REQUIRED_CHECKS if c not in have]
        if missing:
            found.append(f"required checks {missing!r} are not enforced "
                         f"(enforced: {sorted(have)})")
        extra = sorted(have - set(REQUIRED_CHECKS))
        if extra:
            found.append(f"required checks include {extra!r}, which nothing publishes — "
                         "a required check that never reports blocks every merge")
    return found


def _gh(method: str, path: str, body: dict | None = None) -> object:
    """One `gh api` call. Kept tiny so tests can substitute it."""
    cmd = ["gh", "api", "-X", method, path]
    if body is not None:
        cmd += ["--input", "-"]
    proc = subprocess.run(cmd, input=json.dumps(body) if body is not None else None,
                          text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"gh api {method} {path} failed: {(proc.stderr or proc.stdout).strip()}")
    text = proc.stdout.strip()
    return json.loads(text) if text else None


def read_rulesets(api=_gh, repo: str | None = None) -> list[dict]:
    """Every ruleset, in detail form (the list endpoint omits `rules`)."""
    base = f"/repos/{repo}/rulesets" if repo else "/repos/{owner}/{repo}/rulesets"
    listed = api("GET", base) or []
    if not isinstance(listed, list):
        raise RuntimeError(f"unexpected rulesets payload: {listed!r}")
    return [listed_entry if "rules" in listed_entry
            else api("GET", f"{base}/{listed_entry['id']}") or listed_entry
            for listed_entry in listed]


def apply_ruleset(api=_gh, repo: str | None = None, approvals: int = APPROVALS) -> str:
    """Create the ruleset, or update it in place. Returns what was done."""
    base = f"/repos/{repo}/rulesets" if repo else "/repos/{owner}/{repo}/rulesets"
    body = desired_ruleset(approvals)
    existing = [r for r in read_rulesets(api=api, repo=repo) if r.get("name") == RULESET_NAME]
    if len(existing) > 1:
        ids = ", ".join(str(r.get("id")) for r in existing)
        raise RuntimeError(f"{len(existing)} rulesets named {RULESET_NAME!r} (ids {ids}); "
                           "delete the duplicates before applying, so the result is unambiguous")
    if existing:
        api("PUT", f"{base}/{existing[0]['id']}", body)
        return f"updated ruleset {RULESET_NAME!r} (id {existing[0]['id']})"
    created = api("POST", base, body) or {}
    return f"created ruleset {RULESET_NAME!r} (id {created.get('id')})"


def render_problems(items: list[str]) -> str:
    if not items:
        return f"protect-main: ok — `main` requires a PR, {len(REQUIRED_CHECKS)} green checks " \
               f"({', '.join(REQUIRED_CHECKS)}), no force-push, no deletion, no bypassers"
    lines = [f"protect-main: {len(items)} problem(s) — `main` is NOT protected as §5 requires:"]
    lines += [f"  - {p}" for p in items]
    lines.append("  fix: python3 -m factory.protection --apply")
    lines.append("  (needs a token that can write repo rulesets: repo admin, or a")
    lines.append("   fine-grained PAT with `Administration: write`. GITHUB_TOKEN and the")
    lines.append("   App token cannot — that is a scope fact, not a bug.)")
    return "\n".join(lines)


def main(argv: list[str] | None = None, api=_gh, out=print) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="report whether main is protected (exit 1 if not)")
    mode.add_argument("--apply", action="store_true",
                      help="create/update the ruleset, then verify by re-reading it")
    mode.add_argument("--print", dest="dump", action="store_true",
                      help="print the ruleset JSON (for applying it by hand)")
    parser.add_argument("--repo", default=None, metavar="OWNER/NAME",
                        help="repo to act on (default: the one `gh` is in)")
    parser.add_argument("--approvals", type=int, default=APPROVALS,
                        help=f"required approving reviews (default {APPROVALS} = solo repo)")
    args = parser.parse_args(argv)
    if args.dump:
        out(json.dumps(desired_ruleset(args.approvals), indent=2))
        return 0
    if args.apply:
        try:
            out(apply_ruleset(api=api, repo=args.repo, approvals=args.approvals))
        except RuntimeError as exc:
            out(f"protect-main: apply failed: {exc}")
            return 2
    try:
        found = problems(read_rulesets(api=api, repo=args.repo))
    except RuntimeError as exc:
        out(f"protect-main: cannot read rulesets: {exc}")
        return 2
    out(render_problems(found))
    return 0 if not found else 1




if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    sys.exit(main())
