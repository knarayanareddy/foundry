# Playbook: investigate (GATE 1 — Codebase Wisdom pre-check)

Runs **before** any implementation. Goal: decide *what* to build and *how it fits*,
with source references — and know when the ticket isn't ready to build.

## Steps
1. Use Codebase Wisdom (Qodo Agentic Toolbox skill) to answer, for this ticket:
   - How do the relevant features work today? Where does the implementation live?
   - What existing code could be reused instead of written?
   - Which components/dependencies would be affected?
   - Would another implementation fit better given current architecture?
2. Demand source references (files, lines, PRs, commits). **Verify** every reference
   that would change your decision — open the file; Wisdom can be stale or wrong.
3. Distinguish **verified facts** from **assumptions**. List assumptions explicitly.
4. Write the investigation to `evidence/` (or the ticket comment) with the same
   structure the Wisdom submission template uses.

## Stop condition (the gate)
If **≥ 2 open design questions** remain that would change the approach
(`config.wisdom_max_open_questions`), the run **stops**: nothing is built, the ticket
gets `agent-needs-help` with the questions listed, and a human answers them.
A factory that guesses design questions is a factory that rewrites its own work.

## Output contract
`factory/.run/result.json` with `open_questions: [...]` (+ notes). The runner reads
this file; prose alone doesn't pass the gate.
