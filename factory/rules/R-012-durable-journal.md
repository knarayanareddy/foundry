# R-012 — Every run leaves a durable, chained journal
- **Source:** platform transform §1 (OpenJCockpit+ G1 durable journal),
  2026-12-02; `docs/factory/platform-transform.md`.
- **Rule:** every run appends each stage line and state change to
  `evidence/runs/<run>/journal.jsonl` as a hash-chained event (`seq` +
  `prev_hash` + sha256 over canonical JSON, genesis `0*64`), flushed per
  line. A crash leaves a readable trail and a `resume_point()`; a torn tail
  is preserved as `journal.jsonl.corrupt-*`, never silently dropped. The
  journal is ADDITIVE evidence: if it cannot be written the run logs a
  warning and continues — evidence integrity is never a new way for runs
  to die. `state.json` remains the snapshot/source of truth for the KPI
  pass; the journal answers "what happened between the two writes?".
- **Enforcement:** `factory/runner/journal.py` (Journal, read_journal,
  verify_chain) + `RunLog.line/record` journal hooks in
  `factory/runner/runner.py`.
- **Adoption test:** `factory/runner/test/test_journal.py` (chain integrity,
  edit/drop detection, resume point, torn-tail preservation) +
  `test_evidence_wiring.py::test_happy_run_leaves_verifiable_journal_and_ledger`.
- **Status:** adopted
- **Review:** 2026-12-02
