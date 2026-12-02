# R-014 — Runs meter their token budget and stop at the ceiling
- **Source:** platform transform §3 (OpenJCockpit+ G3 budget meter; the sim's
  documented failure: 412k tokens burned against a 3600 s timeout with no
  meter), 2026-12-02; `docs/factory/platform-transform.md`.
- **Rule:** every agent stage's reported usage (`AgentResult.usage`:
  `input_tokens`, `output_tokens`, optional `cost_usd`) is charged to the
  run's `Budget` before the next stage starts. A checkpoint runs BEFORE
  wisdom, build, and every fix round: `exceeded` finishes the run
  (`agent-needs-help`, "budget exhausted", nothing further charged); `warn`
  (default ≥80% of the ceiling) logs and continues. The snapshot lands in
  `state.json` (`budget`) and warn/exceeded are ledger entries. Default is
  unlimited (backward compatible); profiles set the ceiling (120k, the sim's
  `BUDGET` constant). Honest limits, named not papered over: reported usage
  only (an under-reporting agent is under-counted — the ledger records what
  was reported); no per-tool-call loop detection (Foundry's agent boundary is
  per-stage; streaming tool calls is future work under R11) — the ceiling,
  the stall detector, and the head-moved checks cover the failure mode at
  run granularity.
- **Enforcement:** `factory/runner/budget.py` (Budget, checkpoint, charge) +
  `Runner._budget_allows/_charge_budget` at the three agent-stage sites +
  `RunnerConfig.token_budget` / `deploy/profiles/*.json`.
- **Adoption test:** `factory/runner/test/test_budget.py` (accumulation, warn
  threshold, hard stop, garbage telemetry → zero not crash, unlimited
  default) + `test_evidence_wiring.py::BudgetWiringTests` (stage never
  charged after exhaustion, nothing pushed, no PR).
- **Status:** adopted
- **Review:** 2026-12-02
