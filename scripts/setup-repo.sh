#!/usr/bin/env bash
# One-shot Foundry repo setup: labels, branch ruleset, optional first tickets.
# Usage:
#   bash scripts/setup-repo.sh owner/repo [--issues] [--approvals N]
#
#   --issues        also create the starter tickets from tickets/*.md
#   --approvals N   required approving reviews on main (default: 1)
#
# Idempotent: safe to re-run. Requires an authenticated `gh` with admin on the
# repo (rulesets are an admin API). Without admin, the ruleset step prints the
# manual-click fallback and everything else still runs.
set -euo pipefail

usage() {
  echo "usage: $0 owner/repo [--issues] [--approvals N]"
}

if [ $# -lt 1 ]; then usage; exit 2; fi
REPO="$1"
shift
CREATE_ISSUES=""
APPROVALS=1
while [ $# -gt 0 ]; do
  case "$1" in
    --issues)    CREATE_ISSUES="--issues"; shift ;;
    --approvals) APPROVALS="${2:?--approvals needs a number}"; shift 2 ;;
    -h|--help)   usage; exit 0 ;;
    *) echo "unknown argument: $1"; usage; exit 2 ;;
  esac
done
case "$APPROVALS" in
  ''|*[!0-9]*) echo "--approvals must be a number, got '$APPROVALS'"; exit 2 ;;
esac

command -v gh >/dev/null 2>&1 || { echo "MISS gh CLI (install it, then: gh auth login)"; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "MISS gh not authenticated (run: gh auth login)"; exit 1; }
gh repo view "$REPO" >/dev/null 2>&1 || { echo "MISS cannot access repo $REPO"; exit 1; }

echo "==> labels"
mk_label() { # name color description
  gh label create "$1" --repo "$REPO" --color "$2" --description "$3" 2>/dev/null \
    || gh label edit "$1" --repo "$REPO" --color "$2" --description "$3" 2>/dev/null \
    || echo "warn: could not create/edit label $1"
}
mk_label ready-for-agent  0E8A16 "Owner-approved: the factory may work this ticket"
mk_label agent-working    FBCA04 "A runner has claimed this ticket"
mk_label agent-done       1D76DB "Quality gate met; evidence attached; a human merges"
mk_label agent-needs-help B60205 "Escalated: open questions, cap reached, or scope conflict"
mk_label agent-stuck      D93F0B "Swept: stale agent-working with no live runner lock"
mk_label "Qodo approved"  0E8A16 "Qodo Workflows: clean review outside guarded paths (docs/factory/approval-workflow.md)"

echo "==> branch ruleset (main): PR + ${APPROVALS} approval(s) + checks, no force-push/deletion"
if [ "$APPROVALS" -eq 0 ]; then
  echo "    note: --approvals 0 is solo-repo mode. GitHub forbids approving your own"
  echo "          PR, so a requirement of 1 with no second reviewer blocks every merge,"
  echo "          including the first one. A human still merges; raise this to 1 (or add"
  echo "          a bypass actor) once someone else can review."
fi
RULESETS_JSON=$(cat <<JSON
{
  "name": "protect-main",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["refs/heads/main"], "exclude": [] } },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    { "type": "required_linear_history" },
    { "type": "pull_request",
      "parameters": { "required_approving_review_count": ${APPROVALS}, "dismiss_stale_reviews": true } },
    { "type": "required_status_checks",
      "parameters": { "required_status_checks": [ { "context": "test" } ],
                      "do_not_enforce_on_create": false } }
  ]
}
JSON
)
ruleset_err=$(echo "$RULESETS_JSON" | gh api --method POST "repos/$REPO/rulesets" --input - 2>&1 >/dev/null) && {
  echo "    ruleset 'protect-main' created"
} || {
  echo "    ruleset creation failed: $(printf '%s' "$ruleset_err" | head -1)"
  case "$ruleset_err" in
    *"Resource not accessible by integration"*|*"403"*)
      echo "    -> this token has no admin on the repo, and rulesets are an admin-only API."
      echo "       Use a PAT with 'admin:repo' scope, or click it in the UI below." ;;
    *"already exists"*)
      echo "    -> a ruleset by that name already exists; review it in Settings -> Rulesets." ;;
  esac
  echo "    Manual fallback: repo Settings -> Rulesets -> New branch ruleset targeting main:"
  echo "      - Restrict deletions; Require a pull request before merging (${APPROVALS} approval(s),"
  echo "        dismiss stale reviews); Require branches to be up to date; Require status"
  echo "        checks to pass: 'test'; Block force pushes. See docs/factory/governance.md §5."
}

if [ "$CREATE_ISSUES" = "--issues" ]; then
  echo "==> tickets"
  shopt -s nullglob
  for f in tickets/*.md; do
    title=$(head -1 "$f" | sed 's/^#[[:space:]]*//')
    body=$(tail -n +2 "$f")
    if gh issue list --repo "$REPO" --search "in:title \"$title\"" --state all \
         --json title --jq ".[].title" 2>/dev/null | grep -Fqx "$title"; then
      echo "    skip (exists): $title"
    else
      url=$(echo "$body" | gh issue create --repo "$REPO" --title "$title" --body-file - 2>/dev/null) \
        && echo "    created: $url" || echo "    warn: could not create ticket from $f"
    fi
  done
  shopt -u nullglob
fi

echo "==> verifying (evidence, not assertions)"
missing=0
label_names=$(gh label list --repo "$REPO" --limit 100 --json name --jq '.[].name' 2>/dev/null || true)
for label in ready-for-agent agent-working agent-done agent-needs-help agent-stuck; do
  grep -Fxq "$label" <<<"$label_names" || { echo "    MISSING label: $label"; missing=1; }
done
[ "$missing" -eq 0 ] && echo "    labels: 5/5 present"

ruleset_names=$(gh api "repos/$REPO/rulesets" --jq '.[].name' 2>/dev/null || true)
if printf '%s\n' "$ruleset_names" | grep -Fxq "protect-main"; then
  echo "    ruleset: protect-main active"
else
  echo "    ruleset: protect-main NOT found (see fallback above)"
fi

open_issues=$(gh issue list --repo "$REPO" --state open --json number --jq 'length' 2>/dev/null || echo "?")
echo "    open issues: $open_issues"

echo "==> done. Next: docs/factory/runbook.md (Qodo app, first run, merge checklist)"
