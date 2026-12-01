# Governance — who may do what, and why the factory cannot surprise you

## 1. Admission is owner-only

Only issues opened by the repository owner may be labelled `ready-for-agent` and
picked up. Enforced twice: in the `factory-run` workflow's `if:` condition
(`github.event.issue.user.login == github.repository_owner`) and in the runner
(`admit()`). **Why:** issue text is untrusted input that reaches an agent with
tools; owner-only admission is the cheapest prompt-injection and cost-control
boundary that exists.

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

1. **Branch ruleset on `main`:** require PR before merge; require ≥1 approving
   review (owner); require status checks (`ci`) to pass; **no force-push; no
   deletions**; include admins.
2. **Restrict who can bypass** — nobody (owner included) merges without a review.
   On a solo repo this is unsatisfiable (GitHub forbids self-approval): use
   `--approvals 0` until a second reviewer exists, and raise it then. The
   guarantee that matters — *a human merges* — holds in both cases.
3. **Environment protection** on any deploy environment: required reviewers.
4. Workflow `permissions:` blocks are least-privilege (see `.github/workflows/`;
   `scripts/check-workflows.sh` fails the build if one is missing or if any
   workflow uses `pull_request_target`).
5. Pin actions to commit SHAs (`make lint` warns; `--strict` mode is the Stage 1
   target).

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
