# Delivery — Foundry foundation (Stages 0–3 + 4A)

**Date:** 2026-12-01 · **Scope:** everything below is in `main` at the time of
writing; commits listed under Evidence.

## What shipped

One repository that is a product and the factory that builds it:

- **Pulse** (product): stdlib-only standup/digest tool — SQLite store, empty-safe
  digest builder, fail-closed token auth, HTTP surface, seed/digest jobs.
- **Factory harness**: label state-machine runner (owner-only admission, wisdom
  stop, scope + glob checks, commit-claim verification, capped stall-detected fix
  rounds, protected pushes, redaction, stale-lock takeover, stuck sweep, run-log
  evidence mirrored to tickets, telemetry hooks, **no merge path anywhere**);
  Qodo review parser (fixture-tested, fails loud); markdown-as-policy gates with
  cross-check tests; six playbooks; governance + lessons + learning loop; mined
  rules; KPI extraction; synthetic monitoring; CI (lint/test/simulate/kpi/
  monitor/doctor); repo setup script; runbook; 3-ticket starter pack; spec layer
  with the first spec-backed feature plan; approval-workflow protocol (Qodo
  Workflows rule + guard on `factory/**` + two-prediction experiment); deploy
  plan (static status page via Vercel; Pulse API deferred with named options).
- **Stage 4A hardening** (output of the `factory-research` sweep): injection
  red-team fixtures pinning the invariance property (same artifacts +
  different prose ⇒ same outcome; `merge_attempts` stays 0), and sealed-envelope
  acceptance checks (GATE 3c: owner-written commands, never prompted, contents
  and output never logged, fail-closed, re-run after every fix round).

## Verify (fresh setup, two commands)

```bash
bash scripts/bootstrap.sh   # tests green + harness verified
make ci                     # lint + 118 tests + simulate + kpi + monitor + doctor
```

Expected: all green, zero network, zero credentials.

## Evidence

- Simulated runs: `evidence/runs/run-issue-{7,8,9}-*/` (happy path w/ fix round
  → done; refusal; wisdom stop) + `evidence/monitoring/check-*.json`.
- Stage comparisons (the SOTA gates): `docs/factory/comparisons/stage-0-vs-sota.md`,
  `stage-1-vs-sota.md`, `stage-2-vs-sota.md`, `stage-3-vs-sota.md`.
- Pipeline: `docs/factory/pipeline.md` · Governance: `docs/factory/governance.md` ·
  Lessons: `docs/factory/lessons.md` (15) · Rules: `factory/rules/`.

## Known gaps / INCOMPLETE (honest list)

| Gap | Closing stage |
|---|---|
| No live forge run (repo not created yet) | Stage 1.1 — runbook §1–4, ~10 min of owner actions |
| Real agent not wired to credentials (stubbed by owner choice) | when owner adds Claude Code auth / API key |
| Qodo parser validated on fixtures, not live review shapes | first live review (runbook §3) |
| Qodo approval rule + guard not activated; experiment not run | `docs/factory/approval-workflow.md` §5 checklist, post-repo |
| Arnica security scan | first scan post-repo (`evidence/security/` process ready) |
| Deployment (Vercel) | static config ready in `deploy/`; dashboard import or `vercel --prod` (owner action) |
| Cost telemetry aggregation over real runs | needs real agent; hooks + KPI path exist |
