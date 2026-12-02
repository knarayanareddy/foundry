# Platform transform — bringing OpenJCockpit+ mechanics into Foundry

**Date:** 2026-12-02 · **Status:** implemented (see `deliveries/2026-12-02-platform-transform.md`)
**Base:** `b795090` (upstream HEAD) · **Scope:** evidence integrity (G1/G10/G3), specialised
agent teams, org auth, policy engine, deployment profiles.

This document is the design record: what each mechanic is, where it came from
(research grounding), where it lands in Foundry, and what it deliberately does
*not* do. Foundry's discipline is preserved throughout: stdlib-only, offline
testable, no new trust in the agent, no auto-merge (AG1).

---

## 0. Research grounding

Two source bases, both local:

1. **OpenJCockpit+** (`openjcockpit-review-and-prototyping/`, audited 89/89 in
   `REVIEW-REPORT.md`): a faithful simulation of the OpenJCockpit AI factory
   with 13 named fixes (G1–G13). The three Foundry genuinely lacks:
   - **G1 durable journal** — the sim's `journal.ts` records every hop as an
     append-only event; a crash mid-run leaves a resumable, readable trail
     instead of a half-written state file.
   - **G3 budget meter** — `engine.ts` meters tokens against `BUDGET = 120_000`
     per run and aborts a stuck tool loop after 3 identical calls (the real
     repo's failure mode: a developer agent burned 412k tokens against a
     3600 s timeout with no cost meter and no loop detection).
   - **G10 hash-chained ledger** — `ledger.ts` chains each audit entry to the
     previous one (`prev_hash` → `sha256`), so editing or truncating history is
     detectable, not silent.
2. **Real OpenJCockpit** (7 repos, `OpenJCockpit/…`): the platform patterns to
   carry over in Foundry's idiom —
   - **Teams:** specialised agents (BA → spec, architect, developer, QA) with a
     checkpoint commit per agent; Embabel-based orchestration.
   - **Org auth:** Keycloak realm roles `openjcockpit-{admin,approver,operator,viewer}`,
     **deny by default** (`anyRequest().denyAll()`), operator/approver
     independent, hierarchy in exactly one place (`OpenJCockpitRoles.java`),
     client roles ignored.
   - **Policy engine:** every workflow start and tool call evaluated by OPA
     (`workflow_decision.rego`); decisions are data (allow / deny / approval +
     obligations).
   - **Deployment profiles:** one compose dev stack; `deploy/{compose,k8s,vm}`
     with kustomize `base/components/overlays`; prod profiles for K8s and
     VM/VPS; non-root `USER 10001`.

Foundry already beats the sim on four of the 13 fixes (scope gate reads the
diff, reviewer silence ≠ approval, CI verdict fails closed, dispositions are
data). What it lacks is exactly G1/G10/G3 plus the four platform capabilities.
That is this transform.

**Roadmap cross-check** (the research-sweep roadmap, item ledger R1–R18):
R8/R15/R16/R10-lite
are closed upstream (rules R-004…R-011). This transform advances **R11**
(parallel read-only fan-out — teams give it its hook), **R13/R17** (evidence
integrity, auditability), and lands the platform items the roadmap never
numbered. Anti-goal **AG1** (no dark factory / auto-merge) is a hard constraint:
nothing here adds a merge path, and the policy engine's `merge_pr` action is
denied to every role, by construction.

---

## 1. G1 — durable journal (`factory/runner/journal.py`)

**What:** an append-only JSONL event log per run, `evidence/runs/<run>/journal.jsonl`.
Every stage transition, gate decision, agent result summary, budget charge, and
finish outcome is one event:

```json
{"seq": 0, "ts": "…", "run_id": "…", "kind": "stage", "stage": "wisdom",
 "actor": "runner", "payload": {…}, "prev_hash": "000…0", "hash": "…"}
```

**Mechanics:** `seq` is monotonic; each event's `hash` covers
`canonical_json(event minus hash)` including `prev_hash`, so the log is a chain
from a 64-zero genesis. Appends are `flush`+`fsync`-equivalent (write-then-flush
per line): a crash loses at most the in-flight line, and `Journal.resume_point()`
reports the last complete event so a resumed run knows what already happened.
`RunLog` keeps writing `run-log.md` + `state.json` exactly as before — the
journal is **additive evidence, never a new source of truth** (if the journal is
unwritable the run logs a warning and continues; evidence integrity must not
become a new way for runs to die).

**Why not just state.json:** state.json is a *snapshot* (last-write-wins,
rewritten in full). A snapshot cannot answer "what did the run do between the
two writes?" — the exact question the stuck-run sweep and the KPI pass ask.
The journal is the difference between a trail and a footprint.

**Rule:** R-012. **Tests:** `test_journal.py` (chain integrity, resume point,
crash mid-append, additive behaviour).

## 2. G10 — hash-chained ledger (`factory/runner/ledger.py`)

**What:** a run-scoped audit ledger over *decision* events (admission, gate
verdicts, scope violations, budget exhaustion, pushes, PR opening, dispositions,
label changes, finish outcome) — the entries a human or an auditor must be able
to trust. Same chain primitive as the journal, plus:

- a **head file** (`ledger.head`: last hash + entry count) written after each
  append, so truncation-then-rechain of the JSONL alone is detectable;
- `verify_ledger(path)` — recomputes the whole chain and reports the first
  divergence (line number, expected vs actual hash) or truncation vs the head;
- a CLI: `python3 -m factory.runner.ledger verify evidence/runs/<run>/ledger.jsonl`
  and `… head <path>` (prints the head hash for anchoring);
- **anchoring:** `_finish` mirrors the head hash into the forge comment (the
  ticket is the durable copy — the Actions workspace is ephemeral). Tamper-evident
  is the honest claim: on a writable filesystem an attacker who can edit the
  JSONL can also edit the head; the anchor (ticket comment + the evidence git
  commit) is what makes tampering *costly and visible*, not impossible. The
  same honesty rule as governance §2b applies: a claimed guarantee that isn't
  built is the failure mode this section exists to prevent.

**Rule:** R-013. **Tests:** `test_ledger.py` (chained verify, edit detection,
truncation detection, head anchoring, CLI exit codes).

## 3. G3 — budget meter (`factory/runner/budget.py`)

**What:** per-run token accounting with a hard ceiling.

- `Budget(limit_tokens, warn_fraction=0.8)`; `charge(usage, stage)` reads
  `input_tokens`/`output_tokens` from every `AgentResult.usage` (the contract
  already carries them — R10-lite telemetry) and accumulates spent tokens and
  `cost_usd` when reported.
- `checkpoint(stage)` returns `(status, snapshot)`; status ∈ `ok | warn |
  exceeded`. The runner checks **before every agent stage** (wisdom, build, each
  fix round): `exceeded` → `_finish(LABEL_NEEDS_HELP, "budget exhausted…")` —
  stop, don't spend more. `warn` → a run-log line + ledger event, run continues.
- Default limit: `None` (unlimited — backward compatible). Profiles set it
  (`ci`/`vm`/`k8s`: 120 000 tokens, the sim's `BUDGET` constant); `local`
  leaves it off so simulations never fail on budget.
- **Loop detection, honestly scoped:** the sim's 3-identical-calls detector
  works because the sim sees every tool call. Foundry's agent boundary is
  per-stage (one `implement` call = one subprocess), so Foundry cannot see
  individual tool calls without streaming the agent's stdout — out of scope for
  the stdlib-first build. What Foundry has instead: the per-stage budget
  checkpoint (a looping agent still burns budget and dies at the ceiling), the
  existing fix-round stall detector (`gates.is_stall`), and the head-moved
  checks. The gap is named in R-014 rather than papered over.

**Rule:** R-014. **Tests:** `test_budget.py` (charge/accumulate, warn threshold,
hard stop at ceiling, missing-usage degrades to zero not crash, budget state in
`state.json`).

## 4. Specialised agent teams (`factory/runner/teams.py`)

**What:** role-specialised agent orchestration over the **unchanged**
`AgentAdapter` protocol — the cleanest seam Foundry has. A team is a registry
entry of `AgentRole`s (name, stage mapping, role instructions, `read_only`
flag); `build_team(name, base_adapter)` returns an adapter that composes
role-specific prompts over the base adapter (stub or Claude) and runs the
existing stages. Because the protocol is unchanged, the runner needs no team
branching: teams are a *composition* concern, and `--simulate` keeps working.

Built-in teams:

| Team | Roles | Stages | Notes |
|---|---|---|---|
| `solo` | — | wisdom → implement → fix_round | today's behaviour, the default |
| `delivery` | architect, developer, reviewer-liaison, qa | wisdom(architect) → implement(developer) → fix_round(reviewer-liaison + qa checklist) | mirrors OJP's BA→spec→architect→dev→QA chain, mapped onto Foundry's three stage hooks |

Per-role provenance falls out for free: R-010 already records
`prompts.<stage>` sha256 prefixes, and each role builds a different prompt, so
the ledger/state shows *which role prompt* produced each stage result. The
`read_only` flag + a `parallel_safe` marker on stage plans are the **hook for
roadmap R11** (parallel read-only fan-out): read-only roles (investigation, QA
review) may one day run concurrently; this transform keeps execution serial and
says so.

**Rule:** none (a capability, not an enforcement rule — teams change *who is
asked what*, not *what may happen*). **Tests:** `test_teams.py` (registry,
protocol compatibility, per-role prompt shas differ, usage aggregation, unknown
team fails loudly).

## 5. Org auth (`factory/runner/authz.py`)

**What:** Foundry's answer to Keycloak realm roles, in Foundry's idiom: an
enforced, deny-by-default role model over forge identities, offline and
stdlib.

- Roles and hierarchy mirror `authorization-model.md` exactly: `admin ⊃
  {operator, approver, viewer}`, `operator ⊃ viewer`, `approver ⊃ viewer`,
  operator and approver **independent**. The hierarchy lives in one place
  (`ROLE_IMPLICATIONS`) — the same discipline as `OpenJCockpitRoles.java`.
- Actions: `ready_ticket`, `run_tick`, `approve_gate`, `change_policy`,
  `view_evidence`, and `merge_pr` — **denied to every role** (AG1 is policy,
  not just code path).
- Identities: GitHub logins from `factory/authz/roles.json`
  (`{"members": {"<login>": ["admin"]}, "owner_is_admin": true}`). Unknown
  login → no role → deny (the `denyAll()` equivalent). A real IdP feed
  (Keycloak realm roles → this file) is a documented swap, not a redesign: the
  enforcement point is `authz.can(login, action)`.
- Wiring: `Runner.admit()` gains a role check (ticket author needs
  `ready_ticket`; the configured `owner` is admin unless roles.json says
  otherwise). The Pulse server keeps its bearer-token auth (different surface,
  documented mapping in governance).

**Rule:** R-015. **Tests:** `test_authz.py` (hierarchy, independence of
operator/approver, deny-by-default, merge never allowed, wiring into admission).

## 6. Policy engine (`factory/runner/policy.py` + `factory/policy/*.json`)

**What:** decisions as data, deny by default — OJP's OPA pattern without the
OPA runtime (Rego needs a Go/JVM host; Foundry is stdlib Python). Policies are
JSON files; the engine evaluates a context against them and returns a
`Decision(effect, reasons[], obligations[])` with effect ∈ `allow | deny |
escalate`.

- `factory/policy/admission.json` — owner-only + template-section admission
  (today's hardcoded `admit()` rules, as data).
- `factory/policy/paths.json` — guarded paths → `escalate` with obligation
  "human review" (mirrors `guarded_paths_touched`; the PR body flag stays).
- `factory/policy/stages.json` — which agent stages a profile may run (a
  profile that must not let the agent edit `factory/**` says so here).
- `factory/policy/budget.json` — default token ceiling + warn fraction.
- **Deny by default:** a context with no matching allow-policy is a deny with
  the reason "no policy allows …" — an unmapped action fails closed like an
  unmapped API route (R-007's philosophy applied to policy).
- Wiring: `Runner.admit()` and the push/PR checkpoints consult the engine when
  one is configured; without one, today's hardcoded behaviour is unchanged
  (additive, backward compatible). Unknown policy file → loud failure at load,
  never a silent skip.

**Rule:** R-016. **Tests:** `test_policy.py` (each policy file, deny-by-default,
obligations propagate to PR body/run log, malformed file fails loudly).

## 7. Deployment profiles (`factory/runner/profiles.py` + `deploy/profiles/*.json`)

**What:** OJP's compose/k8s/vm split, expressed as Foundry runner configs. One
JSON file per profile; `load_profile(name)` validates it (unknown key → error,
fail loud) and produces the full runner configuration: agent, team, forge,
budget, policy dir, authz strictness, evidence dir, checks command.

| Profile | Agent | Forge | Budget | Use |
|---|---|---|---|---|
| `local` | stub | stub | off | `make simulate`, offline demos |
| `ci` | claude (or stub without key) | gh | 120k | GitHub Actions `factory-*.yml` |
| `vm` | claude | gh | 120k | systemd/cron on a VM/VPS (OJP's vm profile) |
| `k8s` | claude | gh | 120k | job-per-ticket (OJP's k8s overlays); resource limits documented, not enforced by the runner |

`preflight()` gains profile awareness (`doctor` reports what the profile
demands: agent CLI present? policy dir? roles.json?). The Makefile keeps
`make simulate` working unchanged (it loads `local`).

**Rule:** none (configuration, not enforcement). **Tests:** `test_profiles.py`
(every shipped profile loads, unknown profile/key fails loudly, profile→Runner
mapping, preflight integration).

---

## 8. What this transform deliberately does NOT do

- **No merge path, ever** (AG1). `merge_pr` is denied by policy *and* absent
  from code, like every other Blocked-tier guarantee.
- **No Rego/OPA runtime, no Keycloak deployment.** The policy engine is
  JSON+evaluator; the authz model is a file-backed role registry. Both are the
  enforcement points a real OPA/IdP would feed — swapping the backend is a
  data change, not a redesign. Claiming otherwise would be the "tier claimed
  but not built" failure governance §2b exists to prevent.
- **No per-tool-call loop detection** (named gap, R-014) — the agent boundary
  is per-stage; streaming tool calls is future work under R11.
- **No changes to the agent's trust model.** Teams compose prompts; they do not
  grant the agent credentials, push rights, or merge rights. `build_agent_env`
  and the deny-list are untouched.
- **No schema changes anywhere** (the digest-idempotency plan's constraint is
  honoured; the one timestamp-precision change in `pulse/store.py` is a write
  format, flagged as a guarded path in the delivery note).

## 9. Rule inventory added

| Rule | One-liner |
|---|---|
| R-012 | every run leaves a durable, chained journal |
| R-013 | decision evidence is hash-chained, verifiable, and anchored to the ticket |
| R-014 | runs meter their token budget and stop at the ceiling |
| R-015 | factory actions are role-gated, deny by default, merge belongs to no role |
| R-016 | policy decisions are data, evaluated deny-by-default, obligations are visible |
