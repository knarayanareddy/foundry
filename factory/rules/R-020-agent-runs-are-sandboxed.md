# R-020 — Agent runs are sandboxed; the stronger the tier, the stricter the scrub
- **Source:** gap-closure plan 06 (gap 8): git worktrees isolate the
  workspace but not the process; the Cognition/OpenJCockpit analyses both
  treat "the agent cannot touch what it does not hold" as the baseline.
  Adopted 2026-12-02.
- **Rule:** agent execution has declared sandbox tiers. Tier 1
  (`worktree`, default): isolated checkout + optional ulimit-style resource
  limits (`sandbox_cpus`/`sandbox_mem`), credentials withheld (R-005).
  Tier 2 (`docker`): container isolation — and tier 2 REQUIRES credential
  scrubbing and an explicit image; the combination is refused loudly at
  construction, not defaulted quietly. An unknown tier name is an error,
  never a fallback to "whatever runs".
- **Enforcement:** `factory/runner/sandbox.py` (VALID_SANDBOXES,
  validate_limits, SandboxError) + `ClaudeAgent.__init__` (tier validation,
  the docker-requires-scrub refusal) + profile keys `sandbox`,
  `sandbox_image`, `sandbox_mem`, `sandbox_cpus`, `sandbox_limits`.
- **Adoption test:** `factory/runner/test/test_sandbox.py` (tier validation;
  docker-without-scrub and docker-without-image refused at construction;
  limits validation) + routing/wiring tests asserting the tier reaches the
  spawn path.
- **Status:** adopted
- **Review:** 2026-12-02
