# Foundry — a software factory that builds its own product

**Foundry** is one repository that is two things:

1. **Pulse** — a small team standup & incident-digest tool (Python, stdlib-only):
   ingest entries, generate digests, serve them behind token auth.
2. **The factory that builds Pulse** — a label-triggered agent runner with saved
   quality gates, playbooks, evidence trails, and governance. Tickets enter as
   template-conform issues; work leaves as reviewed, verified, **human-merged** PRs.

The factory is deliberately boring about the parts that must be boring (locks,
state machine, deny lists, gates) and aggressive about the parts that make agentic
delivery trustworthy: every claim is backed by an evidence artifact, every
"not done" is reported as such, and **no agent can merge anything — ever.**

## Quickstart

```bash
bash scripts/bootstrap.sh    # fresh-setup check: tests green + harness verified
make test                    # product + runner-harness + factory-tool tests, offline
make ci                      # lint + test + workflow checks
make simulate                # scripted factory runs -> evidence/runs/ artifacts
make monitor                 # synthetic Pulse checks -> evidence/monitoring/
make kpi                     # KPI table from evidence/runs/ (incl. cost per opened PR)
python3 -m factory.runner.runner replay <run-id>   # offline decision trace (journal + ledger)
make board                   # last 10 runs -> evidence/final/runs.html (untracked, on demand)
make eval                    # frozen eval cases: pass@1 + baseline drift (gates `make ci`)
make review                  # first-party review of the branch: findings + verdict (exit 1 = blocking)
make status-page             # evidence/final/status.html + evidence/report.html (untracked, on demand)
make protect-check           # is `main` protected as governance §5 says? (exit 1 = no)
make doctor                  # environment sanity (python, git, gh, tokens)
make dev                     # run Pulse locally (needs PULSE_API_TOKEN)
make ui                      # the machine room: 15 screens + audited jobs → http://localhost:8770
make dashboard               # read-only evidence server: runs, traces, evals, spend → :8765
```

The two HTML pages are generated, not committed: `make status-page` writes them
where you ask for them, and a build that wants one regenerates it.

Everything works offline; no API keys are required for tests or simulation.
Real-forge operation (GitHub + an agent CLI) is wired but gated behind the
`factory-run` workflow — see `docs/factory/governance.md` and the ops
`docs/factory/runbook.md` (empty repo → first factory-delivered PR).

## Repository map

| Path | What it is |
|---|---|
| `pulse/` | The product (stdlib-only Python: store, digest, auth, server, jobs) |
| `tests/` | Product unit tests |
| `factory/runner/` | The runner: label state machine, gates, forge, agent, git ops |
| `factory/runner/qodo.py` | Qodo review parser (fixture-tested, fails loud) |
| `factory/gates/` | Quality gate + ticket standard (markdown = policy, module = enforcement) |
| `factory/playbooks/` | Saved procedures: investigate, implement, resolve-findings, verify, ci-failure, security |
| `factory/kpi.py`, `factory/monitor.py` | Self-observation: KPI extraction, synthetic monitoring |
| `factory/rules/` | Mined rules with enforcement locations + adoption tests |
| `docs/factory/` | Pipeline diagram, governance, runbook, lessons log, learning loop, SOTA comparisons |
| `evidence/` | Run logs, states, monitoring records — the audit trail |
| `specs/` | Spec-layer contracts (L2); red contract tests in `tests/spec/` |
| `tickets/` | Starter ticket pack (template-conform, verified genuinely new) |
| `deliveries/` | One delivery doc per shipped stage (honest INCOMPLETE lists) |
| `scripts/setup-repo.sh` | One-shot: labels + protect-main ruleset + ticket import |
| `docs/factory/approval-workflow.md` | Qodo Workflows rule + guard + two-prediction experiment protocol |
| `deploy/` | Vercel plan: static status page ships; Pulse API honestly deferred |
| `.github/workflows/` | `ci` (every PR), `factory-run` (label trigger), `factory-stuck` (safety net), `monitor` (weekly cron) |

## How work flows (short version)

Owner opens a template-conform ticket → labels `ready-for-agent` → runner claims it
(one lock at a time) → Wisdom investigation (stops and asks on ≥2 design questions) →
implement on `agent/issue-N-…` (red test first) → local checks → push + PR →
review rounds (≤2 fix rounds, stall-detected, dispositions logged) → `agent-done` **or**
`agent-needs-help`. A human reads the evidence and merges. Full pipeline:
`docs/factory/pipeline.md`.

## Status

Stages 0–3 complete: product + runner harness + gates + governance (Stage 0);
forge-integration readiness — Qodo parser, stuck-sweep, telemetry, evidence
mirroring, setup script, ticket pack, runbook (Stage 1); self-observation —
KPIs, synthetic monitoring, learning loop, mined rules, spec layer, status page
(Stage 2); govern & ship prepared — approval workflow + guard protocol, deploy
plan (Stage 3); Stage 4A hardening (from the `factory-research` sweep):
injection red-team **invariance fixtures** (gate outcomes depend on artifacts,
never prose), **sealed-envelope acceptance checks** (GATE 3c — owner-written
checks the agent never sees), **review triage + disposition mining** (R8),
**tiered-gate vocabulary** (R15), **rollback transparency on every push** (R16)
and **per-run agent/prompt provenance** (R10-lite). Each stage is compared
against state-of-the-art practice in `docs/factory/comparisons/` before the next
starts. What remains needs a live repo and a real reviewer: first
factory-delivered PR (`docs/factory/runbook.md`), first live review-shape
validation, approval experiment, Arnica scan, Vercel deploy. The honest gap list lives in
`deliveries/2026-12-01-foundation.md`.

## License

MIT — see `LICENSE`.
