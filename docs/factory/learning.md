# Learning loop (L6) — how the factory gets better

Frontier gap #1: the learn-loop is manual everywhere in the wild. This is the
cadence that makes it a *system* instead of a vibe. Thirty minutes, weekly.

## The weekly cycle

1. **One question.** From `make kpi`, `docs/factory/lessons.md`, review history,
   or a stuck-run postmortem, pick exactly **one** question. Examples:
   *"Why do fix rounds peak at round 1 for digest tickets but not server ones?"*
   *"Which gate fires most often, and is it earning its friction?"*
   *"Of the findings we disputed, what fraction were functional-defect claims —
   and did `main` prove us right?"* That last question is answerable because
   dispositions are data, not prose: every run writes them to
   `evidence/runs/<run>/state.json` under `dispositions` (finding type,
   severity, whether the reviewer supplied code, the round). Mine that file,
   not the run-log comments — `jq -r '.dispositions[] | [.type, .disposition,
   .has_suggested_code] | @tsv' evidence/runs/*/state.json` is the whole query.
2. **Candidate rule.** If the answer suggests a durable rule, draft it in
   `factory/rules/` using the rule format there (id, source lesson, enforcement
   location, adoption test). A rule without an enforcement location is a wish.
3. **Adopt or drop.** Either wire the rule (gate policy, playbook step,
   AGENTS.md house rule, CI check — with a test) or drop it with a one-line
   reason in the rule file. No third state.
4. **Measure next week.** Adoption = the enforcement test exists and passes.
   Rules unused for 4 weeks with no evidence of need get pruned (kept in
   `factory/rules/archive/` with the prune reason).

## Monthly: gate review

Re-read `factory/gates/quality-gate.md` against the lessons log and KPI table.
Update the **markdown first** (policy wins — see the gate's own header), then
re-sync `factory/runner/gates.py`; the cross-check test fails the build until
they agree. Any gate change touches `factory/**` → guarded path → human review.

## Seeded rules

The first three rules (R-001 empty input, R-002 head-move verification,
R-003 deny-list boundary) are distilled from `docs/factory/lessons.md` #7,
#13, #1 — the loop's first output, produced on day one instead of week one.

## What feeds the loop (inputs)

| Input | Where | Cadence |
|---|---|---|
| Run outcomes, KPIs | `evidence/runs/` via `make kpi` | weekly |
| Lessons | `docs/factory/lessons.md` | as they happen |
| Review findings + dispositions | `state.json` → `dispositions` (mined by type/severity/suggested-code) | per run |
| Stuck/escalated runs | `agent-stuck`/`agent-needs-help` tickets | as they happen |
| Telemetry (tokens/cost) | run logs (once a real agent runs) | weekly |
| Provenance (`agent.version`, `prompts.<stage>`) | `state.json` — which CLI build and which prompt text produced the outcome | weekly / on any regression |
| Agent decisions on guarded paths | `evidence/decisions/` (ASR exports) | monthly |
