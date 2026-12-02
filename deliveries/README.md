# deliveries/ — one delivery doc per shipped stage

The lioramilbaum pattern: every delivery gets a doc that says **what shipped,
how to verify it in two commands, where the evidence lives, and what is NOT
done**. Snapshot-only-when-changed; never regenerate history.

Format per delivery (`YYYY-MM-DD-<slug>.md`):

1. **What shipped** — the stage/scope in one paragraph.
2. **Verify** — exact commands + expected output (fresh-setup friendly).
3. **Evidence** — links into `evidence/`, commits, run logs.
4. **Known gaps / INCOMPLETE** — honest list with the named stage that closes
   each. (The hackathon explicitly sanctions INCOMPLETE-with-blocker; fabricating
   completeness is the only failure mode.)

Deliveries:

- [2026-12-01 — foundation (stages 0–2)](2026-12-01-foundation.md)
- [2026-12-01 — run wiring (agent install + reviewer adapters)](2026-12-01-run-wiring.md)
- [2026-12-01 — Stage 4A remainder (R8, R15, R16, R10-lite)](2026-12-01-stage-4a-remainder.md)
- [2026-12-01 — scope gate + agent credentials](2026-12-01-scope-gate-and-agent-credentials.md)
- [2026-12-01 — forge wiring + gate fidelity](2026-12-01-forge-wiring-and-gate-fidelity.md)
- [2026-12-01 — independent review](2026-12-01-independent-review.md)
- [2026-12-02 — platform transform (journal, ledger, budget, teams, auth, policy, profiles)](2026-12-02-platform-transform.md)
- [2026-12-02 — follow-ups (loop detection, OIDC, merge decision)](2026-12-02-followups-loop-oidc-merge.md)
- [2026-12-02 — G3 (bounded fan-out, evidence UI, tier-2 sandbox artifacts)](2026-12-02-g3-fanout-evidence-ui-sandbox.md)
- [2026-12-02 — G4 start (equivalence proof ran; live proofs staged for the operator)](2026-12-02-g4-live-verification-start.md)
- [2026-12-02 — G4 last-mile toolkit (board verifier, shadow auditor, fixture PR generator, last-mile doc)](2026-12-02-g4-last-mile-toolkit.md)
