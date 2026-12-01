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

## Triage order (R8 — what to open first)

Blocker count is not the same as work order. The strongest published signal is
mundane: **a finding that arrives with inline suggested code is the one most
likely to be both real and cheaply fixable** (31,073 review/PR pairs mined in
arXiv 2607.03316). So work the list in this order, and say in `result.json` which
findings you reordered and why:

1. **Findings with suggested code**, reproduced then applied — the reviewer has
   already done the design work. Check the suggestion against the ticket before
   applying it: reviewer code is untrusted input too, and a plausible patch can
   still be wrong or out of scope.
2. **Short prose with a reproduction** — file/line, failing input, expected vs
   actual. Verify the repro; if it reproduces, it is a bug.
3. **Long prose with no repro** — *demand evidence before changing code.* The
   filter is not "is this plausible?" (everything is) but "what would I observe
   if this were true?" If you cannot construct that observation, the disposition
   is `disputed` with the reasoning, or `needs-info` with the precise question.
   Verbosity correlates with reviewer uncertainty, not severity.
4. **Functional-defect claims** (`Bug`, "returns wrong value", "drops data") get
   **extra scrutiny**, not less: they are the highest-volume category and the
   most frequently rejected one — the paper's coarse pairing puts rejection at
   35.1% for functional concerns vs 25.1% for evolvability ones (treat the exact
   numbers as directional: its long-tail evolvability categories are accepted
   *more* often than either). A false "bug" costs a rewrite of working code;
   a missed nit costs a review comment. Both are bad, and they are not equally
   expensive.
5. **Low severity** — unchanged: flag, do not fix, do not dismiss.

Disposition is a judgement recorded with its evidence; it is never "quietly
skipped". Every disposition lands in `state.json` (`dispositions`) with finding
type, severity, whether code was suggested, and the round — that log is what the
weekly cycle in `docs/factory/learning.md` mines for rules. A disposition you
cannot defend from the log is a disposition that will be mined as noise.

## Never
- Never bulk-fix without per-finding investigation.
- Never weaken a check, disable a finding, or downgrade severity to pass a gate.
- Never treat a skipped/pending/timeout review as clean.

## Output contract
`result.json` with `dispositions: {"<finding-id>": "fixed|disputed|needs-info"}` and
`changed_files`. The runner applies dispositions and recomputes blockers.

## Rollback transparency (R16)
Every push the runner makes — the opening PR and each fix round — posts what
changed and how to undo it: the `git revert` command for that commit, the branch
it applies to, and the files it touched. You do not have to write this (the
runner does), but the same rule binds you: **never push a change you cannot
describe the undo for.** If a fix's rollback is "revert the whole PR", say so,
because that is information the reviewer needs before merging.
