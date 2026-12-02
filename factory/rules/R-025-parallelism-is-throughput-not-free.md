# R-025 — Parallelism is across tickets, bounded, and serialized where it writes
- **Source:** gap-closure plan 06 (G3a): the documented failure mode of the
  OpenJCockpit+ simulation was single-threaded throughput with a budget
  guard bolted on after the fact. Foundry's answer is bounded fan-out —
  `runner sweep --parallel N` — with the single-threaded-writes argument
  adopted, not argued away: parallelism is THROUGHPUT, not free. It is
  bounded by CPU on one box and by the forge's rate limits, and every
  parallel run pays the same gates, the same ledger discipline, and the
  same budgets as a serial one. Adopted 2026-12-02.
- **Rule:** (a) Parallelism is across TICKETS, never within a ticket's
  write path: wisdom → build → push → review stays strictly serial per run.
  A stage may only run concurrently inside a run if its role is flagged
  `parallel_safe` in `teams.py` — asking for a write stage
  (`implement`, `fix_round`, or anything in `solo`) to run in parallel is
  a loud error at the call site, not a configuration choice. (b) Each
  parallel ticket gets its OWN run dir, journal, and ledger chain (chains
  are per-run — no interleaving, no shared head), its own per-run budget,
  and — with RealGit — its own worktree off `main`, so concurrent runs
  never checkout over each other. (c) A fan-out sweep holds the runner lock
  for its whole duration: a concurrent `tick` reports `locked` instead of
  double-claiming. The stuck-job `sweep` (factory-stuck.yml) keeps its
  own semantics — `--parallel` selects the fan-out mode, absence keeps the
  net; the two are named, never overloaded. (d) Spend is capped twice: the
  per-run ceiling (R-014) and the sweep's GLOBAL ceiling
  (`sweep_budget_tokens`), so N parallel runs cannot collectively torch the
  month. `Budget.charge` is atomic (it is a read-modify-write); a run whose
  checkpoint finds the global meter EXCEEDED stops with its own named
  `sweep-exceeded` ledger event, and a ticket whose turn comes to an
  already-exceeded meter is skipped WITHOUT being claimed — it stays
  `ready-for-agent`. (e) `git push` + PR creation is serialized by a
  repo-level lock (in-process layer for the sweep's threads, lock file for
  processes, stale-holder takeover with the runner lock's discipline): two
  runs never push simultaneously, and a lock that cannot be taken is a push
  that is refused BY NAME in the ledger — never a silent double-push. The
  lock is per-repo on a shared filesystem; across hosts, per-ticket branches
  plus the forge's own ref-update rules are the arbiter. (f) The k8s
  profile fans out at the orchestration level instead: `manifest` renders N
  parallel tick Jobs (one per ticket, each with the profile's budget,
  non-root per the USER 10001 discipline, backoffLimit 0 — a failed tick
  labels its ticket; retrying belongs to the runner, humans merge).
- **Enforcement:** `runner.sweep_fanout` (lock, global budget, thread pool,
  per-ticket outcomes, `evidence/runs/<sweep_id>.json` summary) +
  `runner._ticket_view` (per-run budget, per-ticket worktree, shared push
  lane) + `runner._budget_allows`/`_charge_budget` (global ceiling checked
  and charged beside the per-run meter) + `gitops.PushLock` (two layers,
  token-based release, stale takeover) + `gitops.RealGit.worktree_add/
  worktree_remove` + `teams.require_parallel_safe` (raises
  `ParallelUnsafeError` for non-safe stages and for `solo`) +
  `profiles.render_fanout_jobs` (N-Job manifest; `fanout_jobs`,
  `sweep_budget_tokens`, `worktree_root` profile keys, validated loud) +
  `runner sweep --parallel/--max-tickets/--sweep-budget-tokens` and
  `runner manifest` CLI.
- **Adoption test:** `factory/runner/test/test_fanout.py` (16 tests: N=3
  sweep with a barrier-synchronized stub agent produces three independent
  chains — each journal chain verifies, each ledger verifies on its own
  head, one `run` entry per ticket; sweep lock blocks a concurrent tick;
  `max_tickets` caps the sweep; concurrent charges sum exactly (8×50 and
  4×100 races); concurrent pushes never overlap and a held lock is a named
  ledger refusal, not a double push — then the next run pushes for real;
  `require_parallel_safe` passes read-only stages and fails loud on
  `implement`/`fix_round`/`solo`/unknown; the global ceiling stops every
  run at the build checkpoint with `sweep-exceeded` ledger events and zero
  PRs, and skips a later ticket WITHOUT claiming it — it stays ready) +
  `test_budget.py`/`test_teams.py` unchanged (defaults preserve: no
  `--parallel`, no fan-out; the stuck-job net is byte-identical) +
  `test_profiles.py` (new keys validated; shipped profiles unchanged).
- **Honest limits (named, not papered over):** in-process parallelism on a
  single box is bounded by CPU and by forge rate limits — the rule states
  parallelism-is-throughput, not parallelism-is-free. The push lock does
  not span hosts (see (e)). StubForge is test scaffolding; the real forge
  serializes on its own. Loop detection and scans compose per run
  unchanged (R-017/G1a were per-run already).
- **Status:** adopted
- **Review:** 2026-12-02