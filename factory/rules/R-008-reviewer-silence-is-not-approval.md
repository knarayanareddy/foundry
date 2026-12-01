# R-008 — Reviewer silence is not approval
- **Source:** live run 2026-12-01 (`deliveries/2026-12-01-run-wiring.md`); the
  repo's bots publish to `/issues/<n>/comments` and skip notices, so a
  review-endpoint-only read found nothing, and a "no objection" read of that
  emptiness would have manufactured a clean review.
- **Rule:** A review verdict exists only when a reviewer said something about
  **the pushed head SHA**. A skip notice, an in-flight status, a stale SHA, a
  reviewer that never ran, or a body the adapter cannot parse all yield
  `skipped` / `pending` / `failed` — never `completed` with zero findings.
  Findings that are known to exist but cannot be enumerated are `failed`.
- **Enforcement:** `factory/runner/reviews.py::review_for_head` (priority
  Qodo → Codex → CodeRabbit, per-adapter SHA binding, `codex` requires an
  explicit `has_any_findings: false`), called by `GhForge.review_for`, which
  fetches all three payloads.
- **Adoption test:** `factory/runner/test/test_reviews.py` (skip→`skipped`,
  running→`pending`, stale SHA ignored, findings-without-detail→`failed`,
  unparseable→`failed`) + `test_gfforge.py::test_all_three_payloads_are_requested`
- **Status:** adopted
- **Review:** 2026-12-01
