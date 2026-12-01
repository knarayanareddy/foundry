# Stage 3 vs. state of the art — comparison & improvement gate

**Date:** 2026-12-01 · **Scope:** L5 govern & ship, prepared offline: approval
workflow (Qodo Workflows rule + guard + two-prediction experiment protocol),
deploy plan (static status page now, Pulse API honestly deferred), pipeline
diagram updated with the approval step. Stage 0–2 gates passed first; their
rows stand.

**Constraint honored:** every item that *requires* the live repo (portal
activation, the experiment itself, Arnica scan, Vercel deploy) is delivered as
configuration + protocol + checklist, marked pending — never as a claimed
accomplishment. The hackathon sanctions INCOMPLETE-with-blocker; the gate below
is what makes the INCOMPLETE honest.

## 1. Scorecard (deltas only)

| # | SOTA pattern | Source | Rating | Evidence |
|---|---|---|---|---|
| 35 | Forge-side approval as a *guard*, not just a label | Qodo Workflows (Day-14 ask); challenge review §asks | **ahead (protocol)** | `docs/factory/approval-workflow.md`: rule config, guard on `factory/**` with precedence rationale, experiment protocol with timestamped predictions, "never weaken the gate to make a prediction match" rule |
| 36 | Prediction-before-observation as verification | expectation-verification method (master plan #12) | **ahead** | P1/P2 table format: predictions committed *before* reviews complete; skipped-review trap documented; observation recorded in `evidence/approval/` |
| 37 | Deploy that admits what it can't do | frontier honesty norm | **ahead** | `deploy/README.md`: static status page ships (real, regenerates at build); Pulse API deferred with three named options and effort estimates — no fake serverless SQLite deploy |
| 38 | Diagram honesty | Day-14 ask ("update the diagram with the approval step") | **parity** | GATE 6b added to `pipeline.md` *marked* "configured, awaiting live repo" — the diagram shows unobserved steps only with that label |

## 2. Gaps found during this gate

**Fixed now:**
1. **`Qodo approved` label missing from setup script** — the approval rule
   needs the label to exist; added to `setup-repo.sh` (with pointer to the
   approval doc). Without this, activation step 1 would have been a manual
   surprise.
2. **Diagram/policy desync risk** — pipeline.md had no approval step while
   governance.md §5 and the challenge asks did. Added GATE 6b with explicit
   "runner never waits for or acts on the label" (no approved⇒merge path, ever).

**Deferred (named stage + mechanism):**
| Deferral | Stage | Mechanism |
|---|---|---|
| Portal rule + guard activation | 1.1 (repo exists) | approval-workflow.md §5 checklist (~10 min owner) |
| Two-prediction experiment | 1.1 + first two PRs | protocol §3; evidence file template named |
| Vercel deploy | 1.1 | deploy/README.md; `vercel --prod` or dashboard import |
| Arnica scan | 1.1 | `evidence/security/` process (Stage 2); scan-only first |

## 3. Verdict

Stage 3 **passes as preparation**: everything buildable offline is built and
committed; everything requiring the live repo has a checklist, a protocol, and
an honest pending marker. The stage-3 deliverable is not "deployed" — claiming
that offline would violate the evidence discipline this gate exists to protect.
The remaining path to a demo-able submission is exactly the runbook
(`docs/factory/runbook.md`) plus approval-workflow §5 plus deploy README — all
owner actions, all ≤ 1 hour total.
