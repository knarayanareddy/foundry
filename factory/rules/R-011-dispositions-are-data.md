# R-011 — A disposition is recorded as data, not as prose
- **Source:** roadmap R8 (Phase 4A), disposition-mining for rules;
  `deliveries/2026-12-01-stage-4a-remainder.md`.
- **Rule:** Every decided finding is written to `state.json` under
  `dispositions` with the fields the mining pass needs — `disposition`, `type`,
  `severity`, `has_suggested_code`, `round`, `title`. A disposition that exists
  only as a sentence in a run log cannot be counted, so the weekly cycle in
  `docs/factory/learning.md` could never answer "how often do we dispute a
  functional-defect claim and turn out right?". Re-deciding a finding overwrites
  the entry: the log records what we now believe.
- **Enforcement:** `runner._record_dispositions` (called from the GATE 5 fix
  loop); the finding triage order it feeds is `runner.triage_order`
  (`resolve-findings.md` §"Triage order").
- **Adoption test:** `test_runner.py::DispositionLogTests`, `::TriageOrderTests`,
  `test_qodo.py` suggested-code cases
- **Status:** adopted
- **Review:** 2026-12-01
