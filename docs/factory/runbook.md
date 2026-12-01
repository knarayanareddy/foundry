# Runbook — from empty repo to first factory-delivered PR

The complete path once the GitHub repo exists. Steps 1–3 are yours (~10 min);
everything after is the factory's job.

## 0. Prerequisites

- `gh` CLI installed and authenticated (`gh auth login`)
- Python ≥ 3.11, git, make
- Qodo app/review bot able to review PRs on your GitHub (already working, per owner)
- A coding agent for **real** runs (Claude Code CLI auth or `ANTHROPIC_API_KEY`);
  until then, use `simulate` for evidence and the real forge for ops commands

## 1. Create the repo and push

```bash
# from the foundry/ directory, after `git remote add origin git@github.com:<you>/foundry.git`
git push -u origin main
```

(or create the repo on github.com first, then add the remote and push)

## 2. One-shot setup

```bash
bash scripts/setup-repo.sh <you>/foundry --issues --approvals 0
```

Creates: the 5 factory labels, the `protect-main` ruleset (PR + approvals +
`test` checks + no force-push/deletion/force-merge), and the 3 starter tickets
from `tickets/`. It ends by reading the repo back (labels, ruleset, open issues)
rather than asserting success. Idempotent — re-run safely.

**`--approvals 0` on a solo repo.** GitHub forbids approving your own PR, so a
requirement of 1 with no second reviewer blocks *every* merge, including the
first one. Default is 1; pass 0 until someone else can review, or add yourself
as a bypass actor afterwards. A human still merges either way. If the ruleset API call fails, the
script prints the manual-clicks fallback (`governance.md` §5 is the checklist).

**Verify:** Settings → Rulesets shows `protect-main` **active**; labels exist;
3 tickets are open. Read each ticket; if you agree with it, apply
`ready-for-agent` — that label is the only thing that starts work (owner-only
admission is enforced in the workflow *and* in the runner).

## 3. Qodo wiring check

The runner reads reviews via `gh api repos/<repo>/pulls/<n>/reviews` and parses
Qodo review bodies (`factory/runner/qodo.py`, fixture-tested). The **first live
review** is the real contract test: if Qodo's shape differs from the fixtures,
the review comes back `failed` with the raw shape in the escalation — that is
the designed behavior (never guess). Fix path: add the shape as a fixture in
`factory/runner/test/test_qodo.py`, extend the parser, re-run, re-label.

## 4. First run

Two ways (both need agent credentials for a *real* build):

- **Label-triggered:** apply `ready-for-agent` → `factory-run.yml` fires
  (owner-only `if:` + runner admission) → watch the ticket comments.
- **Local:** `python3 -m factory.runner.runner tick --repo <you>/foundry`

Without agent credentials yet, a real tick will escalate honestly at the build
stage ("agent did not commit" / head-did-not-move) — that is the safety story
working, not a bug. For evidence in the meantime: `make simulate`.

## 5. During and after a run

- Ticket comments carry the state: 🏭 claim → 📜 **run-log mirror** (the durable
  evidence copy — Actions workspaces are ephemeral) → 🏭 finish summary.
- **Sealed acceptance checks (GATE 3c):** if the ticket has
  `evidence/sealed/ticket-<N>.txt`, the runner runs its commands before push and
  after every fix round. Failure ⇒ `agent-needs-help` with the line number only —
  contents stay sealed; you read the file locally to diagnose.
- `evidence/runs/<run-id>/` holds `run-log.md` + `state.json` on whatever
  machine ran the runner (committed by the owner for local runs).
- Outcomes: `agent-done` (gate met; Low findings flagged; **a human merges**) ·
  `agent-needs-help` (questions/cap/scope — read the escalation, act, re-label) ·
  `agent-stuck` (swept by `factory-stuck.yml` every 30 min, 2 h staleness).
- Merging: the ruleset makes it human-only — approve + merge on GitHub. The
  runner has no merge path anywhere (`SafetyStructureTests` enforces it).

## 6. Ops commands

```bash
python3 -m factory.runner.runner sweep --stale-hours 2   # label stale runs stuck
python3 -m factory.runner.runner status                  # gate file present?
make kpi            # (Stage 2) KPI table from evidence/
make doctor         # environment sanity
```

## 7. When something looks wrong

1. Read the ticket's run-log mirror (always starts with the claim comment).
2. `state.json` in the run dir has the machine-readable stage trace.
3. Escalations name the gate that fired and the playbook to use.
4. Never "fix" a gate by loosening it — `quality-gate.md` anti-gaming clause.
