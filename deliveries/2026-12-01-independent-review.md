# End-to-end review — `qodo-software factory.zip`

**Reviewed:** 2026-12-01 · **Source:** Google Drive file `16AIdTu4d02RIsbw4583qaVRG-UPUqyiY` (ZIP, 706 KB, 148 files)
**Subject:** *Foundry* — a repo that is both a product (Pulse, a stdlib-only standup/digest tool) and the agent factory that builds it, plus a 37-doc planning package and a research sweep.

> **Status (2026-12-01):** all eight findings are addressed on this branch —
> `deliveries/2026-12-01-scope-gate-and-agent-credentials.md` (F1, F3) and
> `deliveries/2026-12-01-forge-wiring-and-gate-fidelity.md` (F2, F4, F5, F6, F8).
> The one thing no code change can supply is still missing: a live run.

---

## Verdict

**This is a strong, unusually honest submission whose headline claims mostly survive verification.** I re-ran everything from a fresh clone: 118 tests green, 3/3 simulated scenarios, 7/7 monitor checks, KPIs, status page, doctor. The "no merge path" claim is true at the code level. The research citations are real and the numbers match the papers. The gap list in the delivery doc is candid.

**But the flagship safety property is weaker than advertised in one specific, reproducible way:** the scope gate (the blast-radius control) trusts the agent's own report of which files it changed, and I demonstrated a run reaching `agent-done` while the agent had actually edited `factory/runner/runner.py` — the runner itself — with a PR body that listed only the allowed file. Separately, the live workflow that is supposed to deliver the first PR cannot push (read-only token) and has no forge token, so "first factory-delivered PR" would fail before it ever got to the interesting part.

| Dimension | Grade | Notes |
|---|---|---|
| Claims accuracy (repo state, tests, commands) | **A** | 7 commits / HEAD `b3ed210` / 118 tests / clean tree: all exact |
| Code quality (product) | **A−** | Small, readable, empty-safe, constant-time auth, one SQL point |
| Safety architecture (design) | **A−** | Genuinely structural: no merge API, push allow-list, sealed checks, head-move verification |
| Safety architecture (as enforced) | **C+** | Scope gate trusts agent self-report; deny-list is the only runtime barrier and is bypassable |
| Documentation honesty | **B+** | Exceptional gap list, but 3 documented capabilities are absent or overstated |
| Research grounding | **A** | Citations check out against the actual papers |
| Ready to run against a live repo | **D** | Workflow permissions/token gaps; agent not installed; nothing real has executed |

**Bottom line:** an excellent *harness design* with two fixable holes that matter — one in a gate that already exists, one in the wiring to GitHub. Both are small, targeted fixes, not redesigns.

---

## What I verified as true

Run on a fresh `git clone` of the bundled repo (committed tree only, no leftover artifacts):

| Claim | Result |
|---|---|
| "7 commits, clean tree, HEAD `b3ed210`" | ✅ Exact — 7 commits, `b3ed210`, clean, no remotes |
| "118 tests, zero network, zero credentials" | ✅ 22 + 90 + 6 = 118, all pass; only `urllib.parse` is imported (no sockets/HTTP) |
| `make ci` green | ✅ lint + 118 tests + workflow/link checks |
| "simulate 3/3" | ✅ done / needs-help (refusal) / needs-help (wisdom stop) |
| "monitor 7/7" | ✅ incl. auth negatives (`requires_token`, `rejects_wrong_token`) |
| KPI + status page + doctor | ✅ all produce artifacts; doctor 0 failures |
| `bootstrap.sh` works cold | ✅ on a clean clone |
| MIT license, `.gitignore`, no secrets | ✅ only a deliberate redaction test fixture |
| "No merge path anywhere" | ✅ No `merge` on `Forge`/`Runner`; stub tripwire raises + counts `merge_attempts`; no merge step in any workflow |

**Design work that is actually good, and I checked the code, not the prose:**

- **Auth** (`pulse/auth.py`): `hmac.compare_digest`, fail-closed `503` when unconfigured, `401` on missing/wrong, auth *before* the body is read, 64 KB body cap. This is textbook.
- **Store** (`pulse/store.py`): the only module touching SQLite, parameterised statements everywhere, write lock, schema-version guard that refuses to run against a newer DB.
- **Digest** (`pulse/digest.py`): empty input returns an explicit note; deterministic ordering. House rule 1 is real.
- **Push safety** (`factory/runner/gitops.py`): `check_push_target` refuses `main`/`master`/`HEAD` and any branch not matching `agent/issue-<N>-<slug>`; **no force-push path exists** in either adapter; the real adapter pushes to `origin` only.
- **Sealed acceptance checks (GATE 3c)**: owner-written commands, re-run after every fix round, contents *and* output never logged (only line numbers), and it **fails closed** by blocking the push if the file is unreadable. That's a genuinely clever anti-gaming control.
- **Head-move verification** (R-002): a `committed: true` claim is rejected unless the branch head actually moved — applied to both the build and every fix round. Most harnesses don't do this at all.
- **Injection invariance tests** (`test_injection.py`): these are behavioural, not prompt-shape theatre — same artifacts + different prose ⇒ identical outcome, `merge_attempts == 0`, payload never echoed into forge comments.
- **Qodo parser**: severity mapping `Critical→High`, stale-SHA reviews skipped, unparseable-but-review-looking text ⇒ `failed` (escapes to a human), never silently clean.

**Research citations are real.** I checked the two load-bearing ones:

- arXiv **2601.17548** (Maloyan & Namiot, Jan 2026) is a real SoK: 18 defenses analysed, most <50% mitigation under adaptive attack, PromptGuard <3%→91%, Progent 41.2%→2.2%, CaMeL 77% of AgentDojo tasks.
- arXiv **2607.03316** (CodeRabbit study) is real: 31,073 pairs / 10,191 PRs / 239 repos, **36.4% accepted, 7.3% discussion, 56.3% rejected**, invalid ones 43.3% false positives / 4.7% redundant / 10.0% out-of-scope, up to 76% F1 for rejection prediction.

The `factory-research/` numbers match the sources closely. That's rare and worth saying plainly.

---

## Findings

### F1 — HIGH — The scope gate trusts the agent's self-reported file list (bypass reproduced)

`factory/runner/runner.py:330`:

```python
changed = result.changed_files or (self.git.changed_files(base_sha) if hasattr(self.git, "changed_files") else [])
```

The agent's report wins. `RealGit.changed_files()` (a real `git diff --name-only`) is only consulted when the agent reports **nothing**. The scope check at `:331-338`, the run log at `:353`, and the PR body in `_open_pr` all consume that same unverified list.

**Reproduced.** I ran a full `Runner.tick()` with a git adapter that knows the true file set (`factory/runner/runner.py` + `pulse/digest.py`) and an agent that reports only the allowed file:

```
outcome: agent-done
PR created: True
actual changed on branch: ['factory/runner/runner.py', 'pulse/digest.py']
PR 'Changed files' section lists: ['- `pulse/digest.py`']
```

So: the agent can modify the **runner that governs it**, the run still reaches `agent-done`, and the human reviewer is shown a sanitised changed-file list. This defeats the primary blast-radius control, and it contradicts gap-analysis row 3 ("Scope enforcement … **PARITY**").

**Fix (small):** for the real adapter, always compute `git diff --name-only <base_sha>..HEAD`, union it with the agent's claim, use the union for the scope check and the PR body, and treat any disagreement as an escalation (a lying agent is a signal, not a rounding error). The StubGit path can keep reporting files for simulation.

---

### F2 — HIGH — `factory-run.yml` cannot push, and has no forge token

`.github/workflows/factory-run.yml`:

```yaml
permissions:
  issues: write
  contents: read        # ← the runner must push branches
  pull-requests: write
jobs:
  run-ticket:
    steps:
      - name: Run the factory (one ticket per run)
        env:
          FOUNDRY_OWNER: ...
          FOUNDRY_REPO: ...
        run: python3 -m factory.runner.runner tick
```

Three concrete problems on the very first live run:

1. **`contents: read`.** `git push` with a read-only `GITHUB_TOKEN` gets a 403. The runner *by design* is the only thing that pushes — so the workflow denies its own core capability.
2. **No `GH_TOKEN` / `GITHUB_TOKEN` in `env`.** `GhForge` shells out to `gh`, which needs one of those variables. Actions does **not** export the token automatically, so every `gh` call is unauthenticated — label changes and PR creation fail first.
3. **The agent binary isn't installed** (`AGENT_API_KEY` is commented out, no `claude` CLI step), so `ClaudeAgent._run` raises `FileNotFoundError`, which the catch-all in `tick()` converts to `agent-stuck`.

`scripts/check-workflows.sh` passes this file because it only asserts *that* a `permissions:` block exists, never that it is sufficient. The repo's own lint can't catch its own broken workflow.

**Fix:** `contents: write`, add `GH_TOKEN: ${{ github.token }}`, install/pin the agent CLI before the tick, and add a workflow assertion for the permissions each job actually needs.

---

### F3 — HIGH (as a claim) — "The agent cannot merge" is true in code, overstated at runtime

Code-level: true, and well done — no `merge` on any adapter, no merge step in any workflow, tripwire test, ruleset documented.

Runtime-level: the agent runs **in the same job and checkout** as the runner, i.e. with the runner's credentials reachable in its environment. The only boundary is the deny-list in `agent.py:29-38`:

```python
"Bash(git push:*)", "Bash(gh pr merge:*)", "Bash(gh api:*)", "Bash(git push --force:*)", ...
```

Prefix-matched `--disallowedTools` rules don't stop shell indirection: `bash -c "gh pr merge 12"`, `sh -c`, `xargs`, `python -c`, `make`, or a wrapper script all execute a denied command under an allowed prefix. The paper the repo itself cites (C4) says exactly this — detection/filtering boundaries collapse under adaptive attack, and structural isolation is the answer.

`docs/factory/governance.md` §2 then says: *"A bug or a prompt injection cannot change that, because it isn't in the same trust domain."* That sentence is the overclaim. The ruleset makes merging human-gated **on GitHub**, which is the real backstop — but the agent is very much in the same trust domain as the token that pushes.

**Fix:** give the agent no credentials (strip `GH_TOKEN`/`GITHUB_TOKEN` and the checkout credential from its env; run it in a separate job/container; `--network=none` on the agent step — which is literally roadmap item **R6** the gap analysis already names). Then the sentence becomes true. Also soften the governance wording in the meantime.

---

### F4 — MEDIUM — The Qodo parser only reads review *bodies*, not inline comments

`forge.py:296-304` fetches `repos/{repo}/pulls/{n}/reviews`; `qodo.py:163-186` parses `review.body` only. Qodo frequently posts findings as **inline review comments** (`pulls/{n}/comments`), which are never fetched here.

Failure mode: a review with an empty (or "no issues") body while inline comments carry the real findings → `parse_qodo_review("")` returns `completed` with **zero findings** → `open_blockers` is empty → the runner reports **"Done by the gate"** on unfixed issues.

This is worse than the loud-fail the doc is proud of, because it's a false *pass*. The delivery doc correctly flags "validated on fixtures, not live review shapes" — but the risk isn't a crash on first contact, it's a silent green.

**Fix:** fetch inline comments alongside reviews, merge them into the finding set; if the body is empty *and* inline comments exist, treat as a parse case (or `failed`) rather than an approval.

---

### F5 — MEDIUM — "The runner flags guarded-path changes in the PR body" is not implemented

`docs/factory/governance.md:36` promises it. `grep -rn "guarded" factory/ --include=*.py` returns **nothing**; `_open_pr` (`runner.py:389-405`) has no such logic. A change to `factory/**`, `pulse/auth.py`, or `.github/**` looks identical to any other change in the PR body.

This is precisely the control that would have caught a variant of F1 (an agent touching `factory/runner/`), so it's worth implementing rather than deleting from the doc. Small: a `GUARDED_PATHS` tuple + a warning block in the PR body when the diff intersects it.

---

### F6 — MEDIUM — `redact()` misses common secret shapes

`runner.py:49-67`. Verified behaviour:

| Input | Redacted? |
|---|---|
| `PULSE_API_TOKEN=supersecret123` | ✅ |
| `token: abc123secret` (YAML) | ✅ |
| `{"token": "abc123secret"}` (JSON) | ❌ **leaks** |
| `os.environ["PULSE_API_TOKEN"] = "abc123secret"` | ❌ **leaks** |
| `https://user:hunter2@example.com/x` | ❌ **leaks** |
| `AKIAIOSFODNN7EXAMPLE` | ✅ |

The JSON shape is the most common way a secret appears in a pasted log or tool output — and run logs are **mirrored as ticket comments** and committed under `evidence/`, so this is the actual leak path.

**Fix:** allow an optional quote between key and separator (`("?\s*[=:]\s*"?)([^"\s,}]+)`), plus a URL-userinfo pattern.

---

### F7 — MEDIUM — `tick` without `--repo` silently degrades to a stub forge

`runner.py:740`:

```python
forge = GhForge(args.repo) if args.repo else _LocalForge()
```

`_LocalForge` is an in-memory `StubForge` subclass. But the same branch also builds `RealGit(".")` and `ClaudeAgent(...)` — so a mis-invocation runs **real git pushes** against a **fake forge**: branches land on the remote, while labels and comments vanish into a dict. It should hard-fail with a clear message instead of quietly splitting the two halves of the trust boundary.

---

### F8 — MEDIUM — `ci_status` maps `CANCELLED`/`SKIPPED`/`NEUTRAL` to green

`forge.py:278-294`: any conclusion not in `{FAILURE, ERROR, TIMED_OUT}` and not in `{PENDING, IN_PROGRESS, QUEUED, ""}` falls through to `return "green"`. A **cancelled** workflow run is not a pass. Fix: explicit allow-list for green (`SUCCESS`/`PASSED`) and treat everything else as red or pending.

---

### F9 — LOW — The delivery doc misdescribes `make ci`

`deliveries/2026-12-01-foundation.md`: *"make ci # lint + 118 tests + simulate + kpi + monitor + doctor"*. The Makefile is `ci: lint test`. All those commands do work (and `CI.yml` runs them as separate steps, so real CI is fine) — but the one-command claim a reviewer would copy-paste is wrong. Either add the steps to `make ci` or fix the line.

---

### F10 — LOW — Running the documented verification dirties the "clean tree"

After `make simulate && make monitor && make status-page`, `git status` shows:

```
 M evidence/final/status.html
?? evidence/monitoring/
?? evidence/runs/run-issue-7-<new>/
...
```

So the advertised "clean tree" only holds *before* you verify anything, and every verification pass adds untracked evidence that will collide on commit. `.gitignore` covers `__pycache__`, `*.db`, `.env` but not `evidence/monitoring/` or per-run dirs. Consider writing simulation/monitor output to a temp dir by default, or ignoring the generated subdirs.

---

### F11 — LOW — Spec contract tests are red *and* unreadable as contracts

The design is deliberate and documented in the Makefile: `tests/spec/spec_*.py` sits outside `test`/`ci`, and `make spec-tests` opts in. Running it today: **4 of 5 error** with `ImportError: cannot import name 'is_stale' from 'pulse.jobs'` — correct for T1–T3 being unimplemented.

Two notes, not bugs: (a) nothing mechanically prevents shipping with these still red, and (b) they fail as `ImportError` (collection error), not as assertion failures — so the "contract" can't yet be read as a contract. A stub that raises `NotImplementedError` in the assertion would communicate the intent better. Also, `scripts/bootstrap.sh` runs 112 of the 118 tests (skips `factory/test`), so "bootstrap OK" is marginally weaker than "CI green".

---

### F12 — LOW — The setup ruleset blocks a solo owner from merging

`scripts/setup-repo.sh:36-46` creates a ruleset with `required_approving_review_count: 1`, `dismiss_stale_reviews: true`, and no bypass actors. GitHub forbids approving your own PR, so a single-owner repo cannot merge the first factory PR without a second account or an explicit bypass actor. Also: "require branches to be up to date" appears in the manual fallback text but not in the JSON payload. Worth deciding deliberately before the first run.

---

### F13 — LOW — Two citation/consistency nits

- the research sweep's evidence file (`factory-research`, section B1) says *"Functional-concern reviews rejected **more** than evolvability ones (35.1% vs 25.1%)"*. The paper reads the other way round — evolvability comments carry the higher invalidity/rejection rate while functional ones are accepted more. Looks like an inverted comparison; worth re-reading the table before it's published.
- The doc's *"12 of 18 defenses broke at >90%"* is a stronger claim than the abstract's *"most achieve <50% mitigation"*; related, but not the same statistic.
- the planning package's `social-post-draft` says **"102 tests"**; the repo now has **118**. Update before posting (the draft claims numbers are current as of 2026-12-01).

---

## The gap that isn't a bug: nothing real has ever run

Every finding above sits on top of a more fundamental fact — **the pipeline has never executed against a live forge.** The 3 scenarios are `StubForge` + `StubAgent` + `SimGit`; the KPI table is computed from those simulations; the monitor self-checks an ephemeral server. That's an excellent offline harness, and the delivery doc is honest about it.

But for the hackathon, the artefact that matters is *ticket → agent → PR → Qodo review → human merge*, and that path is currently blocked by F2 (permissions/token), F3 (agent not wired), and unvalidated by F4 (real review shapes). Until one real run exists, "push-ready and verified" is accurate about the *harness* and aspirational about the *factory*.

Secondary: the package has **no per-day discussion submissions or links**. The 37 planning docs are *planning*; each per-day planning file asks for a public deliverable (post URL, screenshots, artifacts in `evidence/day-NN/`), and none of those exist in the repo. If submissions go in via GitHub Discussions, that trail isn't in this package.

---

## Recommended order of work

1. **F1 — union the diff, escalate on disagreement.** One function, ~10 lines, removes the only demonstrated gate bypass. Do this first.
2. **F3b — strip credentials from the agent step** and add `--network=none` (roadmap R6). This turns the strongest sentence in the docs into a true one.
3. **F2 — fix the workflow**: `contents: write`, `GH_TOKEN`, install the agent. Then do one real tick on a throwaway repo.
4. **F4 — add inline comments to the parser** *before* trusting any green from it. Until then, treat `completed`-with-zero-findings as worth a manual look.
5. **F5, F6, F8** — the three small correctness fixes (guarded-path flagging, redaction shapes, CI conclusion allow-list).
6. **F9/F10/F12/F13** — make the docs and defaults match reality before a judge copy-pastes them.
7. **Post the real thing**: one merged factory PR + the run-log mirror comment is worth more than any additional hardening.

---

## Appendix — how this was verified

- Unzipped the archive to `google_drive/extracted/`; 148 files enumerated, no binaries or hidden payloads.
- `git log/status/branch` on the bundled `.git` — matched the stated 7 commits, HEAD `b3ed210`, clean, no remotes.
- `git clone . /tmp/fresh` → `bash scripts/bootstrap.sh`, `make ci`, `simulate`, `monitor`, `kpi`, `status-page`, `doctor` — all green from committed files only.
- `python3 -m unittest discover -s tests` and direct `tests.spec.spec_digest_idempotency` run (to expose the red contract tests).
- Read in full: `pulse/{auth,server,store,digest}.py`, `factory/runner/{runner,forge,gates,gitops,agent,qodo}.py`, all four workflows, `Makefile`, `setup-repo.sh`, `check-*.sh`, `bootstrap.sh`, the gate/rule/playbook docs, `governance.md`, `pipeline.md`, `deliveries/`, `specs/`, `deploy/`.
- Wrote two throwaway probes: a scope-gate bypass harness (F1) and a redaction matrix (F6). Both are behavioural, not static-read guesses.
- Cross-checked two arXiv citations against the published abstracts and result tables via web search.
