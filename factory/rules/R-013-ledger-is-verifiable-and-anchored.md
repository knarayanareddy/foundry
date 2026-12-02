# R-013 — Decision evidence is hash-chained, verifiable, and anchored to the ticket
- **Source:** platform transform §2 (OpenJCockpit+ G10 hash-chained ledger),
  2026-12-02; `docs/factory/platform-transform.md`.
- **Rule:** every DECISION of a run (admission, gate verdicts, scope
  violations, budget exhaustion, policy denials, pushes, PR opening,
  dispositions, finish outcome) is appended to `evidence/runs/<run>/ledger.jsonl`
  as a chained entry, and the head file (`ledger.head`: count + last hash) is
  updated atomically after every append. The finishing ticket comment anchors
  the head hash — the forge is the durable copy, so truncating or re-chaining
  the local ledger leaves a visible divergence from the anchor. The honest
  claim is tamper-EVIDENT, not tamper-proof: on a writable filesystem an
  attacker can edit two files consistently; the anchor makes that costly and
  visible, which is exactly the governance §2b standard.
- **Enforcement:** `factory/runner/ledger.py` (Ledger, verify_ledger, CLI
  `python3 -m factory.runner.ledger verify|head`) + `RunLog.ledger_event` +
  decision-point appends across `runner.py` + head anchor in `_finish` +
  `make verify-ledger RUN=<run>`.
- **Adoption test:** `factory/runner/test/test_ledger.py` (chained verify,
  edit detection, truncation + rechain detection, CLI exit codes) +
  `test_evidence_wiring.py::test_finish_comment_anchors_the_ledger_head`.
- **Status:** adopted
- **Review:** 2026-12-02
