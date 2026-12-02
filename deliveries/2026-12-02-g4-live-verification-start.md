# G4 (start) — live-verification prep: the OPA proof ran, the rest is staged for the operator

**Shipped:** 2026-12-02 · **Base:** `b795090` + the working tree carrying the
platform transform, G1–G2, and G3 (see the 2026-12-02 G3 delivery note) ·
**Scope:** plan-06 phase G4 — everything doable **without** the
infrastructure this build sandbox does not have: the G4b equivalence proof
executed against a real `opa`, the G4d workflow change staged + its
acceptance logic proven locally, both e2e scripts upgraded to persist
evidence artifacts (and two latent `set -e` traps fixed), and the G4 board
written. The Docker/Keycloak/PR-bound proofs remain the operator's — by
design, per the plan ("you, on real infrastructure").

Design record: the gap-closure plan (plan-06, phase G4) in the planning package
that sits outside this repo — §5.
Board: `evidence/live/README.md`. PR body draft:
`docs/factory/g4d-scan-pr-body.md`.

---

## 1. What shipped

**G4b — the equivalence proof ran here (offline-doable half).** New
`make policy-equivalence` target (`scripts/policy_equivalence.py`): runs
the full equivalence matrix — shipped policies + the full-vocabulary
fixture — through the stdlib JSON engine and a REAL `opa` PDP, one matrix
with two consumers (the same harness the offline suite uses). It DEMANDS a
binary (`--opa` → `$FOUNDRY_OPA` → PATH) and exits 2 with "nothing was
compared, nothing proven" without one. Executed in this sandbox against
opa v1.4.0: **73/73 cases agree, verdict EQUIVALENT**, artifact written to
`evidence/live/g4b-policy-equivalence-20261202-065601.json` with the opa
version output and sha256 digests of every rego/policy input (R-010
provenance discipline: a green matrix is only meaningful next to its
exact inputs). The remaining G4b gate is calendar, not code: a week of
`policy_backend: shadow` with zero disagreements before cutover.

**G4d — the scan step is staged and its logic proven.**
`.github/workflows/factory-run.yml` gains a `pull_request` trigger and a
read-only `scan-pr` job (job-level `permissions: contents: read`, SHA-
pinned actions, base ref via env — no script injection), plus an explicit
`github.event_name == 'issues'` guard on the factory job so PR events can
never trigger a run. `check-workflows.sh --strict` passes. The acceptance
logic is proven locally with the suite's own fixture: planted-secret diff
→ `scan stdin` exits 1 (deny → the check fails → the PR is blocked once
`scan-pr` is a required check); clean diff → exits 0. The PR itself is the
operator's: `docs/factory/g4d-scan-pr-body.md` carries the paste-ready body
with the governance §3 obligations (guarded path — CI is a trust root;
human merge per the playbook), the fixture-PR recipe (planted → RED,
clean → GREEN, evidence saved as `g4d-fixture-pr-<date>.md`), and the
one-time required-check flip that turns a red check into a block.

**G4a/G4c — the e2e scripts now persist their evidence (plan: "evidence
JSONL saved").** Both scripts were written offline and never run; this
turn they got the artifact plumbing: `deploy/keycloak/e2e-oidc.sh` writes
`evidence/live/g4a-e2e-oidc-<UTC>.jsonl` (one record per check — A1…A8 —
plus a summary; an explicit A2 token-mint check added), and
`deploy/sandbox/e2e-sandbox.sh` writes
`evidence/live/g4c-e2e-sandbox-<UTC>.jsonl` (B1…B6 + summary, shared by
both exit paths). Artifact writes are additive by discipline — a failed
write warns and the proof continues. Two latent `set -e` traps fixed while
in there: the A2 mint and the A8 expected-deny (`verify run_tick; check
… $?` — the DENY being the expected outcome would have killed the script
before the evidence existed; same bug class as the sandbox script's B4b/
B5a, fixed in G3c). Both scripts still exit 2 "nothing was booted, nothing
proven" without Docker — verified in this sandbox — and no artifact
directory is created when nothing ran.

**The board.** `evidence/live/README.md`: the directory contract (artifacts
are written by tools that ran, never by hand), the per-item table (offline
part vs live part, exact commands, acceptance), and the plan's own ordering
note — G4b's shadow week runs while everything else proceeds.

---

## 2. Verify

```bash
cd foundry-github
make ci                          # green: 25 + 555 (skipped=4) + 6; lint
                                 # includes check-workflows --strict
FOUNDRY_OPA=~/tools/opa make policy-equivalence
    # -> "policy-equivalence: EQUIVALENT — 73/73 cases agree (threshold 70)"
    # -> writes a NEW g4b-policy-equivalence-<ts>.json under evidence/live/
python3 scripts/policy_equivalence.py; echo $?
    # -> 2 with "no opa binary ... nothing was compared, nothing proven"
bash -n deploy/keycloak/e2e-oidc.sh && bash -n deploy/sandbox/e2e-sandbox.sh
bash deploy/sandbox/e2e-sandbox.sh; echo $?   # -> 2 (no docker, by design)
python3 - <<'EOF'
# G4d acceptance logic, locally:
import subprocess, sys
from factory.runner.test.test_scan import SECRET_DIFF
rc = subprocess.run([sys.executable, "-m", "factory.runner.scan", "stdin"],
                    input=SECRET_DIFF, capture_output=True).returncode
assert rc == 1, rc          # planted secret -> deny -> CI check fails
print("deny blocks: OK")
EOF
grep -c "scan-pr" .github/workflows/factory-run.yml   # -> the staged job
```

---

## 3. Evidence

- `evidence/live/README.md` — the G4 board (status per item, commands,
  acceptance, ordering).
- `evidence/live/g4b-policy-equivalence-20261202-065601.json` — 73/73
  EQUIVALENT vs opa v1.4.0, with input digests + the cutover-gate note.
- `.github/workflows/factory-run.yml` — the staged `scan-pr` job
  (validated by `check-workflows.sh --strict` + `make ci`).
- `docs/factory/g4d-scan-pr-body.md` — PR body draft with §3 obligations
  and the fixture-PR recipe.
- `deploy/keycloak/e2e-oidc.sh`, `deploy/sandbox/e2e-sandbox.sh` — artifact
  plumbing + `set -e` fixes (syntax-checked; no-Docker exits re-verified).

---

## 4. Known gaps / INCOMPLETE

- **G4a — INCOMPLETE (infrastructure).** No Docker in this sandbox; the
  realm was never booted. Closes when `e2e-oidc.sh` runs green on a Docker
  machine and `g4a-e2e-oidc-<ts>.jsonl` lands here.
- **G4b — half done by nature.** The equivalence artifact is this snapshot's
  truth; the 7-day shadow window and the cutover are calendar-bound on the
  vm/k8s hosts. The artifact is a precondition, not the proof of the week.
- **G4c — INCOMPLETE (infrastructure).** Script written, artifact plumbing
  in, never booted. Closes with a green B1–B6 run and its JSONL.
- **G4d — staged, not merged.** The workflow change sits in the working
  tree (like everything else here — no git identity is configured in this
  sandbox). It must go in as its own PR per §3; the fixture-PR acceptance
  runs only after that merge.
- **The e2e scripts' new artifact paths are unexercised.** `record()` and
  the JSONL writes run only where Docker exists; syntax is checked, the
  no-Docker exit paths re-verified, but the first live run is the first
  real test of the writers. Named so nobody reads "syntax OK" as "ran".