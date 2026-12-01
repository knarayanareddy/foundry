#!/usr/bin/env bash
# Pre-flight ticket check (usable locally or as a CI/Actions guard):
#   check-ticket.sh <issue-number>   (needs gh)  |  check-ticket.sh --file <body.md>
set -u
usage() { echo "usage: $0 --file <ticket-body.md> | <issue-number> (gh)"; exit 2; }
if [ "${1:-}" = "--file" ]; then body=$(cat "${2:?}"); else
  command -v gh >/dev/null || usage
  body=$(gh issue view "${1:?}" --json body --jq .body)
fi
fail=0
echo "$body" | grep -qi '## Acceptance criteria' || { echo "MISSING section: ## Acceptance criteria"; fail=1; }
echo "$body" | grep -qi '## Must not break'      || { echo "MISSING section: ## Must not break"; fail=1; }
[ "$fail" = 0 ] && echo "ticket conforms to factory/gates/ticket-standard.md" || exit 1
