# R-007 — An unknown CI verdict is not a pass
- **Source:** independent review 2026-12-01 (F8), `deliveries/2026-12-01-independent-review.md`;
  the old mapping treated `CANCELLED` as green because it only listed three
  failure conclusions and let everything else fall through.
- **Rule:** Map CI state through an explicit allow-list. Green is
  `SUCCESS | PASSED | NEUTRAL | SKIPPED | COMPLETED`; red includes `CANCELLED`,
  `ACTION_REQUIRED`, `STARTUP_FAILURE`, `TIMED_OUT`; everything else — including
  an empty rollup and any conclusion nobody has seen yet — is `pending`, which
  escalates to a human.
- **Enforcement:** `factory/runner/forge.py::classify_ci_checks`, used by
  `GhForge.ci_status`.
- **Adoption test:** `factory/runner/test/test_gfforge.py::CiClassificationTests`
  (+ the `ci_status` mapping cases)
- **Status:** adopted
- **Review:** 2026-12-01
