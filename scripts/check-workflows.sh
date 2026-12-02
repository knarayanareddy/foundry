#!/usr/bin/env bash
# Lint GitHub workflows: least-privilege permissions, no pull_request_target,
# no secret echoing. (--strict additionally demands SHA-pinned actions — Stage 1.)
set -u
fail=0
STRICT=0; [ "${1:-}" = "--strict" ] && STRICT=1
for wf in .github/workflows/*.yml; do
  [ -e "$wf" ] || continue
  grep -q '^permissions:' "$wf" || { echo "$wf: missing explicit permissions block"; fail=1; }
  grep -q 'pull_request_target' "$wf" && { echo "$wf: uses pull_request_target (forbidden)"; fail=1; }
  grep -qE 'secrets\..*(echo|print)' "$wf" && { echo "$wf: possible secret echo"; fail=1; }
  # A workflow that runs the factory must be able to do what the runner does:
  # push the agent branch (contents: write) and call `gh` (a token in env).
  # F2 in deliveries/2026-12-01-independent-review.md: this job passed lint while
  # being unable to push at all.
  if grep -q 'factory.runner.runner tick' "$wf"; then
    grep -q 'contents: write' "$wf" || {
      echo "$wf: runs the factory but grants no 'contents: write' (the runner pushes)"; fail=1; }
    grep -qE '^\s+(GH_TOKEN|GITHUB_TOKEN):' "$wf" || {
      echo "$wf: runs the factory but sets no GH_TOKEN/GITHUB_TOKEN ('gh' would be unauthenticated)"; fail=1; }
    # A tick with no --profile silently runs with the hardcoded gates only:
    # no budget ceiling, no policy engine, no role model. That is D4 in
    # deliveries/2026-12-02-upgrade-assessment.md — the controls existed and
    # the live path did not use them. The named profile must also exist.
    tick_line=$(grep -E 'factory\.runner\.runner tick' "$wf" | head -1)
    profile=$(printf '%s' "$tick_line" | grep -oE -- '--profile[ =]+[A-Za-z0-9_-]+' | head -1 \
              | sed -E 's/--profile[ =]+//') || true
    if [ -z "${profile:-}" ]; then
      echo "$wf: runs 'tick' with no --profile (budget/policy/authz are off in the live path)"; fail=1
    elif [ ! -f "deploy/profiles/$profile.json" ]; then
      echo "$wf: 'tick --profile $profile' names a profile that does not exist in deploy/profiles/"; fail=1
    fi
    # The owner asked to be able to start a run by hand. Without a dispatch
    # trigger the only way to start one is to manufacture a labelled issue; and
    # a trigger the job `if:` does not allow is worse than none — the run
    # appears in the UI and skips in silence.
    grep -qE '^[[:space:]]+workflow_dispatch:' "$wf" || {
      echo "$wf: runs the factory but has no 'workflow_dispatch' (cannot be triggered by hand)"; fail=1; }
    if grep -qE '^[[:space:]]+workflow_dispatch:' "$wf"; then
      grep -q "github.event_name == 'workflow_dispatch'" "$wf" || {
        echo "$wf: has 'workflow_dispatch' but the job 'if:' never allows it (the run would skip)"; fail=1; }
    fi
  fi
  if [ "$STRICT" = 1 ]; then
    grep -E 'uses: .+@v[0-9]' "$wf" | grep -v '#' && { echo "$wf: unpinned action (tag, not SHA)"; fail=1; }
    # every `uses:` must be a full 40-hex SHA (optionally with a version comment)
    grep -E '^[[:space:]]*-?[[:space:]]*uses:' "$wf" | grep -vE 'uses: [^@]+@[0-9a-f]{40}( |$|#)' \
      && { echo "$wf: uses: line is not SHA-pinned (40 hex chars)"; fail=1; }
  fi
done
if [ "$fail" -ne 0 ]; then echo "check-workflows: failures above"; exit 1; fi
echo "check-workflows: ok$([ "$STRICT" = 1 ] && echo ' (strict)')"
