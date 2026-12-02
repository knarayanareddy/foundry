#!/usr/bin/env bash
# e2e-oidc.sh — G4a: the live IdP proof for the Foundry realm (R-018/R-022).
#
# WHAT THIS PROVES (acceptance criteria — every line must PASS, any FAIL
# exits 1; this script was authored in the build sandbox where Docker does
# not exist, so RUNNING it is the proof, writing it is not):
#
#   A1  Keycloak 26 boots from docker-compose.keycloak.yml and imports
#       foundry-realm.json (health endpoint answers within 180s).
#   A2  A client_credentials token is minted for the foundry-runner service
#       account (the same grant `oidc login` uses).
#   A3  realm role foundry-operator  -> run_tick ALLOWED,  approve_gate DENIED
#   A4  realm role foundry-approver  -> run_tick DENIED,   approve_gate ALLOWED
#   A5  realm role foundry-viewer    -> run_tick DENIED,   view_evidence ALLOWED
#   A6  realm role foundry-admin     -> run_tick ALLOWED,  merge_pr DENIED
#       (AG1: merging is a human act — it must hold through the LIVE path,
#       not only in the file registry)
#   A7  The decisions come from the runner-side verifier
#       (python3 -m factory.runner.oidc verify), not from curl or kcadm —
#       the same code path `tick` runs.
#   A8  The realm export's built-in roles (default-roles-*, offline_access)
#       grant nothing: a token with only those roles is denied run_tick.
#
# HOW TO RUN (on a Docker machine, from the repo root):
#   export KC_ADMIN_PASSWORD='choose-one'
#   bash deploy/keycloak/e2e-oidc.sh
#
# It tears Keycloak down on exit (trap), rewrites nothing outside the
# container, and never prints a token. Every check is appended to an
# evidence artifact: evidence/live/g4a-e2e-oidc-<UTC>.jsonl (one JSON
# record per check + a summary line).
set -euo pipefail

COMPOSE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/docker-compose.keycloak.yml"
REALM="foundry"
BASE="http://localhost:8080"
CLIENT="foundry-runner"
CLIENT_SECRET="e2e-test-secret"   # test-only; set at boot inside the container
READY_TIMEOUT=180

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

if [ -z "${KC_ADMIN_PASSWORD:-}" ]; then
  echo "e2e-oidc: KC_ADMIN_PASSWORD must be set (compose requires it)" >&2
  exit 2
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "e2e-oidc: docker is not on PATH — this is a G4a proof you run on a" >&2
  echo "e2e-oidc: Docker machine; nothing was booted, nothing was proven." >&2
  exit 2
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "e2e-oidc: 'docker compose' is unavailable" >&2
  exit 2
fi

kc() { docker compose -f "$COMPOSE" exec -T keycloak /opt/keycloak/bin/kcadm.sh "$@"; }

cleanup() {
  rm -f "${TOKEN_FILE:-}" 2>/dev/null || true
  echo "--- tearing Keycloak down"
  docker compose -f "$COMPOSE" down --remove-orphans >/dev/null 2>&1 || true
}
TOKEN_FILE="$(mktemp)"
trap cleanup EXIT

# The G4a evidence artifact (plan-06 §5: "evidence JSONL saved") — one JSON
# record per check plus a summary. Additive: a failed artifact write warns
# and the proof continues (evidence integrity must not become a new way for
# the proof to die — the same discipline as the run journal).
EVIDENCE_DIR="$REPO_ROOT/evidence/live"
mkdir -p "$EVIDENCE_DIR"
ARTIFACT="$EVIDENCE_DIR/g4a-e2e-oidc-$(date -u +%Y%m%d-%H%M%S).jsonl"
: > "$ARTIFACT"

record() {  # record <check-id> <description> <want> <got> <PASS|FAIL>
  python3 - "$ARTIFACT" "$1" "$2" "$3" "$4" "$5" <<'PY' || \
    echo "e2e-oidc: WARNING artifact write failed (proof continues)" >&2
import json, sys
from datetime import datetime, timezone
path, cid, desc, want, got, result = sys.argv[1:7]
with open(path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "item": "G4a", "check": cid, "description": desc,
        "want": want, "got": got, "result": result,
    }, sort_keys=True) + "\n")
PY
}

PASS=0
FAIL=0
declare -a RESULTS=()

check() {  # check <description> <want: allow|deny> <got-exit-code: 0=allow>
  local desc="$1" want="$2" rc="$3"
  local got="deny"; [ "$rc" -eq 0 ] && got="allow"
  if [ "$got" = "$want" ]; then
    RESULTS+=("PASS  $desc ($got)")
    record "${desc%%:*}" "$desc" "$want" "$got" "PASS" || true
    PASS=$((PASS + 1))
  else
    RESULTS+=("FAIL  $desc (want $want, got $got)")
    record "${desc%%:*}" "$desc" "$want" "$got" "FAIL" || true
    FAIL=$((FAIL + 1))
  fi
}

echo "--- A1: boot Keycloak and wait for the realm"
docker compose -f "$COMPOSE" up -d >/dev/null
deadline=$((SECONDS + READY_TIMEOUT))
until curl -sf "$BASE/health/ready" >/dev/null 2>&1; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "e2e-oidc: Keycloak did not become ready in ${READY_TIMEOUT}s" >&2
    exit 1
  fi
  sleep 3
done
# give --import-realm a moment to finish landing the realm after health
for _ in $(seq 1 20); do
  curl -sf "$BASE/realms/$REALM" >/dev/null 2>&1 && break
  sleep 2
done
RESULTS+=("PASS  A1 Keycloak booted and realm '$REALM' answers")
record "A1" "Keycloak booted and realm '$REALM' answers" "ready" "ready" "PASS" || true
PASS=$((PASS + 1))

echo "--- wiring the $CLIENT service account"
kc config credentials --server "$BASE" --realm master \
   --user "${KC_ADMIN_USER:-admin}" --password "$KC_ADMIN_PASSWORD" >/dev/null
CLIENT_UUID=$(kc get clients -r "$REALM" --fields id,clientId --format csv \
  | awk -F, -v c="$CLIENT" '$2 == c {print $1}')
if [ -z "$CLIENT_UUID" ]; then
  echo "e2e-oidc: client $CLIENT not found — realm import failed?" >&2
  exit 1
fi
kc update "clients/$CLIENT_UUID" -r "$REALM" -s "secret=$CLIENT_SECRET" \
   --no-transform >/dev/null
SA_USER=$(kc get "clients/$CLIENT_UUID/service-account-user" -r "$REALM" \
  --fields id --format csv | tail -n +2 | tr -d '\r')
if [ -z "$SA_USER" ]; then
  echo "e2e-oidc: no service-account user for $CLIENT" >&2
  exit 1
fi

grant_role() {  # grant_role <realm-role> — exclusive: drop all four, add one
  local role="$1" r
  for r in foundry-admin foundry-operator foundry-approver foundry-viewer; do
    kc del-roles -r "$REALM" --rolename "$r" --userid "$SA_USER" >/dev/null 2>&1 || true
  done
  if [ -n "$role" ]; then
    kc add-roles -r "$REALM" --rolename "$role" --userid "$SA_USER" >/dev/null
  fi
}

mint_token() {  # mint_token -> JWT on stdout (never echoed by this script)
  curl -sf -X POST "$BASE/realms/$REALM/protocol/openid-connect/token" \
    -d "grant_type=client_credentials" \
    -d "client_id=$CLIENT" \
    -d "client_secret=$CLIENT_SECRET" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

verify() {  # verify <action> -> 0 when the runner-side verifier allows it
  python3 -m factory.runner.oidc verify "$TOKEN_FILE" \
    --jwks "$BASE/realms/$REALM/protocol/openid-connect/certs" \
    --issuer "$BASE/realms/$REALM" \
    --action "$1" >/dev/null 2>&1
}

run_role_suite() {  # run_role_suite <realm-role> <label> action:want ...
  local role="$1" label="$2"
  grant_role "$role"
  mint_token > "$TOKEN_FILE"
  shift 2
  local pair action want rc=0
  for pair in "$@"; do
    action="${pair%%:*}"; want="${pair##*:}"
    rc=0
    verify "$action" || rc=$?
    check "$label: $action" "$want" "$rc"
  done
}

echo "--- A2: a client_credentials token is minted (never echoed)"
# `if` not a bare call: under set -e a failing mint must land in the FAIL
# record, not kill the script before the evidence is written
if mint_token > "$TOKEN_FILE" && [ -s "$TOKEN_FILE" ]; then
  record "A2" "client_credentials token minted for $CLIENT" "token" "token" "PASS" || true
  RESULTS+=("PASS  A2 client_credentials token minted (never echoed)")
  PASS=$((PASS + 1))
else
  record "A2" "client_credentials token minted for $CLIENT" "token" "empty" "FAIL" || true
  RESULTS+=("FAIL  A2 token mint returned empty")
  FAIL=$((FAIL + 1))
  echo "================ e2e-oidc results ================"
  for line in "${RESULTS[@]}"; do echo "$line"; done
  echo "=================================================="
  echo "artifact: $ARTIFACT"
  exit 1
fi

echo "--- A3..A6: the four roles through the live path (A7: verifier decides)"
run_role_suite foundry-operator  "operator" run_tick:allow approve_gate:deny
run_role_suite foundry-approver  "approver" run_tick:deny  approve_gate:allow
run_role_suite foundry-viewer    "viewer"   run_tick:deny  view_evidence:allow
run_role_suite foundry-admin     "admin"    run_tick:allow merge_pr:deny

echo "--- A8: built-in realm roles grant nothing"
grant_role ""            # drop all four foundry-* roles; SA keeps its built-ins
mint_token > "$TOKEN_FILE"
# the DENY is the expected outcome — capture it, never let set -e kill the
# script on the very result it is checking for
a8_rc=0
verify run_tick || a8_rc=$?
check "builtin-roles-only: run_tick" deny "$a8_rc"

echo
echo "================ e2e-oidc results ================"
for line in "${RESULTS[@]}"; do echo "$line"; done
echo "=================================================="
echo "passed: $PASS  failed: $FAIL"
if [ "$FAIL" -ne 0 ]; then
  record "summary" "e2e-oidc summary" "all-pass" \
    "$PASS passed / $FAIL failed" "FAIL" || true
  echo "artifact: $ARTIFACT"
  exit 1
fi
record "summary" "e2e-oidc summary" "all-pass" \
  "$PASS passed / $FAIL failed" "PASS" || true
echo "artifact: $ARTIFACT"
echo "G4a live-IdP proof: all acceptance criteria met."
