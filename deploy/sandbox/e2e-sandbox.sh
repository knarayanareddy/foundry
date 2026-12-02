#!/usr/bin/env bash
# e2e-sandbox.sh — G3c: the live tier-2 sandbox proof (R-020 completion).
#
# WHAT THIS PROVES (acceptance criteria — every line must PASS, any FAIL
# exits 1; authored in the build sandbox where Docker does not exist, so
# RUNNING this script is the proof, writing it is not):
#
#   B1  The image builds with a pinned claude CLI version (B1b: an UNPINNED
#       build fails loudly — PIN_ME is not a version).
#   B2  A command runs inside the container (the agent entrypoint shape:
#       the runner appends `claude ...` after the image name).
#   B3  NO network: a fetch from inside the container fails (the point of
#       --network=none — no exfiltration, no forge, no phone-home).
#   B4  The worktree mount is the only writable surface: a write to /work
#       lands on the host; a write to / (read-only rootfs) fails.
#   B5  Env hygiene: a scrubbed-out secret is NOT visible inside the
#       container; an allow-listed var (the model key shape) IS.
#   B6  Resource caps are real: docker inspect reports the memory/cpus/
#       pids limits the wrapper passed.
#
# HOW TO RUN (on a Docker machine, from the repo root):
#   bash deploy/sandbox/e2e-sandbox.sh [CLAUDE_CODE_VERSION]
# e.g.  bash deploy/sandbox/e2e-sandbox.sh 1.0.24
#
# Tears everything down on exit (trap), never prints secrets, and writes
# nothing outside the container except the probe file it deletes. Every
# check is appended to an evidence artifact:
# evidence/live/g4c-e2e-sandbox-<UTC>.jsonl (one JSON record per check +
# a summary line — the plan's G4c evidence requirement).
set -euo pipefail

VERSION="${1:-}"
IMAGE="foundry-sandbox:e2e"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORKTREE="$(mktemp -d)"
PASS=0
FAIL=0
RESULTS=()

check() {  # check <description> <0=pass|anything=fail>
  local desc="$1" rc="$2"
  if [ "$rc" -eq 0 ]; then
    RESULTS+=("PASS  $desc"); PASS=$((PASS + 1))
    record "${desc%% *}" "$desc" "PASS" || true
  else
    RESULTS+=("FAIL  $desc"); FAIL=$((FAIL + 1))
    record "${desc%% *}" "$desc" "FAIL" || true
  fi
}

cleanup() {
  docker rmi -f "$IMAGE" >/dev/null 2>&1 || true
  rm -rf "$WORKTREE"
}
trap cleanup EXIT

if ! command -v docker >/dev/null 2>&1; then
  echo "e2e-sandbox: docker is not on PATH — this is a G3c proof you run on" >&2
  echo "e2e-sandbox: a Docker machine; nothing was booted, nothing proven." >&2
  exit 2
fi

# The G4c evidence artifact. Additive by discipline: a failed artifact
# write warns and the proof continues (evidence integrity must not become
# a new way for the proof to die).
EVIDENCE_DIR="$REPO_ROOT/evidence/live"
mkdir -p "$EVIDENCE_DIR"
ARTIFACT="$EVIDENCE_DIR/g4c-e2e-sandbox-$(date -u +%Y%m%d-%H%M%S).jsonl"
: > "$ARTIFACT"

record() {  # record <check-id> <description> <result: PASS|FAIL>
  python3 - "$ARTIFACT" "$1" "$2" "$3" <<'PY' || \
    echo "e2e-sandbox: WARNING artifact write failed (proof continues)" >&2
import json, sys
from datetime import datetime, timezone
path, cid, desc, result = sys.argv[1:5]
with open(path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "item": "G4c", "check": cid, "description": desc,
        "result": result,
    }, sort_keys=True) + "\n")
PY
}

summarize() {  # summarize <exit-code> — the results block both exits share
  echo
  echo "================ e2e-sandbox results ================"
  for line in "${RESULTS[@]}"; do echo "$line"; done
  echo "======================================================"
  echo "passed: $PASS  failed: $FAIL"
  record "summary" "e2e-sandbox summary" \
    "$([ "$FAIL" -eq 0 ] && echo PASS || echo FAIL)" || true
  echo "artifact: $ARTIFACT"
  exit "$1"
}

echo "--- B1: build the image"
if [ -z "$VERSION" ]; then
  # B1b: unpinned must fail loudly (PIN_ME is not an npm version)
  if docker build -t "$IMAGE-unpinned" \
       "$REPO_ROOT/deploy/sandbox/" >/dev/null 2>&1; then
    docker rmi -f "$IMAGE-unpinned" >/dev/null 2>&1 || true
    check "B1b unpinned build fails loudly" 1
  else
    check "B1b unpinned build fails loudly" 0
  fi
  echo "e2e-sandbox: no version given — skipping the pinned build; usage:" >&2
  echo "  bash deploy/sandbox/e2e-sandbox.sh <CLAUDE_CODE_VERSION>" >&2
  [ "$FAIL" -eq 0 ] || summarize 1
  record "summary" "e2e-sandbox partial summary (B1b only)" "PASS" || true
  echo "artifact: $ARTIFACT"
  echo "G3c partial proof: pinning enforced; pass a version for B2..B6."
  exit 0
fi
docker build -t "$IMAGE" --build-arg CLAUDE_CODE_VERSION="$VERSION" \
  "$REPO_ROOT/deploy/sandbox/" >/dev/null
check "B1 image builds with CLAUDE_CODE_VERSION=$VERSION" 0

echo "--- B2: the entrypoint shape runs inside the container"
docker run --rm "$IMAGE" claude --version >/dev/null 2>&1
check "B2 'claude --version' runs (wrapper appends the agent cmd)" $?

echo "--- B3: no network from inside"
docker run --rm --network=none "$IMAGE" sh -c \
  "node -e \"fetch('http://example.com',{signal:AbortSignal.timeout(5000)}).then(()=>process.exit(1),()=>process.exit(0))\""
check "B3 outbound fetch fails (--network=none)" $?

echo "--- B4: /work is the only writable surface"
echo probe-before > "$WORKTREE/probe.txt"
docker run --rm --network=none --read-only \
  --tmpfs /tmp:rw,size=64m \
  -v "$WORKTREE":/work:rw -w /work "$IMAGE" \
  sh -c "echo written-from-container > /work/probe.txt"
host_sees_write=1
if grep -q written-from-container "$WORKTREE/probe.txt"; then host_sees_write=0; fi
check "B4a worktree write lands on the host" "$host_sees_write"
# a write to the read-only rootfs MUST fail — under `set -e` the expected
# failure is captured, never left to kill the script
if docker run --rm --network=none --read-only \
     -v "$WORKTREE":/work:rw -w /work "$IMAGE" \
     sh -c "touch /etc/should-fail" 2>/dev/null; then
  b4b_rc=1   # the write succeeded: the rootfs is NOT read-only
else
  b4b_rc=0
fi
check "B4b rootfs write fails (--read-only)" "$b4b_rc"

echo "--- B5: env hygiene"
# B5a: a scrubbed secret is not in the container env by default
# (absence is the PASS here, so the expected failure is captured explicitly)
if docker run --rm --network=none "$IMAGE" sh -c \
     "env | grep -q FOUNDRY_FORGE_TOKEN" 2>/dev/null; then
  b5a_rc=1   # the var IS visible: scrubbing failed
else
  b5a_rc=0
fi
check "B5a forge-token-shaped var absent by default" "$b5a_rc"
# B5b: an allow-listed var IS passed through (the wrapper's -e allowlist)
ANTHROPIC_API_KEY="e2e-fake-key-not-real" \
docker run --rm --network=none -e ANTHROPIC_API_KEY "$IMAGE" sh -c \
  "env | grep -q ANTHROPIC_API_KEY"
check "B5b allow-listed model key reaches the container" $?

echo "--- B6: resource caps are real"
docker run -d --name e2e-sandbox-caps --rm \
  --network=none --read-only --tmpfs /tmp:rw,size=64m \
  --memory 512m --cpus 1.5 --pids-limit 256 \
  -v "$WORKTREE":/work:rw -w /work "$IMAGE" sleep 30 >/dev/null
caps_rc=0
if ! docker inspect e2e-sandbox-caps \
      --format '{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}} {{.HostConfig.PidsLimit}}' \
     | grep -q "^536870912 1500000000 256$"; then
  caps_rc=1
fi
docker rm -f e2e-sandbox-caps >/dev/null 2>&1 || true
check "B6 memory/cpus/pids caps land in the container config" "$caps_rc"

if [ "$FAIL" -ne 0 ]; then
  summarize 1
fi
echo "G3c live-sandbox proof: all acceptance criteria met."
summarize 0
