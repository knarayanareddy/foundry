# Factory pipeline (living diagram)

> This file is the canonical description of how a ticket becomes a merged PR.
> Code is `factory/runner/`; policy is `factory/gates/`; procedures are
> `factory/playbooks/`. When they disagree, the markdown gates win (and the code
> is a bug — that's what the gate tests enforce).

## The gates

```
 TICKET                    GATE 0  admission
 (owner-opened,            owner-only? template sections? size = 1 branch?
  template-conform)        refusal -> agent-needs-help, nothing built
      |  label: ready-for-agent
      v
 RUNNER CLAIM              GATE 0b concurrency
 (single runner.lock;      stale lock (>1h) taken over; fresh lock -> "locked"
  claim comment on ticket)
      |
      v
 INVESTIGATE               GATE 1  wisdom pre-check
 (Codebase Wisdom:         >= 2 open design questions -> agent-needs-help.
  how it fits, what        NOTHING is built on guesses. Stop = pass.
  to reuse, what breaks)
      |
      v
 IMPLEMENT                 GATE 2  build + scope
 (red test first;          Allowed-files breach -> stop pre-push.
  commit only,             Claimed commit with no head move -> agent-needs-help.
  never push/merge)
      |
      v
 LOCAL CHECKS              GATE 3  verify locally
 (make test/lint)          Red checks -> NO push, escalate.
      |
      v
 SEALED ACCEPTANCE         GATE 3c sealed envelope (optional)
 (evidence/sealed/         Owner-written commands the agent NEVER sees;
  ticket-N.txt)            contents/output never logged. Any failure ->
                           NO push, escalate. Re-run after fix rounds.
      |
      v
 PUSH + PR                 GATE 3b protected push
 (branch agent/issue-N-*;  push refused for protected refs (main/HEAD),
  Closes #N, criteria      and for non-conforming branch names.
  checklist, evidence)
      |
      v
 REVIEW ROUNDS             GATE 4  Qodo review on head SHA
 (CI green + completed     pending/red-CI/skipped/timeout/failed ->
  review covering head)    agent-needs-help (red CI -> ci-failure.md).
      |                    A missing review is NEVER treated as clean.
      v
 FIX ROUNDS                GATE 5  resolve-findings (<= 2 rounds)
 (per-finding dispositions  fixed / disputed-with-evidence / needs-info.
  fixed = red test first)   Low findings: flagged, not touched.
                           No diff in a round = stall = escalate.
                           No commit in a round = escalate (head must move).
                           Cap reached with blockers -> agent-needs-help.
      |
      v
 DONE                      GATE 6  human merge
 (agent-done + evidence    LOW findings listed for the human.
  summary + flagged lows)  THE RUNNER HAS NO MERGE PATH. Server-side
      |                    rulesets make merging a human act, regardless
      v                    of prompts or bugs.
 QODO APPROVAL             GATE 6b forge-side confirmation
 (Qodo Workflows rule:     [CONFIGURED, AWAITING LIVE REPO — the runner
  clean review outside     neither waits for nor acts on this label]
  guarded paths ->         guard on factory/** blocks the label even on
  "Qodo approved" label)   clean PRs; two-prediction experiment pending
      |                    (docs/factory/approval-workflow.md)
      v
 HUMAN MERGE + DEPLOY      GATE 7  release
 (squash-merge, human)     guarded paths need human review even when
                           the gate is met (governance.md); deploy per
                           deploy/README.md (static status page today)
```

## Label state machine

```
                     (owner applies)
   [open] ──────────────────────────────► [ready-for-agent]
                                              │ runner claims
                                              ▼
                                        [agent-working] ──► (runner dies, lock
                                              │              goes stale > 1h)
            ┌─────────────────────────────┬───┴───────────────┬────────────────┐
            ▼                             ▼                   ▼                ▼
      [agent-done]                [agent-needs-help]    [agent-stuck]    [resume-needed]*
   gate met, evidence          design questions,      unexpected        no lock + still
   attached, human merges      cap reached, stall,    runner error      agent-working:
                               scope conflict,        (bug in the       re-label ready-for-agent
                               red CI                 factory itself)   to resume; state is
                                                                        reconstructed from
                                                                        labels + run logs
```

`*` resume-needed is a reported state, not a forge label in v1: the runner lists it
in its tick output and comments on the ticket. Cold-start safety: all state lives in
labels + `evidence/runs/`, never in runner memory.

## The observation loop (Stage 2)

The factory watches itself; the loop consumes what it produces:

```
 evidence/runs/*  ──►  factory/kpi.py  ──►  KPI table + status page
 evidence/monitoring/*  (factory/monitor.py, weekly cron + CI step)
        │
        ▼
 weekly cycle (docs/factory/learning.md): one question -> candidate rule
 -> adopt (enforcement + adoption test in factory/rules/) or drop with reason
        │
        ▼
 gates/playbooks/AGENTS.md updated  ->  next run is measurably better
```

Stale runs don't wait for a human: `factory-stuck.yml` sweeps `agent-working`
tickets older than `--stale-hours` (default 2) into `agent-stuck` every 30 min —
labelling only, and never under a fresh lock.

## Where each gate lives in code

| Gate | Code | Tests |
|---|---|---|
| 0 admission | `factory/runner/runner.py::admit` | `factory/runner/test/test_runner.py` (AdmissionTests) |
| 0b lock | `factory/runner/runner.py::_acquire_lock` | LockAndConcurrencyTests |
| 1 wisdom | `gates.py::GatePolicy.wisdom_max_open_questions` + agent result contract | InvestigationTests |
| 2 scope | `runner.py::_allowed_files` + `gitops.py::check_push_target` | ScopeAndBuildTests, SafetyStructureTests |
| 3 checks | `runner.py::_run_checks` (policy.checks_command) | ScopeAndBuildTests |
| 3c sealed | `runner.py::_run_sealed_checks` (evidence/sealed/, fail-closed) | `factory/runner/test/test_sealed.py` |
| 4 review | `forge.py::review_for` → `qodo.py::review_from_gh` (head-SHA match; unknown shape fails loud) | ReviewStateTests, `factory/runner/test/test_qodo.py` |
| 5 findings | `gates.py::GatePolicy.must_fix/open_blockers/is_stall` | `factory/runner/test/test_gates.py` |
| 6 done | `runner.py::_finish` (no merge attribute anywhere) | SafetyStructureTests |

## What the runner owns vs. what humans own

Runner owns: labels, comments, branches, pushes (protected targets refused), PR
creation, review polling, evidence logs, escalation.
Humans own: ticket admission decisions, design answers (`agent-needs-help`
questions), Low-finding triage, disputes, **merges**, deploys, guarded-path review.
