# Platform transform — journal, ledger, budget, teams, org auth, policy, profiles

**Shipped:** 2026-12-02 · **Base:** `b795090` · **Scope:** the three mechanics
Foundry genuinely lacked versus OpenJCockpit+ (**G1** durable journal, **G10**
hash-chained ledger, **G3** budget meter) plus the four platform capabilities
(**specialised agent teams, org auth, policy engine, deployment profiles**),
each mapped onto a roadmap item and enforced by a rule with an adoption test.

Design record with the full research grounding: `docs/factory/platform-transform.md`.
Prior deliveries: [foundation](2026-12-01-foundation.md),
[independent review](2026-12-01-independent-review.md),
[scope gate + agent credentials](2026-12-01-scope-gate-and-agent-credentials.md),
[forge wiring + gate fidelity](2026-12-01-forge-wiring-and-gate-fidelity.md),
[run wiring](2026-12-01-run-wiring.md),
[stage 4A remainder](2026-12-01-stage-4a-remainder.md).

---

## 1. What shipped

**G1 — durable journal (R-012).** `factory/runner/journal.py`: every run now
appends each stage line and state change to `evidence/runs/<run>/journal.jsonl`
as a hash-chained event (`seq` + `prev_hash` + sha256 over canonical JSON,
genesis `0*64`), flushed per line. A crash mid-append leaves a torn tail that
is *preserved* (`journal.jsonl.corrupt-*`) and survived on resume
(`resume_point()`); an edited or dropped event breaks `verify_chain()`. The
journal is additive evidence — if it cannot be written the run logs a warning
and continues; `state.json` remains the KPI pass's source of truth. This is the
difference between a trail and a footprint: the snapshot cannot answer "what
happened between the two writes?", which is exactly what the stuck-run sweep
and post-mortems ask.

**G10 — hash-chained ledger (R-013).** `factory/runner/ledger.py`: decision
entries (admission, gate verdicts, scope violations, budget exhaustion, policy
denials, pushes, PR opening, dispositions, finish) append to
`ledger.jsonl` with an atomically-updated `ledger.head` (count + last hash).
`verify_ledger()` detects edits, drops, truncation, and truncation-then-rechain
(the head still names the original count). CLI: `python3 -m
factory.runner.ledger verify|head <path>` and `make verify-ledger RUN=<run-id>`.
The finishing ticket comment **anchors the head hash** — the forge is the
durable copy, so tampering with the local ledger diverges from the anchor. The
honest claim is tamper-*evident*, not tamper-proof (governance §2b standard:
a claimed guarantee that isn't built is the failure mode this exists to
prevent).

**G3 — budget meter (R-014).** `factory/runner/budget.py`: every stage's
reported usage charges the run's `Budget`; a checkpoint runs **before** wisdom,
build, and every fix round. `exceeded` finishes the run (`agent-needs-help`,
nothing further charged, no push, no PR); `warn` (≥80% default) logs and
continues. Snapshots land in `state.json` (`budget`), warn/exceeded are ledger
entries. Default unlimited (backward compatible); prod profiles set 120k — the
OpenJCockpit+ `BUDGET` constant, chosen because the sim's documented failure is
412k tokens burned against a timeout with no meter. Named gaps, not papered
over: reported usage only (an under-reporting agent is under-counted — the
ledger records what was reported), and no per-tool-call loop detection (the
agent boundary is per-stage; streaming tool calls is future work under R11).

**Specialised agent teams.** `factory/runner/teams.py`: `build_team(name, base)`
composes role-specialised prompts over the **unchanged** `AgentAdapter`
protocol — the runner needs no team branching, and `solo` (the default) returns
the base adapter itself. The `delivery` team maps OpenJCockpit's
BA→spec→architect→dev→QA chain onto Foundry's three hooks: architect (wisdom,
read-only), developer (implement), reviewer-liaison (fix rounds), plus an
auxiliary QA role whose verification checklist rides the developer's context.
Handoffs flow stage-to-stage and are wrapped untrusted — one role is not an
injection vector into the next. With a real adapter (`_run` seam, i.e.
`ClaudeAgent`) every stage executes its own role prompt and R-010 provenance
names the *role* prompt; with the stub the team is an honest rehearsal
(`agent_version` stays `"stub"`). `read_only`/`parallel_safe` flags are the
hook for roadmap **R11** (parallel read-only fan-out); execution stays serial.
CLI: `python3 -m factory.runner.runner teams`, `tick --team delivery`.

**Org auth (R-015).** `factory/runner/authz.py`: OpenJCockpit's role model in
Foundry's idiom — four roles (`admin`, `operator`, `approver`, `viewer`), the
hierarchy in **one** place (`ROLE_IMPLICATIONS`; admin ⊃ operator/approver/
viewer; operator ⊃ viewer; approver ⊃ viewer; operator and approver
independent), **deny by default** (unknown login → nothing), identities from
`factory/authz/roles.json`. The default registry reproduces owner-only
admission exactly; `admit()` now consults it first. `merge_pr` is denied to
**every role** — AG1 as policy, not just a missing code path. Malformed
registries fail loud at load. CLI: `python3 -m factory.runner.authz roles|can <login> [action] [--owner <login>] [--registry <path>]`.
What this is NOT is named in the module and the design doc: no OIDC verifier,
no session layer — a Keycloak realm-roles feed is a documented data swap behind
the same `can()` enforcement point.

**Policy engine (R-016).** `factory/runner/policy.py` + `factory/policy/`:
the OPA pattern without the OPA runtime. `admission.json` (template shape),
`stages.json` (stage allowlist), `paths.json` (guarded-path escalation with
visible obligations; merge-never), `budget.json` (defaults). The engine
evaluates a context to `allow | escalate | deny`, **denies by default** ("no
policy allows …"), most-restrictive-wins, unions obligations, and validates a
**closed** condition vocabulary at load — a malformed file, unknown effect, or
unknown key raises `PolicyError` at construction, never a silent skip. Wired
into `admit()`, every agent-stage checkpoint, and the push gate (a denied push
aborts *before* anything leaves the machine; obligations ride the run log, the
ledger, and the PR body's guarded-path block). The runner's hardcoded checks
remain the fallback when no policy dir is configured.

**Deployment profiles.** `factory/runner/profiles.py` + `deploy/profiles/`:
`local` (offline sim, no budget), `ci` (Actions), `vm` (systemd/cron), `k8s`
(job-per-ticket) — OpenJCockpit's compose/k8s/vm split as validated runner
configs (unknown key/profile → `ProfileError`, never a silent default).
`preflight --profile <name>` checks what the profile demands (agent CLI, model
key, forge token, policy/authz surfaces) in seconds instead of an hour in.
CLI: `profiles`, `tick --profile <name>`. `deploy/README.md` documents the
table and the 120k provenance.

**Bonus — the digest-idempotency spec went green (ticket-03 T1–T3).** The
repo's own red specs (`tests/spec/spec_digest_idempotency.py`, 4 errors + 1
failure at `b795090`) are now implemented: `Store.max_entry_created_at`
(read-only watermark helper, T1), `jobs.is_stale` (pure decision, T2), and
`--if-stale` wiring with the AC2 quiet-day path (T3). One reconciliation the
plan's GATE-1 anticipated: the committed tests require an entry added *after*
the digest within the same wall-clock second to count as newer, which
second-precision `created_at` cannot distinguish (the plan's tie rule would
fire on every late entry). `pulse/store.py::_utcnow` moved to microsecond
precision — a **write-format** change, not a schema change (mixed precision
still sorts lexicographically == chronologically: `+` < `.`), and
`pulse/store.py` is a guarded path, so this note is the review flag (§3).

## 2. Verification

- `make ci` — **green** (compile-all, strict workflow lint, link check, all
  suites).
- Test counts: `tests/` 25 OK · `factory/test` 6 OK · `factory/runner/test`
  **268 OK** (was 173; +95: journal 9, ledger 10, budget 8, evidence wiring 9,
  teams 10, policy 18, authz 18, profiles 13) · `make spec-tests` **5 OK**
  (was 1 pass / 5 broken).
- `make simulate` — 3/3 scenarios, outcomes unchanged
  (`agent-done` / `agent-needs-help` / `agent-needs-help`), and each simulated
  run now leaves a verifiable journal + ledger
  (`make verify-ledger RUN=<run-id>` → "ledger OK: N entries, chain intact,
  head matches").
- New CLI surfaces exercised: `profiles` (4 load), `teams` (delivery shape),
  `authz can owner ready_ticket --owner owner` → CAN, `ledger verify` → OK,
  `pulse.jobs digest --if-stale` (stale → regenerate → up-to-date → quiet-day,
  all four paths).
- Backward compatibility: every default keeps today's behaviour — unlimited
  budget, solo team, no policy engine (hardcoded checks), owner-is-admin
  registry; the 173 pre-existing runner tests pass unmodified.

## 3. Guarded paths touched (§3 — human review requested)

- `factory/**` — new modules (journal, ledger, budget, teams, authz, policy,
  profiles) + `runner.py` wiring + `agent.py` untouched + rules R-012…R-016.
- `pulse/store.py` — `_utcnow` microsecond precision (write format only, no
  schema change) + the read-only `max_entry_created_at` helper (the spec plan
  scoped exactly this).
- `.github/workflows/**` — **not touched**; `deploy/**` — profile JSONs added
  (guarded by the policy's own push rule, which is why `deploy/profiles/*.json`
  changes escalate with obligations).
- AG1 holds: no merge path exists or was added; `merge_pr` is denied to every
  role by policy and absent from code.

## 4. What stays open

- **R11** — parallel read-only fan-out: the team flags (`read_only`,
  `parallel_safe`) are the hook; execution is serial.
- **Per-tool-call loop detection** — needs streaming the agent's stdout; named
  in R-014, not built.
- **Real IdP feed** — Keycloak realm roles → `roles.json` is a documented data
  swap; the runner's trust anchor remains the forge today.
- **Rego backend** — the `Decision` shape is the swap point if Foundry ever
  grows an OPA host.
