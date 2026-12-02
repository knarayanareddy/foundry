#!/usr/bin/env bash
# g4d-fixture-pr.sh — the G4d fixture-PR generator (plan-06 G4d acceptance).
#
# The acceptance is two PRs against live CI:
#   --planted   a PR whose diff carries a planted HIGH-severity secret SHAPE
#               (a fake github-token — `ghp_` + 36 chars, generated here,
#               never a real credential; the scanner's own test fixture
#               shape). The `scan-pr` check MUST go RED.
#   --clean     a trivial docs PR. The `scan-pr` check MUST go GREEN.
#   --cleanup B a close + branch-delete for a finished fixture branch.
#
# SAFETY (this touches a real forge, so):
#   - DRY-RUN by default: every command is printed, NOTHING is executed.
#     Pushing/opening requires an explicit `--run`, a reachable origin,
#     and `gh auth status` green — otherwise exit 2.
#   - Never touches main/master; branches are prefixed `g4d-fixture/`;
#     PR titles say DO NOT MERGE; the planted file is labelled FAKE.
#   - The fake secret is generated per run and exists only on the fixture
#     branch; --cleanup deletes the branch (and the PR) afterwards.
#
# HOW TO RUN (from the repo root, on a machine with gh auth):
#   bash scripts/g4d-fixture-pr.sh --planted            # preview
#   bash scripts/g4d-fixture-pr.sh --planted --run      # open it
#   ...watch scan-pr go RED, record the check URL...
#   bash scripts/g4d-fixture-pr.sh --clean --run        # open the control
#   ...watch scan-pr go GREEN, record it...
#   bash scripts/g4d-fixture-pr.sh --cleanup g4d-fixture/planted-<ts>
#   then fill docs/factory/g4d-fixture-pr-template.md ->
#   evidence/live/g4d-fixture-pr-<date>.md and run `make g4-verify`.
set -euo pipefail

MODE=""
RUN=0
BRANCH=""
while [ $# -gt 0 ]; do
  case "$1" in
    --planted) MODE="planted" ;;
    --clean)   MODE="clean" ;;
    --cleanup) MODE="cleanup"; shift
               [ $# -gt 0 ] || { echo "g4d-fixture: --cleanup needs a branch" >&2; exit 2; }
               BRANCH="$1" ;;
    --run)     RUN=1 ;;
    *) echo "g4d-fixture: unknown argument $1" >&2; exit 2 ;;
  esac
  shift
done
[ -n "$MODE" ] || { echo "usage: g4d-fixture-pr.sh --planted|--clean|--cleanup <branch> [--run]" >&2; exit 2; }

TS="$(date -u +%Y%m%d-%H%M%S)"
FIXTURE_DIR="g4d-fixture"

fake_secret() {  # a github-token SHAPE, clearly fake: ghp_ + 36 alnum chars
  printf 'ghp_%s\n' \
    "$(head -c 64 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c1-36)"
}

preflight_run() {  # --run demands a real forge: origin + gh auth
  if [ "$RUN" = "1" ]; then
    git remote get-url origin >/dev/null 2>&1 || {
      echo "g4d-fixture: --run but no origin remote — dry-run only" >&2; exit 2; }
    command -v gh >/dev/null 2>&1 || {
      echo "g4d-fixture: --run but gh is not on PATH" >&2; exit 2; }
    gh auth status >/dev/null 2>&1 || {
      echo "g4d-fixture: --run but gh is not authenticated (gh auth login)" >&2; exit 2; }
  fi
}

maybe() {  # maybe <cmd...> — run it, or print it as DRY-RUN
  if [ "$RUN" = "1" ]; then
    "$@"
  else
    printf '# DRY-RUN %s\n' "$*"
  fi
}

case "$MODE" in
  cleanup)
    case "$BRANCH" in
      g4d-fixture/*) ;;
      *) echo "g4d-fixture: refusing to clean up non-fixture branch '$BRANCH'" >&2; exit 2 ;;
    esac
    preflight_run
    maybe gh pr close "$BRANCH" --comment "G4d fixture complete — evidence saved to evidence/live/"
    maybe git push origin --delete "$BRANCH"
    ;;
  planted|clean)
    BRANCH="g4d-fixture/${MODE}-${TS}"
    preflight_run
    if [ "$MODE" = "planted" ]; then
      SECRET="$(fake_secret)"
      CONTENT="$(printf '%s\n%s\n%s\n' \
        "# G4d fixture — FAKE credential shape, generated for the scan proof." \
        "# DO NOT MERGE. This file exists to prove the scan-pr check blocks." \
        "token = \"${SECRET}\"")"
      FILE="${FIXTURE_DIR}/planted-secret.txt"
      TITLE="G4d fixture (planted secret) — expect scan-pr RED — DO NOT MERGE"
      EXPECT="RED (the scan must deny: a planted github-token shape)"
    else
      CONTENT="$(printf '%s\n%s\n' \
        "# G4d fixture — clean control PR for the scan-pr check." \
        "This file changes nothing; the scan must pass (GREEN).")"
      FILE="${FIXTURE_DIR}/clean-note.txt"
      TITLE="G4d fixture (clean control) — expect scan-pr GREEN — DO NOT MERGE"
      EXPECT="GREEN (the scan must pass)"
    fi
    BODY="$(printf '%s\n\n%s\n%s\n' \
      "G4d acceptance fixture (plan-06). Expected scan-pr: ${EXPECT}." \
      "DO NOT MERGE — this PR exists to exercise the CI scan step." \
      "Cleanup: bash scripts/g4d-fixture-pr.sh --cleanup ${BRANCH}")"

    maybe git fetch origin
    maybe git checkout -B "$BRANCH" origin/main
    if [ "$RUN" = "1" ]; then
      mkdir -p "$FIXTURE_DIR"
      printf '%s\n' "$CONTENT" > "$FILE"
      git add "$FILE"
      git commit -m "g4d fixture (${MODE}): ${TITLE}"
      git push -u origin "$BRANCH"
      gh pr create --title "$TITLE" --body "$BODY" --base main
    else
      printf '# DRY-RUN mkdir -p %s && write %s\n' "$FIXTURE_DIR" "$FILE"
      printf '# DRY-RUN content (%d bytes; the planted token is generated per run — it is FAKE, shown so the shape is verifiable):\n' \
        "${#CONTENT}"
      printf '%s\n' "$CONTENT" | sed 's/^/#   /'
      printf '# DRY-RUN git add %s\n' "$FILE"
      printf '# DRY-RUN git commit -m "g4d fixture (%s)"\n' "$MODE"
    fi
    echo
    echo "G4d fixture branch: $BRANCH"
    echo "expected scan-pr:   $EXPECT"
    echo
    echo "after opening it: watch the scan-pr check, record its URL + verdict,"
    echo "then fill docs/factory/g4d-fixture-pr-template.md into"
    echo "evidence/live/g4d-fixture-pr-<date>.md, clean up the branch,"
    echo "and run: make g4-verify"
    ;;
esac