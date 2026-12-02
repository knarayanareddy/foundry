# R-016 — Policy decisions are data, evaluated deny-by-default, obligations are visible
- **Source:** platform transform §6 (OpenJCockpit's OPA pattern: every workflow
  start and tool call evaluated; unmapped API routes refused), 2026-12-02;
  `docs/factory/platform-transform.md`.
- **Rule:** decisions the factory makes about admission, stages, and pushes
  are evaluated from JSON policies (`factory/policy/*.json`) by a deterministic
  engine, and an unmapped context is DENIED ("no policy allows …"), never
  silently allowed — the `denyAll()` discipline applied to the factory's own
  decisions. Most-restrictive-wins (deny > escalate > allow); obligations from
  all matching rules are unioned and made visible (run-log line + ledger
  payload; guarded paths also ride the PR body per governance §3). The
  condition vocabulary is CLOSED and validated at load: a malformed policy
  file, unknown effect, or unknown condition key raises `PolicyError` at
  construction — never a silent skip that weakens a rule nobody noticed was
  gone. This is the OPA pattern without the OPA runtime (Rego needs a Go/JVM
  host; Foundry is stdlib Python): `when` conditions correspond to Rego
  expressions, and swapping in a real policy host later is a backend change
  behind the same `Decision` shape. The runner's hardcoded checks remain the
  fallback when no policy dir is configured, so nothing regresses.
- **Enforcement:** `factory/runner/policy.py` (PolicyEngine, Rule, Decision,
  closed CONDITION_KEYS) + `factory/policy/{admission,stages,paths,budget}.json`
  + `Runner.admit`/`_policy_stage`/push gate.
- **Adoption test:** `factory/runner/test/test_policy.py` (shipped policy set:
  template admission, stage allowlist, guarded escalation, merge-never;
  deny-by-default; malformed file/effect/key → PolicyError; most-restrictive
  wins; missing context key never allows).
- **Status:** adopted
- **Review:** 2026-12-02
