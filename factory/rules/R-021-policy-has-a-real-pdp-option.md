# R-021 — The policy engine can be a real PDP, and the PDP must answer or the answer is no
- **Source:** gap-closure plan 06 (gap 2): Foundry's stdlib PolicyEngine
  (R-016) is the source of truth, but organizations with OPA invested ask
  for the same decisions at the same enforcement points. The APM-fork
  pattern (policy as code, evaluated per call) is the model; the
  equivalence harness is the guarantee. Adopted 2026-12-02.
- **Rule:** policy evaluation has three backends as a profile choice:
  `json` (stdlib, default), `opa` (the `opa` CLI as a PDP over one generic
  Rego evaluator fed validated JSON rules per call — the JSON files remain
  the source of truth, Rego never forks them), and `shadow` (json decides,
  opa is asked, disagreements are ledger evidence). The PDP is consulted
  per decision; if it cannot answer (binary missing, non-zero exit,
  unparseable output, a decision missing any of effect/reasons/obligations/
  matched), the answer is DENY with the failure named — fail closed, never
  fail open. The equivalence matrix (json vs opa over the shipped policy
  files) is a test threshold, not a vibe.
- **Enforcement:** `factory/runner/policy_opa.py` (OpaBackend,
  ShadowBackend, build_policy_backend, decisions_agree, fail-closed
  decision parsing) + `factory/runner/rego/foundry.rego` (the generic
  evaluator; compiles under OPA v1.4) + `runner.py` wiring
  (`_drain_policy_disagreements`, admission refusal when the PDP is dead) +
  profile keys `policy_backend`, `opa_binary` (preflight demands the binary
  for opa/shadow).
- **Adoption test:** `factory/runner/test/test_policy_opa.py` (24 tests:
  decision parsing incl. missing-key fail-closed; the failure-mode battery
  — dead binary, junk stdout, dict-as-stdout; admission refusal before any
  stage entry; shadow drift with a fail-closed opa decision and
  `opa_error=None`; the 73-case equivalence matrix at threshold 70,
  skip-guarded on `$FOUNDRY_OPA`/`opa` on PATH).
- **Status:** adopted
- **Review:** 2026-12-02
