# Runbook — from empty repo to first factory-delivered PR

The complete path once the GitHub repo exists. Steps 1–3 are yours (~10 min);
everything after is the factory's job.

## 0. Prerequisites

- `gh` CLI installed and authenticated (`gh auth login`)
- Python ≥ 3.11, git, make
- A reviewer bot that actually reviews *this* repo. Check before relying on one:
  `gh api repos/<you>/foundry/pulls/<n>/reviews` after a PR — not the PR page.
  CodeRabbit's free tier **skips repos with fewer than 10 stars** (it answers
  with a comment, not a review), and an app being installed on your account is
  not evidence it reviews this repo.
- A coding agent for **real** runs, installed *and* authorised:
  `npm install -g @anthropic-ai/claude-code@2.1.334` (pinned — the workflow's
  `Install the agent CLI` step does this for CI), then
  `gh secret set AGENT_API_KEY --repo <you>/foundry` with an
  `ANTHROPIC_API_KEY`. Pin the model too via the `FOUNDRY_AGENT_MODEL`
  repository variable; unset means "whatever the CLI defaults to", which is
  fine for a first run and not fine for a re-run you want to compare.
  Until then, use `simulate` for evidence and the real forge for ops commands
- **Or keep the key on the box instead of in your shell.** `secrets.local.json`
  (mode `0600`, gitignored, refused by the console's file reader) is read at
  runner startup: `foundry-runner` prints how many credentials it took from it and
  then behaves exactly as if they were exported. The environment always wins, so
  an orchestrator that injects `ANTHROPIC_API_KEY` is never overridden. Write it
  from `/connectors` in the console, or with
  `python3 -c "from factory import secrets; secrets.save('.', 'ANTHROPIC_API_KEY', ...)"`;
  `secrets.present('.')` lists names and sizes, never values.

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
required checks `test` **and** `scan-pr` + no force-push/deletion), and the 3
starter tickets from `tickets/`. It ends by reading the repo back (labels,
ruleset, open issues) rather than asserting success. Idempotent — re-run safely.

The ruleset body lives in `factory/protection.py`, not in the shell script, so
`setup-repo.sh`, `make protect` and `make protect-check` cannot drift apart. If
your token cannot write repo settings (`403 Resource not accessible by
integration`), setup prints the manual-clicks fallback and exits non-zero on
that step only; `make protect-check` then reports the gap as a failing check
until you fix it, which is the point — an unprotected `main` should be loud.

**`--approvals 0` on a solo repo.** GitHub forbids approving your own PR, so a
requirement of 1 with no second reviewer blocks *every* merge, including the
first one. Default is 1; pass 0 until someone else can review, or add yourself
as a bypass actor afterwards. A human still merges either way. If the ruleset API call fails, the
script prints the manual-clicks fallback (`governance.md` §5 is the checklist).

**Verify:** Settings → Rulesets shows `protect-main` **active**; labels exist;
3 tickets are open. Read each ticket; if you agree with it, apply
`ready-for-agent` — that label is the only thing that starts work (owner-only
admission is enforced in the workflow *and* in the runner).

## 3. Reviewer wiring check

A review verdict is only as good as the endpoint it came from. The runner reads
three payloads — `/pulls/<n>/reviews`, `/pulls/<n>/comments` (inline), and
`/issues/<n>/comments` — and hands them to `factory/runner/reviews.py`, which
picks the first adapter with a verdict for the *pushed* head SHA:

| Bot | Where its verdict lives | Verdict |
|---|---|---|
| Qodo | review body + inline comments | findings parsed (`qodo.py`) |
| Codex | issue comment with `<!-- codex-review-state:v1 … -->` | state block, bound to `commit_sha` |
| CodeRabbit | issue comment | skip notice → `skipped` (never a pass) |
| Devin | check run only | no verdict — contributes nothing |

Two consequences worth internalising, both learned live on 2026-12-01:

- **Bots comment, they do not "review".** On this repo
  `/pulls/<n>/reviews` and `/pulls/<n>/comments` are *empty* while the bots'
  output sits in `/issues/<n>/comments`. Reading only the review endpoints finds
  nothing and every run escalates "no completed review" forever.
- **Silence is not approval.** Skip notice, in-flight state, stale SHA, an
  unparseable body — all come back `skipped`/`pending`/`failed`, never
  `completed` with zero findings (R-008).

The **first live review** is the real contract test: if a bot's shape differs
from the fixtures, the review comes back `failed` with the raw shape in the
escalation — designed behavior (never guess). Fix path: add the shape as a
fixture in `factory/runner/test/test_reviews.py`, extend the adapter, re-run,
re-label.

## 4. First run

Three ways (each needs agent credentials for a *real* build):

- **Label-triggered:** apply `ready-for-agent` → `factory-run.yml` fires
  (owner-only `if:` + runner admission) → watch the ticket comments.
- **Manual:** Actions → `factory-run` → **Run workflow** → `main`. Same tick,
  same profile, one ticket — the way to take a first live run without
  manufacturing an issue. Dispatch is restricted to `main` on purpose: a
  dispatched run executes the workflow file from the selected ref *with this
  repo's secrets in scope*, so anything but `main` would let a branch run with
  them. If no ticket is ready the run says `idle` and stops.
- **Local:** `python3 -m factory.runner.runner tick --repo <you>/foundry --profile ci`

Either remote path fails in seconds if `AGENT_API_KEY` is missing — before the
agent is installed and long before a ticket is claimed — because the preflight
step is profile-aware. That is deliberate: a missing key should never look like
a factory fault.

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
python3 -m factory.runner.runner sweep --parallel 3 --sweep-budget-tokens 300000
    # G3a (R-025): fan out up to 3 ready tickets concurrently; the global
    # ceiling caps the sweep's collective spend. Without --parallel, sweep
    # stays the stuck-job net (factory-stuck.yml calls that mode).
python3 -m factory.runner.runner manifest --profile k8s --jobs 3
    # G3a: render 3 parallel k8s tick Jobs (orchestration-level fan-out)
make ui                  # the console (roadmap 8): every screen, audited jobs
    # `/deck` is the operating view; `/runs` and `/runs/<id>` the traces;
    # `/gates` `/policy` `/access` the governance; `/models` `/library` `/monitor`
    # the operation; `/evals` `/review` `/evidence` `/security` the proof;
    # `/setup` the nine-step readiness checklist; `/jobs` the registry and the
    # audit of everything a button did. See docs/factory/ui.md.
    # Writes are two shapes only: a named job from the registry (fixed argv,
    # parameters validated against on-disk whitelists, every run appended to
    # evidence/ui/audit.jsonl) and a policy edit that must be staged with a diff
    # before it can be applied, with a backup written first. No endpoint takes a
    # command; nothing merges, pushes or deletes.
make dashboard           # read-only dashboard on :8765 (roadmap 7)
    # `/` is the dashboard: spend (measured, with the estimated share named),
    # throughput, gate pass rate, evidence integrity, eval health — every
    # number linked to the run behind it. `/runs` is every run on disk,
    # `/runs/<id>` one run with its verified trace, `/evals` the frozen cases
    # scored live with baseline drift, `/report` the older full report, and
    # `/api/board.json`, `/api/evals.json`, `/api/run/<id>.json` for scripts.
    # Every page is computed per request from the same artifacts the CLIs read
    # (no cache, no second source of truth) and every byte is escaped; run ids
    # are checked against the run list before any path is built.
    # Read-only by construction: GET/HEAD only, every write method is 405,
    # nothing served outside the evidence root. No auth beyond the host —
    # trusted networks or behind the edge only (governance §10).
    # Same server, direct: `python3 -m factory.runner.status --port 8765`.
make policy-equivalence
    # G4b: JSON engine vs the real `opa` over the full equivalence matrix;
    # artifact -> evidence/live/ (needs the opa binary; exits 2 loudly
    # without one — a skipped equivalence run is a named gap, never a pass)
python3 -m factory.shadowaudit --days 7
    # G4b: audit the shadow week (ledger disagreements + observed window);
    # artifact -> evidence/live/; exit 0 only READY-FOR-CUTOVER
make g4-verify
    # G4 board: parses evidence/live/ artifacts, prints PROVEN/PARTIAL/OPEN
    # per item with each OPEN item's closing command; exit 0 = loop closed
python3 -m factory.runner.runner replay --list           # what can be replayed
python3 -m factory.runner.runner replay <run-id>
    # offline decision trace from the journal + ledger: outcome, window, budget
    # (tokens and dollars, with the estimated share named), integrity verdict,
    # every decision in order. Verifies both hash chains first and exits 1 if
    # either is broken — `absent` (pre-chain evidence) is not a failure.
    # Deterministic: same directory in, same bytes out, so a run can be frozen
    # as an eval fixture. `--json` for machines.
make kpi                 # now includes cost: total, per run, per opened PR
make review              # first-party review of this branch vs origin/main
    # diff + gate policy + the secret scanner -> findings with severity,
    # file:line and a disposition, and one verdict: approve, flag-human or
    # changes-requested. Deterministic (no model, no network, no clock), so it
    # can gate CI and be argued with; `--fail-on high|medium|low|none` moves the
    # blocking threshold (CI uses `high`: a secret shape stops a merge, a large
    # diff is reported and flagged). An empty diff reports `nothing-to-review`,
    # never `approve`. `--record PATH` writes JSON evidence; `--ledger RUN_DIR`
    # puts the verdict on a run's hash-chained ledger, so "what did the review
    # say" is answerable from the same artifact an auditor verifies.
make eval                # the eval set: frozen cases + hidden checks -> pass@1
    # a case is one frozen run plus the checks that run never saw (outcome,
    # required/forbidden stages, fix rounds, token and dollar ceilings, whether
    # a PR was opened, protected paths, denial bounds, review dispositions).
    # Every check reads evidence `replay` has already chain-verified, so a
    # tampered run cannot score. `--candidate DIR` scores *new* evidence for the
    # same cases and reports token/cost/round deltas - unset cases report
    # "not run" and fail, never pass by absence. A case directory holding
    # several attempt dirs scores a distribution (pass@1, pass@k, spread).
    # `--compare A B` scores two revisions over the whole set (cost per solved
    # case included); `--coverage` prints the behaviour matrix and the evidence
    # no case claims. `evals/baseline.json` records the judgement; any difference
    # is drift (exit 1), because a changed verdict is a review event. Gates
    # `make ci`. See evals/README.md.
make board               # the ten-run page: last 10 runs as a table
    # one row per run: outcome, fix rounds, tokens, dollars (estimated share
    # named), integrity verdict, ledger head. Rows come from `replay`, so both
    # hash chains are verified for every row and a broken run is shown as
    # BROKEN in place — never dropped from the table. Totals are computed over
    # the visible window and say "per done run" (agent-done), not "per merged".
    # Writes evidence/final/runs.html (gitignored: regenerate it, don't review
    # it) and prints the markdown table. Exit 1 if any chain is broken, so CI
    # can gate on it. `--json` for machines, `--runs N` to widen the window.
    # The dashboard's `/runs` page is this same collector, unbounded and
    # linked per run (`make dashboard`).
python3 -m factory.runner.runner status                  # gate file present?
make kpi            # (Stage 2) KPI table from evidence/
make doctor         # environment sanity
```

Live-verification (G4) status board: `evidence/live/README.md` (narrative)
and `make g4-verify` (the machine-checked board — read the artifacts, not
the prose). What is proven offline (G4b equivalence: 73/73 vs opa v1.4.0),
the exact commands + acceptance criteria for the infrastructure-bound
proofs (G4a Keycloak, G4c sandbox, G4d CI scan), and the full last-mile
procedure live in `docs/factory/g4-last-mile.md`.

## 7. When something looks wrong

1. Read the ticket's run-log mirror (always starts with the claim comment).
2. `state.json` in the run dir has the machine-readable stage trace.
3. Escalations name the gate that fired and the playbook to use.
4. Never "fix" a gate by loosening it — `quality-gate.md` anti-gaming clause.
