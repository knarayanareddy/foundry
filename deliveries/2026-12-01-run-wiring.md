# Run wiring — the agent installed, the reviewer read correctly

**Shipped:** 2026-12-01 · **Scope:** make a live tick possible on a real repo
(pinned agent + model), and make review detection work for the bots that
actually review this repo — then answer, honestly, how much of Stage 4A is done.

Prior deliveries: [foundation](2026-12-01-foundation.md) (0–2),
[independent review](2026-12-01-independent-review.md),
[scope gate + agent credentials](2026-12-01-scope-gate-and-agent-credentials.md) (F1, F3),
[forge wiring + gate fidelity](2026-12-01-forge-wiring-and-gate-fidelity.md) (F2, F4, F5, F6, F8).

---

## 1. What shipped

**The agent.** `factory-run.yml` now has a `Model key present?` step (fails in
seconds with an actionable `::error::`, instead of burning an hour and leaving
an `agent-stuck` ticket that reads like a factory fault) and an `Install the
agent CLI` step pinned to `@anthropic-ai/claude-code@2.1.334`. The tick step
exports `ANTHROPIC_API_KEY` from the `AGENT_API_KEY` secret — the only
credential the agent process receives — plus `FOUNDRY_AGENT_MODEL` for the
model pin, read by a new `runner.agent_model()` helper (`""` and unset both mean
"CLI default"). `build_agent_env()` strips `GH_TOKEN`/`GITHUB_TOKEN` from the
child process and the worktree's git auth is withheld for the run, so the
install does not widen the agent's authority (R-005 unchanged).

**The reviewer.** The repo's bots do not use `/pulls/<n>/reviews` at all: on
PRs #1 and #5 both review endpoints are *empty*, while Codex and CodeRabbit
publish to `/issues/<n>/comments`. `review_for` now fetches all three payloads
and `factory/runner/reviews.py` picks the first adapter with a verdict **for the
pushed head SHA**: Qodo (unchanged parser) → Codex (its
`<!-- codex-review-state:v1 … -->` block) → CodeRabbit (skip notice →
`skipped`). Codex counts as clean only on an explicit
`has_any_findings: false`; findings it will not enumerate are `failed`; stale
SHAs are ignored; an unreadable payload is `failed`. Codified as
[R-008](../factory/rules/R-008-reviewer-silence-is-not-approval.md).

**Runbook.** §0 no longer claims "Qodo … already working, per owner" — it was
not true here (no Qodo app; CodeRabbit skips repos under 10 stars), and the
costly part was that the claim looked verified. §3 is rewritten as a
per-bot table of *where each verdict actually lives*, with the two live lessons.

## 2. Verify

```bash
make ci                                    # 183 tests: 22 + 155 + 6, all green
python3 -m unittest factory.runner.test.test_reviews -v
grep -n "claude-code@\|AGENT_API_KEY\|FOUNDRY_AGENT_MODEL" .github/workflows/factory-run.yml
```

Expected: `CI: all green`; 16 review-adapter tests OK; the three wiring lines
visible in the workflow.

## 3. Evidence

- Adapter fixtures are the **real** payloads from this repo (2026-12-01, PR #1),
  trimmed but not edited: Codex `running` state block and CodeRabbit's
  `<10 stars` skip notice.
- Live run `46772676626` (issue #2, 7 s): failed at *Preflight (agent, forge,
  repo)* with step 5 skipped, no label change, no comments — the designed
  fail-fast. That run is why the key check and the install step exist.
- `gh api repos/knarayanareddy/foundry/pulls/{1,5}/reviews` and
  `.../pulls/{1,5}/comments` → `[]`; `.../issues/{1,5}/comments` → both bots.

## 4. Known gaps / INCOMPLETE

| Gap | Closed by |
|---|---|
| **No successful live tick yet.** Everything here is readiness; the first real build is still unrun. | Stage 2 "first factory-delivered PR" |
| **`protect-main` ruleset does not exist.** `POST /repos/.../rulesets` with the App token → `403 Resource not accessible by integration` (rulesets are admin-only). The code-level backstop (no merge path, `check_push_target`) holds; the server-side one does not. | manual UI step, `governance.md` §5 |
| **Devin Review yields no verdict.** It publishes a check run only; the adapter correctly contributes nothing rather than inventing a pass. | adapter, if a payload appears |
| **No Qodo on this repo.** The Qodo path is fixture-tested but has never seen a live Qodo review here. | install Qodo, or accept Codex as the reviewer of record |
| `has_unresolved_findings: true` is treated as "findings exist, cannot enumerate" → `failed`, i.e. escalate. Correct but coarse: the runner cannot fix what it cannot read. | Codex adapter upgrade, if its comment starts listing findings |

## 5. Stage 4A — status, measured against the roadmap's own definition

The roadmap (Phase 4A of the planning package, `qodo-software factory.zip` — not
part of this repo) records its own state:
"R1 and R2 IMPLEMENTED … **R8/R15/R16/R10-lite remain open.**" So Phase 4A is
**partially complete**, and the phrasing matters:

| Item | Requirement | Status |
|---|---|---|
| R1 | Prompt-injection red-team fixtures (outcome-invariance + payload containment) | ✅ done — `test_injection.py`, 16 tests |
| R2 | Sealed-envelope acceptance checks (GATE 3c) | ✅ done — `test_sealed.py` |
| R8 | Review-triage heuristics in `resolve-findings.md`: suggested-code findings first, skepticism toward long prose, extra scrutiny on functional-defect claims; disposition log feeds rule mining | ❌ open |
| R15 | Silent / Logged / Confirmed / Blocked tiered-gate vocabulary in `governance.md` | ❌ open |
| R16 | Rollback-transparency line in the playbook + PR template | ❌ open |
| R10-lite | `agent_version` + `prompt_sha` in `state.json` | ❌ open — and now cheaper: the CLI version is pinned in the workflow, so recording it is a constant, not a probe |

R8/R15/R16/R10-lite are all small, doc-and-telemetry items with no live-run
dependency; none of them block a tick. They are the natural next stage.
