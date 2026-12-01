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
