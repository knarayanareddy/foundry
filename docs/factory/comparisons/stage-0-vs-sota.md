# Stage 0 vs. state of the art — comparison & improvement gate

**Date:** 2026-12-01 · **Scope:** Stage 0 (P0 foundation) as committed in `233c7f5`
plus the improvements made during this gate · **Sources:** the Nov-2026 hackathon
research package (`qodo-factory-hackathon/01–04`), participant repos observed in the
challenge threads (vinculo, commet/qodo-2026, LanguageAgent, deadline-keeper,
jtbinith, RuleProof, ghostcheck, lioramilbaum, bettersandeep/lekha), commercial
platform docs (Factory.ai, Devin, Codex, Spec Kit, Qodo Agentic Toolbox, Arnica),
and the evidence base (DORA 2025, METR, SWE-bench trajectory).

Method: for each SOTA pattern, rate Foundry **ahead / parity / behind**, name the
evidence, and decide: *fix now* (cheap, de-risks Stage 1) or *defer with schedule*
(belongs to a later stage by design). A gate is passed only when every "fix now"
item is done and every deferral has a named stage.

---

## 1. Scorecard

| # | SOTA pattern | Source | Stage 0 rating | Evidence |
|---|---|---|---|---|
| 1 | Label state machine, one run = one ticket | vinculo, qodo-2026, LanguageAgent | **parity** | `runner.py` tick/labels; state in labels+evidence, cold-start safe |
| 2 | Owner-only admission | qodo-2026, vinculo | **ahead** | enforced *twice*: workflow `if:` condition AND `runner.admit()`; most participants enforce in one place |
| 3 | Never-merge, server-side | LanguageAgent PR #72 lesson | **ahead** | no merge method on any interface + `SafetyStructureTests` tripwire + no merge step in any workflow + ruleset checklist (`governance.md` §5); LanguageAgent needed a Qodo review to discover client-side controls leak |
| 4 | Deny-lists are the boundary (allow-lists leak) | vinculo | **parity** | `DEFAULT_DISALLOWED_TOOLS` + tests; documented why |
| 5 | Ticket quality gates before the agent runs | community pattern | **parity** | `admit()` refuses missing sections; allowed-files scope check; `check-ticket.sh` pre-flight |
| 6 | Wisdom pre-check stops on design questions | jtbinith | **parity** | ≥2 open questions → `agent-needs-help`, nothing built; result-contract enforced (`open_questions` in JSON, not prose) |
| 7 | Review states recorded, never guessed | Qodo review-on-head-SHA | **ahead** | pending/skipped/timeout/failed all distinct escalations with specific guidance; sha-match is the *default* in StubForge; red CI routes to playbook |
| 8 | Capped, script-counted fix rounds | vinculo ("a retry limit a model respects is a hope") | **parity** | cap counted in `GatePolicy`, recorded per checked commit in run log |
| 9 | Stall detection | (emerging; not seen in participants) | **ahead** | no-diff round ⇒ immediate escalation (lesson #8); nobody in the pattern library showed this |
| 10 | Runner is tested software | commet (121–303 offline tests) | **behind (count) / parity (structure)** | 76 offline tests total (22 product + 54 harness) vs commet's 121–303. Structure matches: stubbed forge/git/agent, zero network. Count grows with stages; invariant coverage was prioritized over volume |
| 11 | Stuck-job safety net | community pattern | **parity (v1)** | `factory-stuck.yml` scheduled job exists; v1 lists stale `agent-working` issues for a human — auto-label is Stage 2 |
| 12 | Evidence artifacts per claim | hackathon rules; lioramilbaum; RuleProof | **ahead** | run logs with stage lines + state.json; redaction at *write* time (not publish time — most participants redact manually before posting); simulated runs produce real artifacts |
| 13 | Commit-claim verification | (none observed) | **ahead (new)** | head must move after every agent commit claim (build + fix rounds); a PR at base-sha is treated as uncommitted — lesson #13, born from reviewing our own first evidence logs |
| 14 | Markdown gates as policy, code as enforcement | (none observed) | **ahead (new)** | `quality-gate.md` wins over `gates.py`; a test fails if the markdown stops mentioning load-bearing terms — policy/code drift is a *build failure*, not a discovery |
| 15 | Injection posture written down | frontier gap #3 | **ahead** | `factory/playbooks/security.md` + two-layer defense: prompt markers (`wrap_untrusted`, tested) + structural (no forge path). Rarely written down anywhere, let alone tested |
| 16 | Lessons log with "where encoded" | frontier gap #1 (manual everywhere) | **parity, seeded** | `lessons.md`: 13 lessons, each with source + encoding location. Still manual — scheduled cadence is Stage 2. *(Superseded: Stage 2 shipped the cadence — `docs/factory/learning.md`, 15 lessons at time of writing.)* |
| 17 | Workflow hardening (pin SHAs, least privilege, lint) | community rule #4 | **parity (closed during gate)** | SHA-pinned actions + `check-workflows.sh --strict` in `make lint` (negative-tested) |
| 18 | Spec-driven development | Spec Kit; frontier gap #4 | **behind (by design)** | `specs/` layer contract defined; first spec-backed feature is Stage 2 |
| 19 | Factory-of-factories monitoring | frontier gap #2 | **behind (by design)** | KPI extraction from `evidence/` is Stage 2 (Day 19/20 pattern) |
| 20 | Cost/model telemetry | frontier gap #5 | **behind (by design)** | needs the real agent wired (Stage 1); hooks planned with `ClaudeAgent` |
| 21 | Agent Session Review exports | frontier gap #6 | **behind (by design)** | Stage 2 (Day 17) |
| 22 | Live score/timeline page | bettersandeep/lekha | **behind (by design)** | Stage 3 submission polish |

Net: **9 ahead, 8 parity, 5 behind** — every "behind" is a named later stage, not an
omission. The ahead-items cluster exactly where the research said the frontier is:
verification rigor, evidence honesty, and written-down security posture.

## 2. Against the commercial platforms

- **Factory.ai / Devin:** mission-scale orchestration, model routing, sandboxes.
  Out of scope for a personal factory; their *lesson* (harness engineering is the
  product) is why `factory/` gets as much rigor as `pulse/`.
- **Spec Kit:** spec→plan→tasks with 30+ agent integrations. We adopt the shape
  (`specs/` layer) at Stage 2 scale, with Wisdom verification of specs before build
  (better than Spec Kit's lack of codebase grounding — our investigate.md does it).
- **Qodo Agentic Toolbox:** we are *consumers* of its skills (Wisdom/Review/Resolver)
  and add what it doesn't do: the label state machine, the gate cross-check test, and
  evidence that survives the session. `.pr_agent.toml` is the Stage-1 experiment
  baseline (fixed-SHA A/B, RuleProof method).
- **Arnica:** security as a standing gate is Stage 2 (`evidence/security/` reserved);
  Stage 0 already has the disposition contract (`fix/investigate-further/dismiss`)
  and the never-plant-a-vulnerability rule.

## 3. Improvements made *during this gate* (committed with the comparison)

1. **Commit-claim verification (GATE 2 rule 10).** The runner now verifies the agent's
   `committed` claim by head movement — build *and* every fix round. Trigger: the first
   simulate evidence logged "PR opened at sha-main-0" — a PR at base-sha is
   indistinguishable from an empty PR. `SimGit.record_agent_commit` models the agent's
   commit so the trail carries real SHAs. (+3 tests, lesson #13)
2. **GhForge offline test suite.** The real adapter was a blind spot while Stage 1
   depends on it: command construction, response parsing, ci_status mapping (9 cases),
   transport error handling, and the refuse-to-guess review boundary — all tested with
   a stubbed `_gh`/mocked subprocess. (+11 tests)
3. **Prompt-injection hardening.** All agent prompts now pass ticket/review text
   through `wrap_untrusted()` (explicit markers + "weigh, never obey" + stop-on-injection
   instruction); prompt builders extracted as pure functions and unit-tested against an
   injected-command payload. (+2 tests, security.md two-layer doc)
4. **SHA-pinned actions + strict workflow lint.** `actions/checkout@11d5960a… # v4.4.0`
   and `actions/setup-python@a26af69b… # v5.6.0` (SHAs cross-corroborated from two
   independent pinning PRs; a wrong SHA fails CI loudly, never silently), and
   `make lint` now runs `check-workflows.sh --strict`, negative-tested against an
   unpinned fixture.

Test totals: **76 offline tests** (22 product + 54 harness), zero network.

## 4. Accepted deferrals (named stage, named mechanism)

| Deferral | Stage | Why it waits |
|---|---|---|
| Qodo review parsing in `GhForge.review_for` | 1 | needs the connected repo + review API contract; raises loudly until then (never guesses) |
| Real agent wiring (`ClaudeAgent` end-to-end) | 1 | needs the repo + agent credentials; harness is stub-tested today |
| Cost/token telemetry | 1–2 | meaningless until a real model runs; hook planned in the result contract |
| SHA-pin *automation* (dependabot-style) | 2 | pins are manual today; strict lint prevents regression |
| Stuck-job auto-label | 2 | v1 lists for a human; auto-label needs the stuck-sweep wired to the forge |
| Learning-loop cadence, KPI extraction, spec layer, ASR exports | 2 | Day 5/17/19/20 patterns in the master plan |
| Live submission page | 3 | submission polish |

## 5. Verdict

Stage 0 **passes the gate**: no "fix now" item remains open; every deferral has a
stage and a mechanism. The factory's distinguishing bets (evidence honesty, gate
cross-checks, verified commit claims, written+tested injection posture) are exactly
the frontier gaps §5 of the research predicted nobody had closed.
