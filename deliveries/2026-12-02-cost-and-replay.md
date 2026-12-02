# Cost per PR, and replay — the two cheapest claims made true

**Date:** 2026-12-02 · **Follows:** `docs/factory/comparisons/2026-12-02-frontier-landscape.md`
(roadmap items 3 and 8) · **Tests:** 681 (25 + 596 + 60, 4 skipped)

Two gaps from the frontier study, both of which needed no credentials:

- **G9 — money was not modelled.** The rate table existed, `cost_for()` existed,
  and no shipped profile loaded either, so every live run recorded `$0`. The KPI
  page therefore reported that the factory was free.
- **G15 — replay was impossible in practice.** The journal recorded everything
  and nothing could read it back as a decision sequence, so "why did this run
  stop here?" required re-running (and paying for) the run.

---

## 1. Charges are now priced, and say how

**The bug was not arithmetic, it was wiring plus one silent mismatch.** In order:

1. No shipped profile set `model_rates`, so `_charge_budget` never priced
   anything. `deploy/profiles/{ci,ci-bootstrap,k8s,vm}.json` now carry
   `model_rates: factory/models/rates.json`.
2. The rate table names families (`claude-sonnet-4-5`); the workflow pins a
   dated id (`claude-sonnet-4-5-20250929`). Exact-match lookup silently priced
   every live charge at zero. `rate_for()` now resolves **exact id first, then
   the longest prefix that ends on a `-` or `.` boundary** — narrow on purpose,
   so `claude-sonnet-4` cannot swallow `claude-sonnet-45`.
3. `price_usage()` returns `(cost, source)` where source is `reported`
   (the agent stated a cost), `estimated` (a rate table priced the tokens) or
   `unpriced` (no rate for that model). Every charge records which, and
   `Budget` tracks `cost_usd_estimated` separately from `cost_usd`. **An
   estimate is never presented as a measurement**, and an unpriced model is
   logged (`no rate for model …`) rather than silently free.
4. Rates may now be split — `{"input": x, "output": y}` per 1k tokens — because
   a blended number is an approximation. The shipped values stay flat until
   someone has contract prices to put in; the loader refuses unknown keys,
   empty objects and negative sides.
5. `kpi.py` reads the **budget snapshot**, not `telemetry`. Telemetry was
   overwritten per stage, so summing it undercounted every multi-stage run; the
   meter accumulates every charge. The report gains: total cost, measured vs
   estimated split, per-run cost, and **cost per opened PR** — named that way on
   purpose: a run that reached `agent-done` opened a PR, and whether a human
   merged it is a forge fact this module cannot see.

`make kpi` on the simulated corpus:

```
- Cost: **$0.054** total (measured $0.054 + estimated $0.0) · per run $0.02 · per opened PR $0.05
```

**Honest limits.** The rate table is *list price*, not your contract, and a flat
rate is a blend of input and output; the number that leaves this repo is an
estimate unless the agent reports its own cost, and the artifacts say which.
`cost per opened PR` is not `cost per merged PR` — the second needs forge state
the KPI pass does not read.

## 2. Replay: the journal as a decision trace

`python3 -m factory.runner.runner replay <run-id>` (also
`python3 -m factory.runner.replay`, `--list`, `--json`).

It verifies both hash chains first, then prints what happened in order:

```
replay: run-issue-901-…  (evidence/runs/run-issue-901-…)

  outcome   agent-done   ticket #901   stages build, checks, ci, claim, finish, …
  window    2026-12-02T06:52:48.436658+00:00 → …501419+00:00  (0.1s)
  budget    21,400 tokens of 120,000 · $0.1932 ($0.1932 of it estimated from rates) · ok
  integrity journal ok (32 events) · ledger ok (7 entries)

  decision trace (journal, in order)
    1  06:52:48  claim        run run-issue-901-… claimed ticket #901
    2  06:52:48  —            state anchored: base_sha (value sha 06372163)
    9  06:52:48  wisdom       budget charged: 0 tokens spent, status ok
    …
```

Design decisions worth keeping:

- **Integrity first, and it is the only failure.** Exit `0` replayed, `1`
  integrity problem (either chain broken — CI can gate on this), `2` unusable
  run. `absent` — evidence from before the chain existed — is **not** a failure:
  those runs replay from `state.json` + the run-log tail.
- **No re-execution.** No agent, no model, no forge, no network, no clock: two
  replays of the same directory produce byte-identical output, which is what
  makes a frozen run usable as an eval fixture (`--json` is sorted so it diffs).
- **No invention.** Fields the artifacts do not carry are reported absent.
  "State" events are described as what they are — anchors of a `state.json` key
  with a value hash — rather than as fictional values.
- **Attention, not filtering.** Decisions that mention `deny`, `exceeded`,
  `stuck`, `failed` or an unpriced model are listed under "a human should read",
  and the full trace still prints. A replay that hides lines is not a replay.

**Honest limits.** Replay reconstructs *what was recorded*, not what the agent
was thinking; the journal is a projection of decisions, not a token stream. A
run with no journal replays coarsely (run log only). And the strongest use —
"run this frozen case against a changed harness to see whether quality moved" —
is the **eval harness**, which does not exist yet; replay is its substrate.

---

## 3. What this changes in the offer

| Claim before | Claim now |
|---|---|
| "Runs are metered." | "Runs are metered **and priced**, with the estimate labelled." |
| "Every decision is in a hash-chained ledger." | "…and you can read that evidence back as an ordered decision trace, offline, deterministically, and detect tampering while doing it." |
| "What did this run cost?" (unanswerable) | `make kpi` → cost per run and per opened PR |

Neither item needs a secret, an admin scope or a live run — which is why they
were the cheapest items in the roadmap. That is also their ceiling: the study's
top gap (G14, zero live runs) is untouched, and every cost number above is from
simulated evidence until one real ticket runs.

---

## 4. Remaining, in the order the study sequenced it

**Blocked on you (one command each, both need repo admin):**

1. `gh secret set AGENT_API_KEY --repo <owner>/<repo>` → then *Run workflow* on
   one real ticket. This is G14 and it gates the credibility of everything else.
2. `make protect` → `make protect-check` (the `governance` check goes green).

**Next, unblocked, in the order I would build them:**

3. **Rate card accuracy** *(½ day)* — split `input`/`output` rates from the real
   contract, and record the rate-table version in `state.json` so a price change
   is visible in the evidence rather than inferred.
4. **Ten-run ledger page** *(1 day)* — a `make status-page`-adjacent view over
   `replay --json` for the last N runs: outcome, tokens, dollars, rounds,
   escalations, integrity verdict. The dashboard's data half, no server needed.
5. **Private eval harness** *(1–2 weeks, the moat)* — a case = frozen run +
   hidden acceptance check; `factory/evals/` replays each case against two
   harnesses and reports pass@1, cost, wall-clock. Needs #4's plumbing and
   replay's fixture behaviour, both of which now exist.
6. **First-party review pass** *(1 week)* — diff + policy + scan → findings with
   dispositions, so review quality stops depending on third-party bots.
7. **Dashboard v1** *(2–3 weeks)* — runs, traces, diffs, cost, integrity verify,
   served read-only; the product surface gap (G1).

**Deliberately not next:** tenancy, SSO/SCIM, microVM sandboxing and SOC 2 —
they are real (G3–G5, G11) and they are the wrong order until a design partner
has seen a live run and an eval number.
