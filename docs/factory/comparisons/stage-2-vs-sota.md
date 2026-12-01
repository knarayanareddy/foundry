# Stage 2 vs. state of the art — comparison & improvement gate

**Date:** 2026-12-01 · **Scope:** the self-observation layer — KPIs, learning
loop, mined rules, spec layer, synthetic monitoring, status page, delivery-doc
convention. Stage 0 and Stage 1 gates passed first (`stage-0-vs-sota.md`,
`stage-1-vs-sota.md`); their rows stay as rated there.

**What Stage 2 added:** `factory/kpi.py` (evidence → KPI table, JSON mode);
`factory/monitor.py` + `monitor.yml` (synthetic checks, self-check or remote
mode, weekly cron, evidence records); `docs/factory/learning.md` +
`factory/rules/` (weekly learn loop, adopt-or-drop discipline, 3 seeded rules);
`specs/digest-idempotency/` (the spec→plan→tasks layer, with red tests under
`tests/spec/` kept outside the green suite by design); `scripts/status_page.py`
(self-contained HTML status); `deliveries/` + `evidence/security/` +
`evidence/decisions/` conventions; CI extended with kpi + monitor steps.

## 1. Scorecard (deltas only)

| # | SOTA pattern | Source | Rating | Evidence |
|---|---|---|---|---|
| 29 | The factory measures itself | frontier gap #2 (nobody does) | **ahead** | `make kpi`: pass rate, intervention rate, fix-round distribution, findings, telemetry totals — computed from artifacts, unreadable evidence counted as absent (3 tests) |
| 30 | Synthetic monitoring of the product | lioramilbaum "synthetic monitoring"; Day-20 plan | **parity→ahead** | 7 real HTTP checks incl. auth-boundary negative cases; remote mode via env var; records in `evidence/monitoring/`; wired into CI and a weekly cron |
| 31 | Spec-driven development with a real spec | master plan L2; SDD research | **parity→ahead** | spec→plan→tasks with acceptance criteria; plan takes a position on the open question; red tests committed with the spec (red-by-design, outside the green suite) |
| 32 | Learning loop as a cadence, not a doc | frontier gap #1 (manual everywhere) | **ahead** | weekly cycle: one question → candidate rule → adopt-or-drop with enforcement location + test → prune after 4 unused weeks; 3 rules already mined from lessons |
| 33 | Rule mining with adoption tests | RuleProof pattern | **parity→ahead** | rules carry source lesson, enforcement file, and the exact test that fails on violation — a rule without a test is a wish, by format |
| 34 | Status page / delivery docs | lioramilbaum patterns | **parity** | self-contained status HTML (zero external refs, renders in sandboxed viewers); delivery-doc format with honest INCOMPLETE table |

## 2. Gaps found during this gate

**Fixed now:**
1. **Red tests would break green CI** — the first draft of the spec's contract
   tests sat in `tests/` and failed `make ci`. Fixed: `tests/spec/spec_*.py`
   naming + explicit `make spec-tests` target; the green suite stays green and
   the contract stays enforced-on-demand. (The mistake and the fix are recorded
   as a lesson — the loop works on its own authors.)
2. **Telemetry was invisible** — hooks existed from Stage 1 but no consumer.
   Fixed: KPI sums tokens/cost across runs; simulate now emits telemetry so the
   pipeline is demonstrably end-to-end.
3. **No consumer of evidence in CI** — fixed: `ci.yml` runs `make kpi` and
   `make monitor` every push; a broken monitor fails CI, not just a dashboard.

**Deferred (named stage + mechanism):**
| Deferral | Stage | Mechanism |
|---|---|---|
| Vercel deployment of Pulse | 3 | adapter + `vercel.json`; live page after push (owner action) |
| Rule adoption beyond seeds | ongoing | weekly cycle (`learning.md`) — first candidate from first KPI review |
| Cost KPIs on real numbers | 1.1+ | needs a real agent; format ready |
| Monitor alerting beyond CI failure | 3 | GitHub Issues via the runner's forge (labelling path exists) |

## 3. Verdict

Stage 2 **passes**: the factory now observes itself end-to-end — evidence →
KPIs → status page → learning loop — with zero credentials and zero network,
and the two things participants never ship (self-measurement, a learning
cadence) are working code and a scheduled workflow rather than prose. The
green-suite discipline is stronger than baseline: even the *contract tests for
unimplemented features* are isolated so `make ci` stays a truthful signal.
