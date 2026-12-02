# 2026-12-02 — G4 last-mile toolkit (verifier, shadow auditor, fixture PR generator, last-mile doc)

Supersedes the "Known gaps" list of
[2026-12-02-g4-live-verification-start.md](2026-12-02-g4-live-verification-start.md)
where noted; that note stays as the snapshot of the equivalence turn.

## 1. What shipped

The operator asked for "all the artifacts of G4 so I can just make the last
mile integrations." The artifacts themselves are records of runs on real
infrastructure (Docker host, Keycloak, forge, calendar) that this sandbox
does not have — writing them here would be fabrication, the one failure
mode governance exists to prevent. So the delivery is everything *around*
the artifacts, turnkey:

- **`factory/g4verify.py`** — the board verifier. `make g4-verify` parses
  `evidence/live/` and prints PROVEN / PARTIAL / OPEN per item; every OPEN
  item (or, for composite G4b, every unproven subcheck) names the exact
  command that closes it; exit 0 only when the board is CLOSED. Acceptance
  is the plan's own, per item: G4a's 12-record matrix (admin `merge_pr`
  DENY through the live path — AG1), G4b's TWO artifacts (equivalence 100%
  + shadow READY-FOR-CUTOVER), G4c's B1–B6 (a version-less B1b-only run is
  PARTIAL, never a pass), G4d's six machine-checked evidence markers. The
  newest artifact of each shape governs; a torn JSONL tail ends the read
  (the chain's own rule).
- **`factory/shadowaudit.py`** — the G4b cutover gate. Scans run dirs for
  `kind=policy, outcome=disagreement` ledger events + the observed window
  (state.json `started_at`, run-dir timestamp fallback); verdicts
  READY-FOR-CUTOVER / DISAGREEMENTS-FOUND / TOO-EARLY / NO-RUNS; artifact
  `evidence/live/g4b-shadow-audit-<UTC>.json` carrying its own honest
  attestation (zero disagreement *events* is proven; that the profiles ran
  shadow is the operator's committed flip). Exit 0 only READY.
- **`scripts/g4d-fixture-pr.sh`** — generates the G4d fixture PR pair.
  Dry-run by default (prints every command); `--run` refuses without origin
  + `gh auth status` green; branches confined to `g4d-fixture/*`, titles
  say DO NOT MERGE, the planted token is a fresh fake `ghp_`+36 per run;
  `--cleanup` refuses any branch outside the fixture namespace.
- **`docs/factory/g4-last-mile.md`** — the detailed last-mile doc:
  prerequisites table, the order that minimizes wall time (shadow flip is
  day-1 calendar), per-item run/expected/failure-runbook sections, the
  closing sequence, and the honesty section (what cannot be automated from
  here, and why).
- **`docs/factory/g4d-fixture-pr-template.md`** — the copy-to-evidence form
  whose six markers `g4verify` machine-checks (PR link, human merge,
  PLANTED→RED + CLEAN→GREEN with URLs, required-check flip, recorded scan
  output). A placeholder keeps the board OPEN.
- **`factory/test/test_g4_tools.py`** — 26 tests pinning both tools'
  accept AND reject paths (admin-merge-allow reopens G4a; B1b-only is
  PARTIAL; divergent equivalence reopens; shadow disagreements name the
  count; newest-artifact-governs; board closure → rc 0; auditor window
  edges; the fixture script's dry-run/refusal/scan-deny behaviour).
- **Makefile**: `g4-verify` + `shadow-audit` targets, help text, `.PHONY`.
- **`evidence/live/README.md`**, **runbook §6**, **deliveries index**:
  updated to point at the verifier as the truth and the last-mile doc as
  the procedure.

## 2. Verify

```bash
make g4-verify        # board from the real artifacts: G4b PARTIAL
                      # (equivalence PROVEN 73/73 vs opa v1.4.0; shadow
                      # OPEN), G4a/G4c/G4d OPEN with close commands, rc=1
make shadow-audit     # TOO-EARLY against the sandbox's own runs (window
                      # spans 0.32 day) -> rc=1; artifact written and
                      # then REMOVED: sandbox evidence is not shadow-week
                      # evidence, and evidence/live/ stays clean
python3 -m unittest factory.test.test_g4_tools -v   # 26 tests, OK
bash scripts/g4d-fixture-pr.sh --planted            # dry-run: prints the
                      # branch, the fake token (labelled FAKE), every
                      # --run command; touches nothing
make ci               # all green
```

## 3. Evidence

- `evidence/live/g4b-policy-equivalence-20261202-065601.json` — the one
  real artifact: 73/73 EQUIVALENT vs opa v1.4.0.
- Live board run (this turn): G4a OPEN / G4b PARTIAL / G4c OPEN / G4d OPEN,
  board OPEN, rc=1 — correct: only the equivalence gate is closed.
- Planted-fixture shape proven to trip the scanner: a generated fake
  `ghp_`+36 in a new-file diff → `factory.runner.scan` exits 1 ("1 high"),
  so the fixture PR will genuinely go RED when the operator pushes it.
- Toolchain smoke: both new modules ran end-to-end against real repo
  evidence (shadowaudit wrote + g4verify consumed a TOO-EARLY artifact;
  artifact then removed as sandbox-derived).

## 4. Known gaps / INCOMPLETE

- **G4a, G4b-shadow, G4c, G4d remain open by nature** — they close only
  with runs on real infrastructure and the calendar. `make g4-verify` says
  so, per item, with the command. This is the designed state, not a defect.
- **The smoke-test shadow artifact was removed, deliberately.** It proved
  the write/consume chain but was derived from sandbox simulation runs;
  leaving it would put simulation-shaped data in the evidence dir. The
  auditor's READY path is proven by the test matrix instead.
- **Everything here is still uncommitted** (no git identity in this
  sandbox, HEAD b795090). Committing is the operator's act — the last-mile
  doc's closing sequence includes the commit line.