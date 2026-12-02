# Foundry vs. the 2026 frontier — an extensive comparison and startup roadmap

**Date:** 2026-12-02 · **Scope:** this repo at `9f1d251` (post-PR #10)
**Question:** if we take Foundry to market as a *one-stop software factory at the
frontier*, where is it genuinely ahead, where is it lacking, and what should we
build next?

**Method.** Read the code and docs here first (the claim column below is checked
against files, not memory), then surveyed the 2026 market and the research
literature: OpenJCockpit (the platform this repo borrowed from), the commercial
factories (Factory, Devin/Cognition, Warp Factories, Harness Cosmos/Augment,
Cursor, Claude Code, Codex, GitHub Copilot cloud agent, 8090), the open ones
(OpenHands, Mastra Factory, open-factory, open-software-factory, agentic-software-
factory), the sandbox/infra layer (E2B, Modal, Northflank, Daytona), and the
evaluation literature (SWE-bench Verified, Terminal-Bench 2.0/2.1, METR time
horizons, harness-variance papers). Vendor numbers are labelled as vendor
numbers; where only a vendor states something, it is marked **[claim]**.

**Bottom line.** Foundry is **ahead of essentially everyone on the control
plane** — evidence chains, policy-as-data, deny-by-default roles, metered budget,
structural never-merge — and **behind on almost everything a buyer touches**:
there is no product surface, no tenancy, no identity federation, no first-party
evaluation, no sandbox isolation worth the name, and no published number that
proves the harness is better than a stock agent CLI. The market has moved from
"can an agent write a PR" (settled) to "can I govern, measure and trust a fleet
of them" (wide open). That is precisely where Foundry's differentiator sits —
and precisely where it currently has no shippable product. Three bets and a
180-day plan follow.

---

## 0. What changed in the market since the Nov-2026 snapshot in this repo

The earlier comparisons (`docs/factory/comparisons/stage-0-vs-sota.md` …
`stage-3-vs-sota.md`) were written against the hackathon cohort: mostly
single-agent, single-repo, label-triggered toys. The field that Foundry would
now sell into looks different.

| Shift | Evidence (2026) | Consequence for Foundry |
|---|---|---|
| **Consolidation** | Codegen → ClickUp (standalone discontinued Jan 2026); Augment → Harness ("Harness Cosmos", Oct 2026); Cognition absorbed Windsurf into Devin Desktop | Standalone "agent that opens PRs" is not a company. Control plane, distribution or vertical depth is |
| **Factory-as-a-product** | Factory: $150M Series C at $1.5B (Apr 2026) **[claim]**; Warp Factories launched Aug 2026 (early access) with evals, scorers and self-improvement; 8090 sells an "AI-native SDLC control plane" at $200/user/mo and up to $1M/yr managed | The category has a name and a price band. Table stakes now include intake, evals, and a dashboard |
| **Harness > model** | Terminal-Bench 2.0: same model (Opus 4.6) scored 58.0%–74.7% across seven harnesses — a 16.7-pt spread at ±2.5 CI; SWE-bench Verified bash-only board: 66.6%–76.8% across nine models on one scaffold | The thing worth selling is the harness. Which means the thing worth *proving* is harness quality — we currently cannot |
| **Benchmark rot** | OpenAI's Feb-2026 audit: ≥59.4% of the hard subset had flawed tests rejecting correct fixes; every frontier model could reproduce gold patches; OpenAI stopped reporting Verified | "We score X on SWE-bench" is now a liability. Private evals on the customer's own tickets are the credible claim |
| **Reliability ceiling** | METR: Opus 4.6 sustains 718.8 min at 50% success but only 69.9 min at 80% | Autonomy is a distribution, not a level. A factory must be designed around the 80% horizon: gates, not heroics |
| **Interoperability** | MCP spec 2026-07-28 (97M monthly SDK downloads, 42,753 servers by Oct 2026); A2A v1.0 (Mar 2026, 150+ orgs, signed Agent Cards); ACP (Zed) for editor↔agent | An agent platform that cannot be composed is a dead end. We have an MCP *server*; no A2A, no ACP |
| **Enterprise baseline** | SSO (SAML/OIDC) + SCIM, RBAC at org/project/env, SIEM-exportable audit, microVM isolation, BYOC, data residency, SOC 2 Type II (ISO 42001 appearing) | A procurement checklist exists and Foundry fails most of it today. This is a product problem, not a docs problem |

---

## 1. The map: who is actually in this market

Five layers, and it matters which one we claim to be in.

| Layer | Players (2026) | What they sell | Openness |
|---|---|---|---|
| **Autonomous SWE vendor** | Devin/Cognition, Factory, Warp Factories, Harness Cosmos, 8090, Copilot cloud agent, Cursor Cloud Agents, Claude Code cloud, Codex Cloud | "Give us a ticket, get a PR" + dashboards, integrations, enterprise controls | Closed |
| **Open factory** | OpenJCockpit, OpenHands, Mastra Factory, open-factory (Agent Skill), open-software-factory, agentic-software-factory | Self-hosted pipeline: spec → build → verify → review → PR | Apache-2.0 / MIT |
| **Harness/CLI** | Claude Code, Codex CLI, opencode, Aider, Cline, Goose, Droid CLI | The loop + tools + context management for one agent | Mixed |
| **Infra** | E2B (Firecracker), Modal (gVisor), Northflank (microVM), Daytona | Sandboxes, isolation, BYOC, GPU | Closed APIs |
| **Adjacent** | Greptile, Graphite Diamond, CodeRabbit, Qodo, Bugbot, Sentry Seer | Review, merge queues, bug triage | Closed |

Foundry today spans **open factory** (the pipeline) and **harness adjunct**
(the runner that wraps a CLI). It does not have a vendor layer at all: no hosted
service, no dashboard product, no tenancy, no support story.

---

## 2. OpenJCockpit, head to head

OpenJCockpit is the closest thing to a direct competitor and the source of much
of Foundry's platform-transform vocabulary (profiles, policy, roles, ledgers).
It is real, active (414 commits, releases through `v0.1.8`, last commit
2026-12-01) and Apache-2.0.

**What it is.** A Java 25 / Spring Boot multi-service stack: a control plane
(`ai-control-service`), an agent service (`embabel-agent-service`) on the
Embabel agent platform, a Git MCP server, Keycloak for identity, LiteLLM as model
gateway, OPA for policy, an `embabel-agent-runtime` that executes
configuration-driven agents, and React frontends. Deployment profiles: local
compose, Kubernetes, VM/VPS.

**What it does.** Specialised agents (business analyst → solution architect →
developer → QA) run specification-driven workflows; **every workflow start and
every tool call is checked by OPA**; human approval gates are optional and
configurable; each run produces a Git branch with a checkpoint commit per agent;
**default workflows never open a PR or merge on their own**.

**What it has that Foundry does not** (this is the gap list that actually bites):

| Capability | OpenJCockpit | Foundry |
|---|---|---|
| Multi-tenant control plane | Keycloak realm, tenant bindings, per-tenant model aliases | single-tenant, `factory/authz/roles.json` |
| Agent catalogue as **data** | agent definitions served from `/agent-definitions`, last-known-good cache, catalogue snapshots pushed from the control plane | prompts live in `factory/playbooks/*.md`, no catalogue, no versioning service |
| Skills marketplace | yes (SkillsMarketplace controller, marketplace compose profile) | playbooks + rules on disk, no registry |
| Spec control plane | OpenJControlTower: interview → small specs capped at 6 per batch → DAG validation → human approval → OPA → dispatch; repo-native `specs/NNN-slug/{spec,plan,tasks,review}.md` | `specs/` layer + red contract tests in `tests/spec/`, but no interview flow, no DAG, no dispatch freeze |
| Policy breadth | Rego packs for writer roles, allowed Git hosts, four-eyes, minimum acceptance criteria, secret detection **in specs**, dispatch freeze/roles; denial names its reasons | `factory/policy/{paths,stages}.json` + Rego backend at parity 73/73 on our own matrix — narrower surface (paths/stages), but see §3 |
| Evidence export | run evidence export incl. **PDF** (PDFBox, Nov 2026) | JSON/Markdown evidence + HTML pages, no signed/PDF export |
| A2A | inbound A2A endpoints + agent cards + external A2A services | MCP server only |
| UI | React dashboards + e2e (Playwright) | read-only static HTML + a JSON evidence server |
| Deployment | compose / k8s / VM, first-class | GitHub Actions first; k8s manifest renderer, no Helm/operators |

**What Foundry has that OpenJCockpit does not** (defend these):

| Capability | Foundry | OpenJCockpit |
|---|---|---|
| Durable, hash-chained **journal + decision ledger**, verifiable and anchored to the ticket (`factory/runner/journal.py`, `ledger.py`) | yes, tested, `make verify-ledger` | evidence exists, no chained/verifiable ledger |
| **Metered budget** per run with ceiling and warn threshold (`budget.py`, 120k live) | yes | no per-run metering; LiteLLM gateway does not cap per run |
| Review **adapters** that normalise real bot payloads and never guess (`reviews.py`, `qodo.py`) | yes, fixture-tested, staleness-aware | not a first-class surface |
| **Commit-claim verification** (head must move; a PR at base-sha counts as uncommitted) | yes | not observed |
| **Stall/loop detection** at the tool-call level (`loopdetect.py`) | yes | not observed |
| Honest escalation contract (`agent-needs-help`, run-log mirror on the ticket) | yes | approval gate, but no "self-report the blocker" contract |
| Deterministic state machine where **labels are the source of truth** (cold-start safe) | yes | workflow state is server-side |
| Policy↔code drift as a **build failure** (markdown gate must mention load-bearing terms) | yes | not observed |

Honest reading: OpenJCockpit is **the stronger product** and Foundry is the
**stronger audit trail**. It has a UI, tenants, identity, a marketplace and
deployment modes; we have a ledger, a budget meter and a much stricter notion of
what counts as evidence. Its own README warns that the shipped stack is a local
development environment (seed credentials, Docker socket exposed, coarse authz)
— so the product advantage is not yet a *trust* advantage.

---

## 3. Scorecard — 34 patterns, rated with evidence

Scale: **ahead** (we do something the market mostly does not), **parity**
(expected for the category), **behind** (a buyer would notice), **absent**
(not in the product at all). Evidence column points at what exists *here*; the
market side is sourced in §7.

| # | Capability | Market norm 2026 | Foundry | Evidence |
|---|---|---|---|---|
| 1 | Label/intake state machine | tickets from GitHub/Linear/Jira/Slack | **parity** (GitHub issues + manual dispatch) | `factory/runner/runner.py`, `tick` |
| 2 | Intake breadth (Slack, Jira, Linear, Teams, Sentry) | 4+ connectors is normal | **absent** | only `issues` events |
| 3 | Owner-only admission, enforced twice | usually once | **ahead** | workflow `if:` + `admit()` |
| 4 | Structural never-merge | vendor policy or OS permissions | **ahead** | no merge method anywhere; `SafetyStructureTests` |
| 5 | Policy engine, deny-by-default, obligations | OPA in the good ones, ad-hoc in most | **ahead** | `policy.py` + `factory/policy/*.json`, OPA backend `policy_opa.py` |
| 6 | Policy coverage breadth | paths, roles, providers, hosts, four-eyes | **parity** (5 packs: admission, budget, paths, stages, tools) | `factory/policy/` |
| 7 | Role model / RBAC | org/project/env scopes | **behind** (roles hierarchically independent, no scopes/tenants) | `authz.py`, `factory/authz/roles.json` |
| 8 | SSO / OIDC identity | SAML/OIDC + SCIM | **behind** (OIDC operator token designed, no IdP) | `oidc.py`, `oidc_login.py` |
| 9 | Multi-tenancy | per-tenant isolation in the good ones | **absent** | none |
| 10 | Deployment modes | cloud, BYOC, self-host, air-gap | **behind** (Actions-first; k8s renderer only) | `deploy/profiles/*.json`, `manifest` |
| 11 | Sandbox isolation | microVM (Firecracker/gVisor) per session | **behind** (worktree/docker) | `sandbox.py` `VALID_SANDBOXES` |
| 12 | Parallelism | fleets of agents/PRs | **parity (limited)** | `sweep --parallel`, `manifest --jobs` |
| 13 | Durable scheduling/queue | Temporal-class orchestration | **behind** (Actions concurrency + lock files) | `push_lock`, `factory-stuck.yml` |
| 14 | Context: repo index | structural/graph engines + embeddings | **behind** (stdlib keyword index) | `index.py` |
| 15 | Memory across runs | curated knowledge layers | **parity (thin)** | `memory.py`, `memory_digest` |
| 16 | Model routing / fallback | multi-provider, per-stage | **ahead as data** | `models.py` (`STAGES`, `load_routes`) |
| 17 | Budget/cost control | usually none per run; per-tenant quotas | **ahead** | `budget.py`, 120k ceiling live |
| 18 | Cost in money, not tokens | dashboards, chargeback | **behind** | `budget.py` records `cost_usd` if the agent reports it; no rate card applied |
| 19 | Evidence: durable, chained, verifiable | logs + screenshots | **ahead** | `journal.py`, `ledger.py` |
| 20 | Evidence export for auditors | PDF/API export | **behind** | `report.py` HTML only |
| 21 | Review automation | first-party + Bugbot/Greptile class | **parity via adapters, behind on first-party review** | `reviews.py`, `qodo.py`, `scan.py` |
| 22 | In-loop security scan | secret/SAST before push | **ahead (scoped waivers)** | `scan.py`, `factory/scan-allowlist.json` |
| 23 | Human-in-loop UX | dashboards, Slack approvals | **behind** (issue comments only) | run-log mirror |
| 24 | Approval gates as configuration | per-workflow gates | **parity** (labels + escalation) | `docs/factory/approval-workflow.md` |
| 25 | Spec-driven development | interview → specs → DAG | **parity (thin)** | `specs/`, `tests/spec/` |
| 26 | First-party evaluation harness | scorers, private evals, self-improvement PRs | **absent** | `factory/kpi.py` measures runs, not quality |
| 27 | Published credibility numbers | "$X on SWE-bench / Y% merge rate" | **absent** (zero live runs) | — |
| 28 | Product surface | dashboards, trace views, replay | **behind** (static HTML + JSON server) | `report.py`, `status.py` |
| 29 | Run replay / determinism | some replay, mostly not | **behind** (journal enables it, no replay mode) | `journal.py` resume point only |
| 30 | Protocol interop | MCP + A2A; ACP for editors | **parity on MCP, absent on A2A/ACP** | `mcp.py` |
| 31 | Extensibility/marketplace | agent + skill registries | **absent** | playbooks on disk |
| 32 | Compliance posture | SOC 2 Type II, ISO 27001/42001 | **absent** | none |
| 33 | Observability export | OTel/metrics/SIEM | **behind** (KPI + monitor, no export) | `kpi.py`, `monitor.py` |
| 34 | Governance of the gates themselves | rarely addressed | **ahead** | `protection.py`, `check-workflows.sh`, §5 |

Tally: **9 ahead, 8 parity, 12 behind, 5 absent.** The pattern is unmistakable —
everything that runs *inside* a run is strong, everything that makes it a
*product* is missing.

---

## 4. The gap register — what "lacking" actually means

Ranked by "would a paying team notice in week one".

**G1 — No product surface.** A read-only static report and a JSON evidence
server are not a dashboard. Buyers expect: run list with status, per-run trace,
diff view, approval buttons, cost per run, and a searchable audit log. Every
competitor has this. *(effort L)*

**G2 — No first-party evaluation.** The harness literature says the harness is
worth 10–17 points on Terminal-Bench; we have no way to show ours is better than
`claude` in a `while` loop. `factory/kpi.py` counts runs, not outcomes (merge
rate, defect density, review churn). Without private evals on real tickets we
cannot price, sell, or improve deliberately. *(effort M, highest leverage)*

**G3 — Single-tenant by construction.** `authz.py` is a flat roles file; there is
no tenant boundary anywhere, no per-tenant policy, no per-tenant budget, no
per-tenant evidence. Market reality: multi-tenant or single-tenant-BYOC,
pick one and say so. *(effort L)*

**G4 — Identity stops at "operator token we cannot issue".** `oidc.py` verifies
tokens nothing issues. No SSO, no SCIM, no session→human mapping, which is the
first line of every enterprise procurement questionnaire. *(effort M with
Keycloak, L from scratch)*

**G5 — Sandbox isolation is a worktree or a container.** For code from an
untrusted origin (a PR, a customer's repo), the market baseline is a microVM per
session with default-deny egress. `docker` tier exists; there is no network
policy, no resource caps story, no snapshot/restore. *(effort M — buy, don't
build)*

**G6 — Context layer is a stdlib keyword index.** `index.py` ranks files by
token overlap and imports; competitors ship structural code graphs and claim
large token savings (Augment: ~33% lower consumption **[claim]**). Cheap win:
use the index we have to *cut tokens*, and measure the delta. *(effort S–M)*

**G7 — Protocol position is half-built.** `mcp.py` is genuinely good (governed
stdio server, snapshot-based queue) but there is no A2A server/client, no ACP, so
Foundry cannot be composed into an enterprise agent mesh, and cannot consume
another vendor's agents. *(effort M)*

**G8 — Review is delegated to bots we do not control.** The adapters are
excellent; the *capability* is rented. If CodeRabbit/Devin/Qodo change shape or
price, quality changes. A first-party review pass (diff-aware, policy-aware) is
the natural next step and we already have the diff, the policy engine and the
scanner. *(effort M)*

**G9 — Money is not modelled.** `budget.py` accumulates `cost_usd` only if the
agent reports it; there is no rate card applied, no per-ticket spend roll-up, no
projection. "What does a PR cost?" is the first question a CFO asks. *(effort S)*

**G10 — Observability does not leave the building.** KPI/Monitor write files. No
OTel traces, no metrics endpoint, no SIEM export. *(effort M)*

**G11 — Compliance is a blank page.** No SOC 2, no ISO 42001, no DPA/subprocessor
list, no retention statement. Foundry's *architecture* is unusually well suited
to answering these (evidence chains, deny-by-default, never-merge) — the paper
is missing, not the substance. *(effort M, mostly writing + audit)*

**G12 — Scheduling is GitHub Actions.** Concurrency groups and lock files are a
fine v1 and a bad v3: no priorities, no fairness, no multi-repo, no retry
semantics beyond the job. `manifest` renders k8s Jobs but nothing reconciles
them. *(effort L)*

**G13 — Escalation is a comment on an issue.** The contract is right
(`agent-needs-help` + run-log mirror); the delivery is 2010. Slack/Teams/email +
an inbox with "act / re-label / close" is table stakes. *(effort S–M)*

**G14 — Nothing is published.** Zero live ticks have ever run. There is no
number — merge rate, cost per PR, escape rate — that a buyer can weigh. This is
the single most damaging gap because it makes every other claim unverifiable.
*(effort S to start, continuous)*

**G15 — Replay is impossible in practice.** The journal records a resume point
and the ledger is verifiable, but you cannot re-run a past decision offline to
answer "why did it escalate here?" — the artefact exists, the tool does not.
*(effort M)*

**G16 — Python-shaped assumptions.** Rules, scans and spec tests are
Python-centric; a Java or TS customer gets a weaker factory on day one.
*(effort M)*

---

## 5. Three strategic bets for "one-stop shop"

The market has three viable shapes. Foundry can plausibly win one and only one
in the next two quarters.

### Bet A — "The governed factory" (control plane, trust as the product)
Sell what competitors treat as paperwork: verifiable evidence chains,
policy-as-code with obligations, deny-by-default roles, metered budgets, a
structural never-merge guarantee, and a drift check that goes red when governance
degrades. Buyer: regulated engineering orgs (fintech, health, public sector) and
platform teams who must answer "who let the agent do that?".
**Why us:** nobody else has a hash-chained decision ledger anchored to the work
item. OpenJCockpit has better *breadth*, not better *proof*.
**Risk:** procurement still demands SOC 2 + SSO + tenancy — Bet A without G3/G4/G11
is unsellable.

### Bet B — "The harness that measures itself" (evaluation as the product)
Publish harness numbers on Terminal-Bench 2.1-class tasks *and* on a private
corpus, then sell the loop that turns production failures into eval cases and
eval regressions into policy rules. Warp is gesturing at this ("scorers",
"self-improvement proposals"); nobody has made it the core.
**Why us:** the evidence substrate already records every decision and its inputs
— an eval case is a replayed journal, which we almost have (G15).
**Risk:** costs real engineering and needs discipline to avoid hill-climbing the
benchmark (the literature's explicit warning).

### Bet C — "The vertical factory" (one-stop for a niche)
Own one domain end-to-end (e.g. Java/Spring enterprise modernisation, or
data-pipeline maintenance) where the context, compliance rules and verification
are domain-specific. OpenJCockpit is Java-first *and* general; a vertical wedge
beats a general one for a young company.
**Why us:** `deploy/profiles/*.json` + policy files + sealed acceptance checks
already express per-deployment rules; a vertical is a profile plus a playbook
pack plus verification.
**Risk:** smaller TAM; the product surface gap (G1) hurts just as much.

**Recommendation: A as the wedge, B as the moat, C as the beachhead.** Concretely:
pick one regulated vertical to prove A on (30 days), build the eval harness (B)
in parallel because it produces the proof A needs, and treat the vertical pack as
the sales artefact. Do not attempt G3/G4/G11 breadth until one design partner has
signed — but *do* fix G14 immediately, because it costs one secret and one
labelled ticket.

---

## 6. Roadmap — 180 days, sequenced by "what makes the next claim true"

Each item names the gap it closes and the artefact that proves it.

### Weeks 0–2 — make the existing claim testable (cheap, unblocks everything)
1. **Take the first live run.** `gh secret set AGENT_API_KEY`, then Run workflow
   on one real ticket. Publish the run id, outcome, cost and human minutes.
   *Proves:* G14 partially. *Blocks:* everything else's credibility. **[S]**
2. **Apply `protect-main`.** `make protect` (needs admin) so the governance check
   goes green and the offer is not hollow. **[S]**
3. **Rate card + money.** Apply `factory/runner/models.py` rates to
   `budget.py` charges; emit cost-per-PR into `kpi.py`. *Closes:* G9. **[S]**
4. **Ten-run ledger page.** `make status-page` variant that prints, for the last
   N runs: outcome, tokens, dollars, rounds, escalations, and ledger verify
   status. *Closes part of:* G1/G14. **[S]**

### Weeks 3–8 — the proof layer (Bet B, the moat)
5. **Private eval harness.** `factory/evals/`: a case = (repo state, ticket, hidden
   acceptance check). Runner replays each case headlessly against two harnesses
   (ours vs a bare CLI loop) and reports pass@1, cost, and wall-clock. *Closes:*
   G2, G15. **[M]**
6. **Harness ablations.** Toggle: wisdom pre-check, loop detection, index
   shortlist, fix-round cap, review adapters. Publish deltas.
   *Proves:* the harness is worth money. **[M]**
7. **First-party review pass.** Diff + policy + scan → structured findings with
   dispositions, so review does not depend on a third-party bot. *Closes:* G8. **[M]**
8. **Run replay.** `factory.runner.runner replay <run-id> --decisions` from
   `journal.jsonl` + `state.json`, offline, deterministic. *Closes:* G15. **[M]**

### Weeks 9–16 — the product layer (Bet A, the wedge)
9. **Dashboard v1** (read-only): runs, traces, diffs, evidence, ledger verify,
   cost. Ship it on Vercel in front of `status` as the existing `deploy/` plan
   intends. *Closes:* G1. **[L]**
10. **Approval inbox** with Slack notification (act / re-label / close), reusing
    the escalation contract. *Closes:* G13. **[S–M]**
11. **Tenant boundary v0.** `tenant` field through policy, budget, evidence paths
    and authz; one process per tenant until it hurts. *Closes part of:* G3. **[M]**
12. **SSO via OIDC + a realm.** Make `oidc.py` real against Keycloak; map token
    claims to roles; record the mapping in the ledger. *Closes part of:* G4. **[M]**
13. **Evidence export.** Signed JSON bundle + PDF (the artefact auditors ask for),
    with a verifier CLI. *Closes:* G20→G11 groundwork. **[M]**

### Weeks 17–26 — the scale layer (only if a design partner signs)
14. **Sandbox tier 3:** microVM (E2B/Firecracker or gVisor) with default-deny
    egress and a per-run resource cgroup. *Closes:* G5. **[L, buy]**
15. **A2A server** exposing the factory as an agent (Agent Card, task states) so
    it composes into an enterprise mesh. *Closes:* G7. **[M]**
16. **Queue/scheduler** replacing Actions concurrency: priorities, fairness,
    retries, multi-repo. *Closes:* G12. **[L]**
17. **OTel export** for runs, tool calls, policy decisions. *Closes:* G10. **[M]**
18. **Compliance pack:** data-flow/retention statement, subprocessor list, access
    control model, deployment options, then SOC 2 Type II readiness.
    *Closes:* G11. **[M/L, mostly writing]**

**Sequencing rule:** nothing in weeks 9–26 starts before item 1 (a live run) has
happened. A factory with no live evidence is a very well-tested hypothesis.

---

## 7. How we would know it is working

| Metric | Why it matters | Source of truth | First target |
|---|---|---|---|
| Live runs completed | the only thing that makes claims real | `evidence/runs/` | 10 in 30 days |
| Merge rate (agent PRs merged / opened) | the market's headline number (Devin claims 67% **[claim]**; an arXiv study reports 68.0% PR acceptance vs 79.9% Codex, 72.6% Claude Code) | ledger + forge | ≥60% |
| Human minutes per merged PR | the actual cost saving | run log timestamps + review events | <15 min |
| Defect escape rate | quality, not just throughput (Greptile's Apr-2026 analysis: 0.038 critical issues per 10k merged lines for Devin vs 0.099 human baseline **[claim]**) | post-merge issues tagged agent | ≤ human baseline |
| Cost per merged PR | the CFO question | budget + rate card | instrument first, then set |
| Escalation honesty | our signature: an escalated run must name a real blocker | run log contract | 100% of escalations name a next action |
| Ledger verify rate | evidence integrity | `make verify-ledger` | 100% |

---

## 8. What is genuinely defensible (do not trade this away)

1. **Evidence that survives scrutiny.** Hash-chained journal + ledger, verifiable
   offline, anchored to the ticket. Nobody in the comparison set does this.
2. **Policy as data, with visible obligations.** The OPA-parity work means the
   same rules run in-process and in a real engine; a denial names its reason.
3. **Structural never-merge.** Not a setting: there is no code path. That is a
   sales argument a security reviewer can accept in one reading.
4. **Metered autonomy.** A hard ceiling per run, recorded per charge, is rarer
   than it should be in a market that bills by tokens.
5. **Honesty as a product property.** "Not done" is reported as not done;
   required checks that cannot run are failures, never passes. Every competitor's
   marketing claims the opposite posture; we can show it in the artefacts.
6. **The gates govern themselves.** `protection.py`, `check-workflows.sh` and the
   markdown↔code drift test are a governance story about the governance story.

The strategic risk is not that these are wrong. It is that they are **invisible**
without a product surface and **unprovable** without a live run and an eval
harness. Fixing those two is the entire company for the next six months.

---

## 9. Honest limits of this study

- **Vendor figures are claims.** Devin's 67% merge rate, Factory's valuation,
  Augment's 33% token reduction, Warp's evals — none independently reproduced
  here. Treat as positioning, not measurement.
- **Benchmarks are contaminated and harness-dependent.** Any number we publish
  must come with the harness and the task set, or it is noise. The literature is
  explicit that model-only comparisons are now meaningless above ~75%.
- **OpenJCockpit's shipped stack is explicitly not production-hardened** by its
  own README (seed credentials, Docker socket, coarse authz). Its product
  breadth is real; its trust posture is not yet ahead of ours.
- **This repo has never run a ticket for real.** Every "ahead" rating above is a
  statement about *design and tests*, not about observed production behaviour.
  That distinction belongs in every pitch until item 1 of the roadmap is done.
- **The comparison set moves monthly.** Consolidation (Codegen→ClickUp,
  Augment→Harness) means today's comparator is tomorrow's feature of somebody
  else's suite.

---

## 10. Sources

Accessed 2026-12-02. Vendor claims are labelled as such in the text.

- OpenJCockpit (platform, agent runtime, control tower): github.com/OpenJCockpit/OpenJCockpit ·
  github.com/OpenJCockpit/OpenJCockpit-Agent-Runtime · github.com/OpenJCockpit/OpenJControlTower
- Harness variance: ai.blocksize.hr/blog/en/ai-coding-benchmarks-swe-bench-frontierswe-terminal-bench-2026 ·
  arxiv.org/html/2605.23950 · datanorth.ai/blog/harness-engineering-the-complete-guide-to-ai-agent-scaffolding
- Benchmark state: codersera.com/blog/ai-agent-benchmarks-state-of-leaderboard-may-2026
- Market maps and pricing: composio.dev/content/best-ai-software-factories ·
  mastra.ai/articles/best-software-factory · agentastic.dev/compare/best-ai-software-factory-tools ·
  resources.rework.com/tools/ai-coding/best-devin-alternatives · hyscaler.com/insights/best-autonomous-ai-software-engineering-tools
- Enterprise baseline: northflank.com/blog/enterprise-ai-coding-agent-deployment ·
  northflank.com/blog/enterprise-ai-remote-coding-environments ·
  spiritt.ai/resources/guides/most-secure-ai-agent-platforms-for-enterprises ·
  sim.ai/library/enterprise-ai-agent-governance-pricing
- Protocols: crystl.dev/blog/agent-communication-protocols · casys.ai/blog/mcp-a2a-acp-agent-protocols ·
  getmaxim.ai/articles/agent-communication-protocols
- Adjacent open factories: open-factory (ludmal.com/blog/software-factory-for-coding-agents) ·
  github.com/open-software-factory/software-factory · github.com/schurik/agentic-software-factory
