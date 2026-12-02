# G4 last mile — the exact integrations that close the loop

Plan-06 phase G4 is *live verification*: the proofs that need infrastructure
this build sandbox does not have (no Docker daemon, no `gh` auth, no
Keycloak, no calendar, no git identity). Everything that can be built,
tested, staged, or executed offline **has been** — what remains is running
four proofs on your infrastructure and letting the artifacts close the
board.

**The contract** (why nothing here is a stub): G4 artifacts are records of
runs that happened. `evidence/live/` is written by tools that executed —
never by hand. So the last mile is deliberately four commands plus one
human merge; everything around them is prepared:

| Tool | What it does |
|---|---|
| `make g4-verify` | reads `evidence/live/`, reports the board (PROVEN/PARTIAL/OPEN per item, each OPEN naming its closing command); **exit 0 only when the loop is closed** |
| `make shadow-audit` | audits the G4b shadow week (disagreement ledger events + window) → artifact; the cutover gate |
| `make policy-equivalence` | the G4b matrix vs a real `opa` (already run here: 73/73 EQUIVALENT — regenerate on the policy host for host-local truth) |
| `scripts/g4d-fixture-pr.sh` | generates the G4d fixture PRs — **dry-run by default**, `--run` pushes only with origin + `gh auth` green; refuses non-`g4d-fixture/` branches |

**Board state right now** (`make g4-verify`): G4b equivalence **PROVEN**
(the artifact is in `evidence/live/`); G4a, G4c, G4b-shadow, G4d **OPEN** —
each names its command.

---

## Prerequisites

| Item | Machine needs | Credentials | Wall time |
|---|---|---|---|
| G4a Keycloak | Docker + `docker compose` v2; repo checked out | `KC_ADMIN_PASSWORD` (any value; test-only boot) | ~10 min |
| G4b shadow | the vm/k8s hosts already running the profiles + `opa` on the policy host | repo write (to commit the flipped profiles) | **7 days calendar** + ~20 min attention |
| G4c sandbox | Docker; a pinned `@anthropic-ai/claude-code` version (e.g. the one `factory-run.yml` installs: `2.1.334`) | none beyond Docker | ~15 min |
| G4d CI scan | repo push access + `gh` authenticated | `gh auth login` once | ~30 min + human merge |

**Order that minimizes wall time:** start **G4b's shadow flip on day 1**
(it is calendar, not work — the week runs while you do everything else).
G4a and G4c are independent and can run in any order, in parallel, on any
Docker machine. G4d last or interleaved — it needs your merge decision,
not infrastructure.

---

## G4a — Keycloak live-IdP proof (~10 min)

On a Docker machine, from the repo root:

```bash
export KC_ADMIN_PASSWORD='choose-one'      # test-only; compose requires it
bash deploy/keycloak/e2e-oidc.sh
```

**Expected:** `A1`–`A8` all PASS; the script tears Keycloak down on exit
(trap), never prints a token, and writes
`evidence/live/g4a-e2e-oidc-<UTC>.jsonl` — one JSON record per check plus
a summary. Exit 0.

**Acceptance (what `make g4-verify` checks):** all 12 records PASS,
including the role matrix through the runner-side verifier (A7):
operator→`run_tick` allow / `approve_gate` deny; approver→reverse;
viewer→`run_tick` deny / `view_evidence` allow; **admin→`merge_pr` DENY**
(AG1 must hold through the live path); built-in-roles-only token→deny.

**If a check fails:** A1 timeout → the realm export didn't import
(`docker compose -f deploy/keycloak/docker-compose.keycloak.yml logs
keycloak`); A3–A6 wrong → the realm's role mapping, re-run after fixing
`foundry-realm.json`; A8 fails → built-in roles leaked into the mapping.
Any FAIL keeps the board OPEN by design — re-run after the fix; the newest
artifact governs.

---

## G4b — OPA: equivalence (done) + the shadow week (calendar)

**Done here:** `evidence/live/g4b-policy-equivalence-20261202-065601.json`
— 73/73 cases agree vs opa v1.4.0, with sha256 digests of every rego/policy
input. On the policy host, regenerate for host-local truth:

```bash
make policy-equivalence        # needs opa on PATH or FOUNDRY_OPA=/path/to/opa
```

**The shadow week** — the cutover gate is *zero disagreements over 7 days*:

```bash
# 1. flip the profiles (both vm and k8s) — json decides, opa is asked,
#    disagreements become evidence. This commit IS your attestation that
#    the window ran in shadow mode (the auditor says so in its artifact).
python3 - <<'EOF'
import json
for name in ("vm", "k8s"):
    p = f"deploy/profiles/{name}.json"
    d = json.load(open(p))
    d["policy_backend"] = "shadow"
    json.dump(d, open(p, "w"), indent=2)
    open(p, "a").write("\n")
EOF
git add deploy/profiles/vm.json deploy/profiles/k8s.json
git commit -m "G4b: shadow mode for the cutover week (R-021)"   # your repo, your commit

# 2. deploy/run the factory normally for SEVEN DAYS. Shadow mode is free:
#    runs never break on opa; disagreements land in the ledger
#    (kind=policy, outcome=disagreement) and the run log.

# 3. after the week, audit it (on the host holding the evidence):
python3 -m factory.shadowaudit --days 7
#    -> verdict READY-FOR-CUTOVER (exit 0) | DISAGREEMENTS-FOUND (exit 1,
#       each disagreement named) | TOO-EARLY (days left) | NO-RUNS
#    artifact: evidence/live/g4b-shadow-audit-<UTC>.json

# 4. ONLY on READY-FOR-CUTOVER: flip to the real PDP and commit.
python3 - <<'EOF'
import json
for name in ("vm", "k8s"):
    p = f"deploy/profiles/{name}.json"
    d = json.load(open(p))
    d["policy_backend"] = "opa"
    json.dump(d, open(p, "w"), indent=2)
    open(p, "a").write("\n")
EOF
git commit -am "G4b: cutover to opa as the PDP (shadow week clean)"
```

**If DISAGREEMENTS-FOUND:** the artifact names each run/stage/effects —
that is policy drift between the engines; fix the rego or the json policy
(R-021: the PDP must answer or the answer is no), then re-run the window.
The calendar restarts; there is no shortcut, and that is the point.

---

## G4c — Docker sandbox live proof (~15 min)

On a Docker machine, from the repo root, with a **pinned** claude-code
version (use the one the CI workflow installs, or check
`npm view @anthropic-ai/claude-code version`):

```bash
bash deploy/sandbox/e2e-sandbox.sh 2.1.334
```

**Expected:** B1–B6 all PASS; artifact
`evidence/live/g4c-e2e-sandbox-<UTC>.jsonl`; image torn down on exit; the
probe file deleted. Exit 0.

**Acceptance (`make g4-verify`):** one artifact carrying B1 (pinned build),
B2 (entrypoint runs), B3 (**no network**), B4a/B4b (worktree write lands on
the host; rootfs write fails), B5a/B5b (no forge-token-shaped var inside;
allow-listed key does), B6 (memory/cpus/pids caps in `docker inspect`) —
all PASS. A version-less run proves only B1b and the verifier reports
**PARTIAL**, never a pass.

**Provenance (R-010 discipline):** record the pinned version and the image
digest (`docker images --no-trunc foundry-sandbox:e2e`) in the delivery
note when you close G4 — the script deletes the image, so the digest line
in your note is the record.

**If B3 fails** the container has a network route — check the Docker
daemon's config/defaults; **B4b fails** the rootfs is not read-only —
check for a `--privileged` default or storage driver oddity. Any FAIL
keeps the board OPEN; fix, re-run.

---

## G4d — the CI scan step: PR, merge, fixtures (~30 min + your merge)

The workflow change is **staged in the working tree**
(`.github/workflows/factory-run.yml`: `pull_request` trigger + read-only
`scan-pr` job + an `event_name` guard on the factory job). It is a guarded
path (governance §3 — CI is a trust root), so it goes in as its own,
human-merged PR:

```bash
# 1. the scan-step PR (its own commit — the body draft carries the §3
#    obligations; check-workflows --strict already passes on it)
git checkout -b ci/scan-pr-step
git add .github/workflows/factory-run.yml
git commit -m "ci: scan PR diffs in factory-run (G4d, R-019 at the PR gate)"
git push -u origin ci/scan-pr-step
gh pr create --title "ci: scan PR diffs in factory-run (G4d, R-019 at the PR gate)" \
  --body-file docs/factory/g4d-scan-pr-body.md

# 2. REVIEW AND MERGE IT YOURSELF (docs/factory/human-merge-playbook.md).
#    The factory never merges its own trust-root changes — no runner, no
#    policy rule, no agent can.

# 3. make the check a BLOCK, not a report: repo Settings -> Branches ->
#    ruleset for `main` (or classic branch protection) -> require the
#    `scan-pr` status check. One-time, server-side, yours.

# 4. the fixture pair (dry-run first — it prints every command):
bash scripts/g4d-fixture-pr.sh --planted          # preview
bash scripts/g4d-fixture-pr.sh --planted --run    # opens it; fake ghp_ token
#    -> watch scan-pr go RED; record the check URL + the scan log lines
bash scripts/g4d-fixture-pr.sh --clean --run      # trivial docs PR
#    -> watch scan-pr go GREEN; record it
bash scripts/g4d-fixture-pr.sh --cleanup g4d-fixture/planted-<ts>
bash scripts/g4d-fixture-pr.sh --cleanup g4d-fixture/clean-<ts>

# 5. the evidence file: copy docs/factory/g4d-fixture-pr-template.md to
#    evidence/live/g4d-fixture-pr-<date>.md and fill the six markers with
#    the real URLs/verdicts (the verifier machine-checks them; a placeholder
#    keeps the board OPEN).
```

**If the planted PR did not go RED:** stop — do not fill the evidence file.
A GREEN fixture means the check is not running or not required; debug
against the local proof (`python3 -m factory.runner.scan stdin` with the
fixture diff exits 1 — that logic is tested here) before touching CI again.

---

## Closing the loop

```bash
make g4-verify      # board: CLOSED, exit 0
git add evidence/live/ docs/ deploy/ .github/ factory/ scripts/ Makefile
git commit -m "G4: live-verification artifacts close the board"
```

Then flip the board table in `evidence/live/README.md` to match (that file
is prose, not an artifact — updating it by hand is correct), and append a
"G4 closed" line to `deliveries/2026-12-02-g4-live-verification-start.md`
(the delivery notes are snapshots; add, don't rewrite).

## What cannot be automated from here, and why (the honesty section)

- **No Docker daemon, no Keycloak, no `gh` auth, no git identity exist in
  the build sandbox.** The e2e scripts exit 2 with "nothing was booted,
  nothing proven" — verified, by design. An artifact written here without
  those runs would be a fabrication, and fabrication is the one failure
  mode this repo's governance exists to prevent.
- **The calendar is not compressible.** G4b's week is a week: shadow mode
  makes it free to run, but the cutover gate is time, and the auditor
  measures time.
- **The merge is yours.** G4d's trust-root PR and the required-check flip
  are human acts by rule (governance §3, AG1), not by omission.
- **What IS proven offline, so the live runs are the only unknown:** the
  equivalence matrix (73/73 vs real opa v1.4.0), the scan deny/pass logic
  (planted fixture → exit 1, clean → 0, tested), the workflow lint
  (`check-workflows.sh --strict`), both e2e scripts' syntax + no-Docker
  exits + their artifact writers (exercised standalone), and the verifier +
  auditor themselves (full test matrix in `factory/test/test_g4_tools.py`:
  accept paths, reject paths, PARTIAL, board closure).