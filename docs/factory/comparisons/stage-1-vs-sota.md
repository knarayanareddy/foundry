# Stage 1 vs. state of the art — comparison & improvement gate

**Date:** 2026-12-01 · **Scope:** forge-integration readiness built offline
(Stage 0 gate passed first: `stage-0-vs-sota.md`). Owner constraints for this
stage: no repo yet (everything must be push-ready), agent stays stubbed, Qodo
review bot already live on the owner's GitHub.

**What Stage 1 added:** Qodo review parser (`factory/runner/qodo.py`, fixture-
tested, fails loud), stuck-sweep automation (`runner sweep` + wired
`factory-stuck.yml`), telemetry hooks (usage in the result contract → run log +
state), `scripts/setup-repo.sh` (labels + ruleset + tickets, idempotent), the
3-ticket pack (`tickets/`), the ops runbook (`docs/factory/runbook.md`),
evidence mirroring onto tickets, and glob scope semantics (`fnmatch`).

## 1. Scorecard (deltas only — Stage 0 rows stay as rated there)

| # | SOTA pattern | Source | Rating | Evidence |
|---|---|---|---|---|
| 23 | Review parsing that fails loud, never guesses | Qodo review-on-head-SHA; RuleProof | **ahead** | parser maps known shapes (Critical→High), skips stale-commit reviews, `failed` + raw shape on unknown — the first live review becomes a contract test, not a crash |
| 24 | Stuck-job detection as automation | qodo-2026 scheduled job; community "stuck-detection" pattern | **parity→ahead** | age-based + lock-aware sweep (never sweeps under a live run), labelling-only, 4 tests; most participants' equivalents are manual lists |
| 25 | Cost/model telemetry hooks | frontier gap #5 (nobody ships it) | **ahead (seeded)** | `usage` in the result contract flows to run log + state.json; aggregation waits for a real agent (deferred, named) |
| 26 | Durable evidence for CI runs | lioramilbaum delivery docs; hackathon evidence rules | **ahead (new)** | run-log mirror comment on the ticket at finish — Actions workspaces are ephemeral; the forge copy is tied to the work item it describes |
| 27 | One-command repo setup | community rule-of-thumb (labels/protection manual everywhere) | **parity→ahead** | `setup-repo.sh` idempotent, with a manual-clicks fallback printed on API drift |
| 28 | Ticket pack ready before the factory runs | master plan "3 tickets" step | **parity** | 3 conforming tickets proposing genuinely new work (verified against current code — no re-implementations) |

## 2. Gaps found during this gate

**Fixed now:**
1. **Scope semantics drift** — `ticket-standard.md` promised "glob or path" but
   the runner matched exact strings only. Fixed: `fnmatch` matching + glob test +
   doc updated. (A ticket saying `pulse/*.py` would have refused every file.)
2. **Ephemeral CI evidence** — evidence written in an Actions workspace vanished
   with the job. Fixed: run-log mirror comment on the ticket (redacted at write
   time, already). Test pins the mirror.
3. **Stale review shape risk** — `review_for` previously raised
   `ForgeIntegrationError` unconditionally; now it parses and escalates loudly
   with notes, so the first live connection produces *information*, not a crash.

**Deferred (named stage + mechanism):**
| Deferral | Stage | Mechanism |
|---|---|---|
| Live review-shape validation | 1.1 (on repo creation) | first real review → fixture → parser extend (runbook §3) |
| Cost aggregation/KPIs over telemetry | 2 | `make kpi` over `evidence/runs/*/state.json` |
| Real-agent end-to-end | after owner adds credentials | ClaudeAgent path exists + is contract-tested; needs auth |
| Ruleset API shape drift | 2 | script prints manual fallback; governance §5 checklist |

## 3. Verdict

Stage 1 **passes**: the factory is now forge-ready in every dimension that can
be built and tested without a live repo, and every live-repo unknown has a
loud-fail path plus a named fix procedure. The two design bets that distinguish
it from participant runners — *never guess review state* and *evidence must
survive the machine that produced it* — are now code, not prose.
