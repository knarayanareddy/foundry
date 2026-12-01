# R-001 — Empty input never crashes a digest
- **Source:** lesson #7 (docs/factory/lessons.md), 2026-12-01; DORA 2025 instability findings
- **Rule:** Any code path that consumes entries, digests, or aggregates must
  handle the empty case explicitly: return a human-readable note, never raise,
  never emit an empty section that looks like a bug.
- **Enforcement:** `pulse/digest.py` (empty-input note); `AGENTS.md` house rule 1
- **Adoption test:** `tests/test_digest.py` (empty-input case)
- **Status:** adopted
- **Review:** 2026-12-01
