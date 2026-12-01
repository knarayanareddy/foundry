# Quality gate (GATE 5) — the factory's definition of done

This file (`factory/gates/quality-gate.md`) is the policy source of truth.
`factory/runner/gates.py` encodes the same contract mechanically; if they ever
disagree, **this file wins** and the module is a bug.
A unit test (`factory/runner/test/test_gates.py`) fails if this file stops mentioning
the load-bearing terms.

## The gate

A run may report **done** (`agent-done`) only when ALL of the following hold:

1. **Findings:** every valid **High** or **Medium** finding — of **every category and
   finding type** (Bug, Rule violation, Requirement gap) — is resolved. A finding is
   resolved when it carries a clearing disposition:
   - `fixed` — valid; corrected with a failing test first, verified by rerun checks; or
   - `disputed` — not valid; the dispute records concrete evidence (code references,
     repro attempts, ticket text). Disputes without evidence are invalid.
2. **Low findings are flagged, never silently fixed or dismissed.** They are listed in
   the done-summary for human attention.
3. **Verification:** relevant checks ran and passed (local checks before push, CI on the
   head), and a **completed** Qodo review covers the **current head commit**. Skipped,
   pending, timed-out, or failed reviews are recorded states — a run never treats a
   missing review as a clean one.
4. **Stall rule:** a fix round that produces no diff is a stall. The run escalates
   (`agent-needs-help`) immediately — it never burns rounds on a loop that isn't moving.
5. **Cap rule:** at most **2 fix rounds** (script-counted, recorded per checked commit).
   Cap reached with blockers remaining → `agent-needs-help` listing them.
6. **Investigation rule (GATE 1):** if the Wisdom pre-check surfaces **≥ 2 open design
   questions**, nothing is built; the run stops and asks.
7. **Scope rule (GATE 2):** when a ticket lists `## Allowed files`, any change outside
   that list stops the run before push. A finding whose fix would breach the ticket gets
   a threaded reply naming the conflict — no change.
8. **Checks rule:** local checks failing block the push; CI red blocks "done" and routes
   to `factory/playbooks/ci-failure.md`. Checks are never weakened to turn a build green.
9. **Main-moved rule:** if `main` moves during a run, the run aborts rather than open a
   stale-base PR.
10. **Commit-claim rule:** an agent's `committed` claim is verified by branch-head
    movement — the build and every fix round must move the head. A claimed commit with
    an unmoved head is treated as uncommitted and stops the run before push. A PR whose
    head equals base is indistinguishable from an empty PR; uncommitted or unpushed work
    is not evidence.
11. **Sealed-acceptance rule (GATE 3c):** when a ticket has sealed acceptance checks
    (`evidence/sealed/ticket-<N>.txt`), every command in it must exit 0 after the local
    checks and after every fix round, before anything is pushed. Their contents and
    output are never shown to the agent, never logged, and never posted — only
    pass/fail and the line number. A failure blocks the push and escalates; an
    unreadable sealed file fails closed. A ticket with no sealed file proceeds
    normally (the check is optional per ticket).

## Anti-gaming clause

Never disable findings, lower severity, dismiss valid issues, or narrow the gate to a
single category/type in order to make a run (or a PR) qualify. `needs-info` does NOT
clear a blocker: an unresolved question at or above threshold means the task is
reported **not done**, with the blocker explained.

## When the gate cannot be met

The agent reports **not done** (`agent-needs-help`) with: what remains open at/above
threshold, what was verified, what is blocked, and what it needs from the human.
Reporting "not done" honestly is a passing grade; reporting "done" without evidence
is the failure mode this gate exists to prevent.

## Humans

Merge is always human (server-side rulesets enforce it; the runner has no merge path).
Guarded paths (see `docs/factory/governance.md`) require human review even when the
gate is met. Low findings, disputes, and escalations are human decisions by design.
