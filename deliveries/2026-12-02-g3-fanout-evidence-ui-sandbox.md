# G3 — bounded fan-out, the evidence UI, tier-2 sandbox artifacts

**Shipped:** 2026-12-02 · **Base:** `b795090` + uncommitted platform
transform and gap-closure G1–G2 work · **Scope:** plan-06 phase G3 —
**G3a** bounded parallelism (`runner sweep --parallel N`, R-025), **G3b** the
evidence UI (`evidence/report.html` + read-only `--serve`), **G3c** tier-2
sandbox artifacts (Dockerfile + e2e script; live proof is G4c).

Design record: the gap-closure plan (plan-06, phase G3) in the planning package
that sits outside this repo — §4.
Governance: `docs/factory/governance.md` §10. Rules: `factory/rules/R-025`.
Prior deliveries: [platform transform](2026-12-02-platform-transform.md),
[follow-ups](2026-12-02-followups-loop-oidc-merge.md), and the 2026-12-01
series in `deliveries/`.

---

## 1. What shipped

**G3a — bounded fan-out (R-025).** `runner sweep --parallel N` runs up to N
ready tickets concurrently — **across tickets, never within a run's write
path**. Each ticket gets its own run dir, journal, and ledger chain (chains
are per-run — no interleaving, no shared head), its own per-run `Budget`,
and with RealGit its own worktree off `main`. The sweep holds the runner
lock for its duration (a concurrent `tick` reports `locked`, never a
double-claim); `git push` + PR creation serialize on a repo-level
`PushLock` (in-process layer for the sweep's threads, lock file across
processes, stale-holder takeover with the runner lock's discipline) — a
lock that cannot be taken is a push refused **by name** in the ledger
(`push/lock-timeout`), never a silent double-push. Spend is capped twice:
the per-run ceiling (R-014) and the sweep's global `sweep_budget_tokens`
(`Budget.charge` is now atomic — concurrent charges sum exactly); a run
whose checkpoint finds the global meter exceeded stops with a
`sweep-exceeded` ledger event, and a ticket whose turn comes to an
already-exceeded meter is skipped **without being claimed** (it stays
`ready-for-agent`). The stuck-job `sweep` keeps its exact semantics
(`factory-stuck.yml` unchanged) — `--parallel` selects the fan-out mode;
the two are named, never overloaded. Stage-level concurrency inside a run
is refused unless the role is flagged `parallel_safe`
(`teams.require_parallel_safe`: `implement`/`fix_round`/`solo` raise
`ParallelUnsafeError` at the call site). The k8s profile fans out at the
orchestration level: `runner manifest --profile k8s --jobs N` renders N
parallel tick Jobs (one per ticket, profile budget, non-root USER 10001,
`backoffLimit: 0` — retrying belongs to the runner; humans merge). New
profile keys `sweep_budget_tokens` / `fanout_jobs` / `worktree_root`,
validated loud; defaults preserve single-run behaviour exactly.

**G3b — the evidence UI.** `make status-page` now renders two self-contained
pages: the KPI page (`evidence/final/status.html`, unchanged content) and
`evidence/report.html` — one page, every run, newest first: per-run journal
timelines, **ledger chain visualization** (entry kinds, hash/prev links,
head anchor, verify status re-computed at render time — the fixture tests
tamper with a chain and the page must show it BROKEN), budget gauges,
dispositions, loop/scan/gate/policy chips, and fan-out sweep results
(`sweep-*.json`). Zero external references — inline CSS only, tested — so
it renders in a sandboxed preview and offline. `factory/runner/status.py`
adds `python3 -m factory.runner.status --serve`: stdlib `http.server`,
read-only by construction (GET/HEAD only; every write method 405 with the
body drained so keep-alive cannot desync; realpath containment refuses
traversal), report rendered live at `/`, raw artifacts (journal/ledger/
run-log/sweep summaries) downloadable under `/evidence/`. No auth surface
beyond the host — bind for trusted networks or behind the edge (named in
governance §10). What this is NOT: a dashboard product; org-scale UI stays
§7.

**G3c — tier-2 sandbox artifacts (R-020 completion).** The command builder,
profile validation, preflight docker check, and 12 offline tests shipped
with G1; this phase adds the two missing artifacts: `deploy/sandbox/
Dockerfile` (node:22-slim base, claude CLI **version-pinned** — the `PIN_ME`
default fails an unpinned build loudly, digest-recording discipline like
R-010's agent build; tini entrypoint; non-root `/work`) and
`deploy/sandbox/e2e-sandbox.sh` (B1–B6 acceptance: pinned build, entrypoint
runs, `--network=none` has no route, worktree write lands on the host while
rootfs writes fail, env hygiene — no forge token in the container env,
memory/cpus/pids caps land in `docker inspect`). The script exits 2 with
"nothing was booted, nothing proven" when Docker is absent — by design.

---

## 2. Verify

```bash
cd foundry-github
make ci                       # lint + 586 tests: 25 (tests/) + 555
                              # (factory/runner/test, incl. 16 test_fanout
                              #  + 12 test_report) + 6 (factory/test) -> OK
FOUNDRY_OPA=~/tools/opa python3 -m unittest discover -s factory/runner/test -t .
                              # 557 OK (the 2 OPA-only tests activate)
python3 -m factory.runner.runner sweep --help | grep -A2 parallel
                              # the fan-out flags are documented on sweep
python3 -m factory.runner.runner manifest --profile k8s --jobs 3 | grep -c "kind: Job"
                              # -> 3
make simulate                 # 3 scripted scenarios still green
make status-page              # writes evidence/final/status.html AND
                              # evidence/report.html (byte counts printed)
python3 -m factory.runner.status --port 8765 &   # read-only server; then:
curl -s http://127.0.0.1:8765/ | grep -c "Foundry evidence report"   # -> 1
curl -s -X POST http://127.0.0.1:8765/ -o /dev/null -w "%{http_code}" # -> 405
kill %1
bash -n deploy/sandbox/e2e-sandbox.sh            # syntax; running it
                                                 # without Docker exits 2 by design
```

Expected: every command above prints its stated count or exits 0. The
parallel-sweep behaviour itself is proven offline by
`factory/runner/test/test_fanout.py::IndependentChainsTests::
test_parallel_sweep_produces_independent_chains` (N=3 sweep, barrier-
synchronized stub agents, three independently verified chains).

---

## 3. Evidence

- `evidence/runs/sweep-20261202-065248-43867e.json` — the G3 exit demo:
  3 tickets (901/902/903), N=3, all `agent-done`, global budget snapshot
  in the summary; the three run dirs beside it each carry their own
  `journal.jsonl` / `ledger.jsonl` / `ledger.head` (chains verified
  independently — `make verify-ledger RUN=<run-id>`).
- `evidence/report.html` + `evidence/final/status.html` — rendered from
  the real evidence dirs above (140 KB, zero external references).
- `factory/runner/test/test_fanout.py` (16 tests) — independent chains,
  sweep-lock vs concurrent tick, max-tickets cap, budget races (8×50 and
  4×100 concurrent charges sum exactly), push serialization + named
  refusal, `parallel_safe` enforcement, global-ceiling stops (barrier-
  synchronized, all runs stopped at the build checkpoint with
  `sweep-exceeded` ledger events, zero PRs) and skips-without-claiming.
- `factory/runner/test/test_report.py` (12 tests) — render from real
  fixture runs, tampered chain shown BROKEN, newest-first ordering, zero
  external references, serve smoke (GET / 200, evidence file 200,
  traversal 404, POST/DELETE 405 with the evidence untouched).
- `factory/rules/R-025-parallelism-is-throughput-not-free.md` + rules
  README row; `docs/factory/governance.md` §10.
- `deploy/sandbox/Dockerfile` + `deploy/sandbox/e2e-sandbox.sh`.

---

## 4. Known gaps / INCOMPLETE

- **G4c — sandbox live proof: INCOMPLETE.** No Docker in the build
  sandbox; the e2e script is written and syntax-checked but never booted.
  Closes when `deploy/sandbox/e2e-sandbox.sh` runs green on a Docker
  machine (acceptance criteria B1–B6 are in the script header). R-020
  stays "artifacts complete, live proof pending".
- **In-process parallelism is bounded.** One box, one CPU, one forge's
  rate limits — R-025 states parallelism-is-throughput, not
  parallelism-is-free. No claim of linear speedup anywhere.
- **Push lock spans hosts only on a shared filesystem.** Across hosts,
  per-ticket branches + the forge's ref-update rules arbitrate; the lock
  file does not reach across machines. Named in R-025's honest limits.
- **The serve mode has no auth.** Read-only and traversal-safe, but the
  host provides the perimeter (governance §10). Behind the edge or a
  trusted network only; R-022 gates runs, not evidence reading.
- **Stage-level fan-out inside a run is enforced-but-unused.**
  `require_parallel_safe` is the gate for the future R11 read-only
  fan-out; today nothing calls it in the hot path (across-ticket fan-out
  is what G3a ships). The enforcement test is the contract.
- **MCP ticket snapshot is per-tick, not per-fan-out-ticket.** A fan-out
  sweep does not refresh `.factory`'s ready-queue snapshot per ticket
  (single-writer discipline); the governed MCP server serves whatever the
  last tick wrote. Named here; closes with the R11 work if it matters.
- **Report rendering is O(evidence size).** Fine at hackathon scale
  (hundreds of runs, inline); an index/pagination layer is §7 org-scale
  work, deliberately not built.