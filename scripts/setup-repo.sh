#!/usr/bin/env bash
# One-shot Foundry repo setup: labels, branch ruleset, optional first tickets.
# Usage:
#   bash scripts/setup-repo.sh owner/repo              # labels + ruleset
#   bash scripts/setup-repo.sh owner/repo --issues     # ... + create tickets/*.md
# Idempotent: safe to re-run. Requires an authenticated `gh`.
set -euo pipefail

REPO="${1:?usage: setup-repo.sh owner/repo [--issues]}"
CREATE_ISSUES="${2:-}"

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

echo "==> branch ruleset (main): PR + review + checks, no force-push/deletion"
RULESETS_JSON=$(cat <<'JSON'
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
      "parameters": { "required_approving_review_count": 1, "dismiss_stale_reviews": true } },
    { "type": "required_status_checks",
      "parameters": { "required_status_checks": [ { "context": "test" } ],
                      "do_not_enforce_on_create": false } }
  ]
}
JSON
)
if echo "$RULESETS_JSON" | gh api --method POST "repos/$REPO/rulesets" --input - >/dev/null 2>&1; then
  echo "    ruleset 'protect-main' created"
else
  echo "    ruleset creation failed (API shape may have drifted or rulesets unavailable)."
  echo "    Manual fallback: repo Settings -> Rulesets -> New branch ruleset targeting main:"
  echo "      - Restrict deletions; Require a pull request before merging (1 approval,"
  echo "        dismiss stale reviews); Require branches to be up to date; Require status"
  echo "        checks to pass: 'test'; Block force pushes. See docs/factory/governance.md §5."
fi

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
fi

echo "==> done. Next: docs/factory/runbook.md (Qodo app, first run, merge checklist)"
