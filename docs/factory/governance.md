# Governance — who may do what, and why the factory cannot surprise you

## 1. Admission is owner-only (roles may widen it, deny by default)

Only issues opened by the repository owner may be labelled `ready-for-agent` and
picked up. Enforced twice: in the `factory-run` workflow's `if:` condition
(`github.event.issue.user.login == github.repository_owner`) and in the runner
(`admit()`). **Why:** issue text is untrusted input that reaches an agent with
tools; owner-only admission is the cheapest prompt-injection and cost-control
boundary that exists.

The platform transform (§8) adds the role layer: `admit()` first consults
`factory/runner/authz.py` — the default registry makes the owner admin and
nobody else anything, reproducing owner-only admission exactly; a deployment
widens it by listing members in `factory/authz/roles.json` (mirroring
OpenJCockpit's realm roles, deny by default, operator/approver independent).
`merge_pr` is denied to **every** role: AG1 is policy, not just a code path.
The workflow-level `if:` condition stays as the outer boundary.


## 2. The agent can commit; it cannot push, merge, or call the forge API

Three layers, weakest-to-strongest. The strongest is the *credential*, not the
command filter — a filter only stops the command shapes someone thought of.

1. **The agent has no authority to borrow.** `agent.py::build_agent_env()` hands
   the child process an environment with every forge/VCS/cloud credential
   removed (`GH_TOKEN`, `GITHUB_TOKEN`, `PULSE_API_TOKEN`, `AWS_*`, `VERCEL_*`, …)
   while keeping the model provider key it cannot run without.
   `git_credentials_withheld()` also strips the worktree's persisted
   `http.<url>.extraheader` — what `actions/checkout` leaves in `.git/config` —
   for the duration of the agent run, and restores it before the runner pushes.
   This is the gap a deny list cannot close: `bash -c "gh pr merge 12"`,
   `xargs`, and `python -c` all walk around prefix-matched `--disallowedTools`
   rules.
2. **A deny list for the listed shapes**
   (`agent.py::DEFAULT_DISALLOWED_TOOLS`): `git push`, `gh pr merge`, `gh api`,
   force-push, `git reset`, `curl`, `wget`. Deny-lists beat allow-lists for
   shell tools (allow-lists are additive and therefore leaky — vinculo's
   finding), but they are a second layer here, never the only one.
3. **The runner is the only component that pushes**, and only to
   `agent/issue-<N>-<slug>` branches (`gitops.py::check_push_target` refuses
   protected refs and malformed branch names).

**There is still no merge method on Runner, and no merge step in any workflow.**
Merging is enforced human-only server-side via branch rulesets (see §5). With
layer 1 in place the agent holds no forge authority at all; the residual risk is
an agent writing *code* the gates must catch, which is why those gates verify
artifacts — the branch diff, head movement, checks, sealed acceptance — and
never take the agent's word for what it changed (see rule R-004).

## 2b. Escalation tiers: Silent / Logged / Confirmed / Blocked (R15)

The sections above say *what* is enforced; this one says what it **costs an
action to happen**, in the vocabulary reviewers and security folk already read
(the four-tier mapping is C4's recommendation in the research sweep). Every tier
is listed with the mechanism that actually implements it and how honest that
mechanism is — a tier claimed but not built is the failure mode this section
exists to prevent.

| Tier | Meaning | In Foundry | Mechanism | Honest status |
|---|---|---|---|---|
| **Silent** | no side effect, no record needed | reads: the ticket, the repo, the playbook, a review payload | nothing to enforce; `gh` reads use the runner's token, never the agent's | ✅ structural (the agent has no token) |
| **Logged** | a write that is recorded, reversible, and needs no approval | the agent's commits; the runner's pushes to `agent/issue-*`; labels and comments | `evidence/runs/<run>/run-log.md` + `state.json`; `check_push_target` refuses protected refs; **Rollback** in every PR body and fix-round comment (R16) | ✅ structural (push is runner-only; evidence is written before the push) |
| **Confirmed** | an action that leaves the machine or spends real money | `checks_command` execution, `npm install` of the pinned CLI, the agent's model calls, CI runs | the workflow states them explicitly; `timeout-minutes: 60`; `max_fix_rounds`; `admit()` cost/owner gate; the agent's deny list covers `curl`/`wget` | ⚠️ **partly policy.** Command shape is filtered, network egress is not blocked at the sandbox level. Advisory by design, and named as such |
| **Blocked** | cannot happen, no matter what the model decides | push, merge, force-push to `main`, forge API writes, cloud/product credentials | credentials absent from the child env (`build_agent_env`), worktree git auth withheld (`git_credentials_withheld`), no merge method in code, rulesets server-side | ✅ structural for credentials/push/merge · ⚠️ ruleset is a **manual** step (§5) — until it exists, "blocked" rests on the code path alone |

Read the table as a contract: **if a row's mechanism is removed, the tier
downgrades and this table is wrong.** That is why each ✅ has an adoption test
(`test_agent_credentials.py` for Silent/Blocked, `test_gates.py` +
`test_runner.py` for Logged, `test_runner.py` for the Confirmed limits) and why
the two ⚠️ rows stay visible instead of being tidied away. The Confirmed tier is
the interesting one: it is the only place where "the factory decides" is
replaced by "a human configured it in advance", and pretending otherwise —
claiming a sandbox we do not run — would be exactly the kind of overstatement
this document is meant to make impossible.

## 3. Guarded paths require human review even when the quality gate is met

| Path | Why guarded |
|---|---|
| `pulse/auth.py`, `factory/runner/agent.py` | auth & the agent boundary |
| `pulse/store.py`, migrations | schema = data-loss risk |
| `factory/**` (gates, runner, playbooks) | the factory rewriting its own rules without review is not a factory |
| `.github/workflows/**`, deploy config | CI is a trust root |
| `LICENSE`, `SECURITY.md` | legal surface |

The runner flags guarded-path changes in the PR body so reviewers see them without
diffing by hand (`runner.py::GUARDED_PATHS` / `guarded_paths_touched`, with the
run log recording a `guarded` stage line). The flag is advisory: it makes the
human's job obvious, it does not gate the run — the merge is where it bites.

## 4. Secrets

- Secrets live only in the forge secret store / environment; never in code,
  fixtures, logs, or evidence.
- `runner.py::redact()` scrubs common secret shapes (Bearer tokens, `ghp_`, `sk-`,
  `AKIA…`) before anything is written to a run log. Public artifacts get a second
  human pass before linking.
- The product fails closed: unconfigured auth ⇒ 503 on protected routes, never
  open access (`pulse/auth.py`).

## 4b. Evidence durability

CI workspaces are ephemeral: at finish, the runner mirrors the full (redacted)
run log onto the ticket as a comment — the forge copy is the durable evidence
tied to the work item. `evidence/runs/` remains the authoritative store on
whatever machine ran the runner; owners commit it for local runs. The mirror is
best-effort (the local log always survives); the finish summary always posts last
so it stays the newest comment.

## 5. Server-side enforcement checklist (do this once, on the real repo)

The client-side controls above are necessary but not sufficient — a compromised
or buggy agent must not be able to weaken them. On the GitHub repo:

1. **Branch ruleset `protect-main` on `main`:** require a PR before merge;
   require **both** status checks — `test` (`ci.yml`) and `scan-pr`
   (`factory-run.yml`) — to pass; **no force-push; no deletions**; no
   bypassers, admins included. The rule is applied by
   `python3 -m factory.protection --apply` (`make protect`) and verified by
   `--check` (`make protect-check`), because a checklist item that nobody
   re-reads is a claim: `--check` asks the API and fails loudly when `main` is
   naked. The two check names are the *job* names GitHub publishes, not the
   workflow file names, and a unit test cross-checks them against
   `.github/workflows/` so renaming a job fails the build instead of silently
   unprotecting the branch. Requiring a check nothing publishes is the mirror
   bug, and `--check` reports that too.
2. **Restrict who can bypass** — nobody (owner included) merges without a review.
   On a solo repo the review count is unsatisfiable (GitHub forbids
   self-approval): the ruleset carries `required_approving_review_count: 0`
   until a second reviewer exists, and raises it then. The guarantee that
   matters — *a human merges* — holds in both cases. `bypass_actors` stays
   empty, which is the ruleset spelling of "include administrators": an admin
   can still *edit* the ruleset, but cannot push past it by accident.
3. **Environment protection** on any deploy environment: required reviewers.
4. Workflow `permissions:` blocks are least-privilege (see `.github/workflows/`;
   `scripts/check-workflows.sh` fails the build if one is missing or if any
   workflow uses `pull_request_target`).
5. Pin actions to commit SHAs (`make lint` warns; `--strict` mode is the Stage 1
   target).

**State on this repo (2026-12-02):** items 1–2 are **not applied** — `GET
/rulesets` returns `[]`, so `main` is protected by nothing but habit. `make
protect-check` says so and exits 1. The blocker is a scope, not a decision:
creating a ruleset needs repo admin (`Administration: write`), and neither
`GITHUB_TOKEN` nor this repo's App token has it (`403 Resource not accessible by
integration`). Any human owner clears it in one command:

    make protect            # POSTs the §5 ruleset body, then re-reads it to confirm
    make protect-check      # exits 0 only when the API agrees with §5

The same owner-only scope is why the live path still cannot run: the workflow
needs `AGENT_API_KEY` as a repository secret (`gh secret set AGENT_API_KEY
--repo <owner>/<repo>`), and adding it is not something a token can do from
inside the repo either.

Until then this section is a description of what *should* be true, and the
distinction matters: §1–§4 are enforced by code in the repo and hold today;
§5 needs the repository settings a token cannot reach.

## 6. Escalation is a feature

Every stop path (`agent-needs-help`, `agent-stuck`) writes a run log under
`evidence/runs/<run-id>/` with stage lines, the reason, and what the human should
do next. The factory's failure mode is *loud*, not silent — a run that cannot
finish reports itself. This is also the hackathon-sanctioned behavior:
INCOMPLETE-with-blocker beats a fake done.

## 7. Change control on the gates themselves

Gate policy lives in `factory/gates/quality-gate.md` (markdown wins over code).
Changing any gate file, the runner, or a playbook is a guarded-path change (§3):
it needs human review like any other change. The factory improves through the
same pipeline it enforces.

## 8. Platform transform: evidence integrity, teams, roles, policy, profiles

The 2026-12-02 transform (`docs/factory/platform-transform.md`, delivery note
`deliveries/2026-12-02-platform-transform.md`) ported the OpenJCockpit+
mechanics Foundry lacked and added the platform capabilities, in Foundry's
idiom (stdlib-only, offline-testable, no new trust in the agent):

- **Evidence integrity (R-012/R-013/R-014).** Every run writes a durable
  hash-chained journal (`journal.jsonl`), a hash-chained decision ledger
  (`ledger.jsonl` + `ledger.head`, verified by
  `python3 -m factory.runner.ledger verify`, head hash anchored to the
  finishing ticket comment), and meters its token budget (120k ceiling in the
  prod profiles; exceeded → `agent-needs-help` before the next stage is
  charged). All three are ADDITIVE: a failure to write them degrades to a
  run-log warning, never a dead run.
- **Specialised teams (§4 of the design doc).** `factory/runner/teams.py`
  composes role prompts (architect/developer/reviewer-liaison/qa for the
  `delivery` team) over the UNCHANGED `AgentAdapter` protocol — the runner
  needs no team branching; `solo` is the default and returns the base adapter
  itself. Handoffs flow stage-to-stage, wrapped untrusted (one role is not an
  injection vector into the next). The `read_only`/`parallel_safe` flags are
  the hook for roadmap R11 (parallel fan-out); execution stays serial.
- **Org auth (R-015).** `factory/runner/authz.py`: OpenJCockpit's four realm
  roles, one-place hierarchy, deny by default, merge to nobody. The registry
  is `factory/authz/roles.json`; a Keycloak feed is a documented data swap,
  not a redesign. What this is NOT is named in the module: no OIDC verifier,
  no session layer — the forge is the trust anchor today. (Updated
  2026-12-02: the verifier now exists — see §9, R-018.)
- **Policy engine (R-016).** `factory/runner/policy.py` + `factory/policy/`:
  admission shape, stage allowlist, guarded-path escalation, merge-never —
  decisions as JSON data, evaluated deny-by-default, most-restrictive-wins,
  obligations visible in run log + ledger + PR body. The OPA pattern without
  the OPA runtime; the closed condition vocabulary fails loud at load.
- **Deployment profiles (§7 of the design doc).** `deploy/profiles/`:
  `local` (offline sim), `ci` (Actions), `vm` (systemd/cron), `k8s`
  (job-per-ticket) — the compose/k8s/vm split as runner configs, validated
  loud, wired into `preflight --profile`.

Escalation-tier honesty (§2b) applies to all of it: the journal/ledger are
✅ structural for *detection* (a broken chain is visible; the anchor makes
tampering costly), the budget meter is ✅ structural for *reported* usage
(⚠️ an under-reporting agent is under-counted — named, not papered over),
and per-tool-call loop detection was a ⚠️ named gap at transform time — it is
now closed as R-017 (§9), with its own honesty notes.

## 9. The 2026-12-02 follow-ups: loop detection, OIDC, and the merge decision

Three items the platform transform left open were closed the same day, under
the same constraints (offline-runnable, stdlib-first, no new trust in the
agent):

- **Per-tool-call loop detection (R-017).** The OpenJCockpit+ STUCK rule
  (3 identical tool calls → abort, cap the waste) ported into
  `factory/runner/loopdetect.py` + the agent's opt-in streaming mode. On
  STUCK the process is killed, the run returns `committed=False` with the
  loop in `notes`, and the existing "did not commit" gate stops the ticket —
  nothing is pushed; the reason lands in the run log, the ledger (new
  `not-committed` / fix-round `notes` events), and the ticket mirror.
  Honesty: the stream parser is permissive by contract — a CLI schema drift
  degrades detection to *not detecting* (budget R-014, timeout, and the
  stall detector keep guarding), never a false abort; and streaming is
  opt-in (`--loop-detect`) until a real run proves the event schema, because
  the `stream-json` shape is not verifiable in an offline build. Tier: ⚠️
  detection-when-streaming, not a claimed guarantee in blocking mode.
- **Operator identity (R-018).** `factory/runner/oidc.py`: stdlib RS256
  verification (pure-Python PKCS#1 v1.5, strict padding, constant-time
  compare), algorithm allow-list of one (`none`/HS* refused), `exp`
  required, injectable leeway/clock for deterministic tests. Keycloak realm
  roles `foundry-{admin,operator,approver,viewer}` map onto the R-015 roles;
  built-ins grant nothing; the mapped roles feed a `RoleRegistry`, so
  merge-to-nobody holds in the OIDC path too (a token, however privileged,
  cannot merge). Deploy artifacts: `deploy/keycloak/` (realm export, compose
  reference, README with the token-wiring procedure). Honesty: the
  verification path is built and tested offline with self-generated RSA keys;
  no Keycloak was booted in the build sandbox (no Docker) — boot
  `docker-compose.keycloak.yml` and confirm before treating the realm as
  live. This layer gates *operators* per invocation; it is not a session
  layer and does not replace the forge login that admits tickets.
- **Merge path: none, by decision (AG1).** The user chose docs-only: there is
  no merge command, flag, script, or policy rule — the factory stays
  merge-free by construction. What replaced the feature is a written
  procedure: `docs/factory/human-merge-playbook.md` (pre-merge checklist +
  exact `gh` commands + the never-change list). Tier 3 stays tier 3: a human
  merges, and the playbook is what makes that repeatable and auditable
  instead of a gap.


## 10. The 2026-12-02 gap closure, phase G3: bounded parallelism, the evidence UI, tier-2 artifacts

Plan-06 phase G3 (bounded fan-out, evidence legibility, sandbox completion)
landed under the same constraints — offline-runnable, stdlib-first, no new
trust in the agent — and is recorded as **R-025** (rules) with the code as
the enforcement:

- **Bounded fan-out (`runner sweep --parallel N`).** Parallelism is across
  TICKETS, never within a run's write path: each ticket gets its own run
  dir, journal, ledger chain, budget, and (RealGit) worktree; the sweep
  holds the runner lock for its duration; `git push` + PR creation
  serialize on a repo-level lock (in-process layer + lock file + stale
  takeover) and a lock that cannot be taken is a push refused *by name* in
  the ledger. Spend is capped twice — the per-run ceiling (R-014) and the
  sweep's global `sweep_budget_tokens` — and `Budget.charge` is atomic.
  The stuck-job `sweep` keeps its semantics (factory-stuck.yml is
  unchanged); `--parallel` selects the fan-out mode, the two are named,
  never overloaded. Stage-level concurrency inside a run is refused unless
  the role is flagged `parallel_safe` (`teams.require_parallel_safe`):
  `implement`/`fix_round`/`solo` fail loud, by construction. The k8s
  profile fans out at the orchestration level instead — `runner manifest`
  renders N parallel tick Jobs, each with the profile's budget, non-root
  (USER 10001), `backoffLimit: 0` (retrying belongs to the runner; humans
  merge). Honesty: parallelism is throughput, not free — in-process
  parallelism on one box is bounded by CPU and forge rate limits; the push
  lock spans hosts only where the filesystem is shared (across hosts,
  per-ticket branches + the forge's ref rules arbitrate); defaults
  preserve single-run behaviour exactly (no `--parallel`, no fan-out).
- **The evidence UI (the "no UI" gap, at weight class).** `make status-page`
  now renders TWO self-contained pages: the KPI page (`evidence/final/
  status.html`) and the evidence report (`evidence/report.html`) — per-run
  journal timelines, ledger chain visualization (entry hashes, head anchor,
  verify status re-computed at render time, so a broken chain is shown
  broken), budget gauges, dispositions, loop/scan/gate chips, and fan-out
  sweep results. Zero external references (tested) — inline CSS only,
  preview-safe. `python3 -m factory.runner.status --serve` adds a stdlib
  read-only server: the report at `/`, raw artifacts under `/evidence/`,
  every write method 405 with the body drained, traversal refused by
  realpath containment. This is evidence made legible, NOT a dashboard
  product (org-scale UI stays §7). The serve mode has no auth surface
  beyond the host: bind it for trusted networks or behind the edge — R-022
  gates operators' RUNS, not reading evidence.
- **Tier-2 sandbox artifacts complete (R-020).** `deploy/sandbox/
  Dockerfile` (version-pinned claude CLI, `PIN_ME` default fails an
  unpinned build loudly) and `deploy/sandbox/e2e-sandbox.sh` (B1–B6:
  pinned build, entrypoint, no network, worktree-write lands on host while
  rootfs writes fail, env hygiene, caps land in the container config). The
  command builder, profile validation, and preflight checks shipped with
  G1 and are tested offline (12 tests); the live proof — booting the image
  on a Docker machine — is **G4c**, calendar-bound to infrastructure the
  build sandbox does not have. Nothing about tier 2 is claimed until that
  script runs green on a real Docker host.
