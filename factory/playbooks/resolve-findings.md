# Playbook: resolve-findings (GATE 5 fix rounds)

Used by the runner's fix rounds and by humans closing Qodo review loops (Review
Resolver skill on PRs; local Review skill on uncommitted code).

## Steps
1. Retrieve the findings for the **current head commit** (a review of an older commit
   is not evidence about the current code).
2. For **each** finding, investigate against the code + the ticket:
   - Reproduce or trace the reported path. Is it real? Is it handled elsewhere?
     Is it unreachable? Is it a misunderstanding of a deliberate convention?
3. Classify and record a **disposition** for every finding:
   - `fixed` — valid; correct it with a **failing test first**; rerun checks.
   - `disputed` — not valid; record concrete evidence (code refs, repro attempts,
     ticket text). A dispute without evidence is invalid and reopens.
   - `needs-info` — cannot be resolved from available evidence; ask precisely.
     **`needs-info` does not clear the gate** — the run reports not-done with the question.
4. Stay inside the ticket: a finding whose fix would breach **Acceptance criteria /
   Must not break / Allowed files** gets a threaded reply naming the conflict — and
   **no change**.
5. Low findings: **flag them in the summary; do not fix, do not dismiss** (gate rule).
6. Re-run checks; the runner pushes and re-reviews. Rounds are capped (default 2) and
   stall-detected (no diff ⇒ escalate).

## Never
- Never bulk-fix without per-finding investigation.
- Never weaken a check, disable a finding, or downgrade severity to pass a gate.
- Never treat a skipped/pending/timeout review as clean.

## Output contract
`result.json` with `dispositions: {"<finding-id>": "fixed|disputed|needs-info"}` and
`changed_files`. The runner applies dispositions and recomputes blockers.
