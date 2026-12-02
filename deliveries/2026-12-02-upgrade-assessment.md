# Upgrade assessment — `foundry-upgraded-20261202.zip` (end-to-end review)

**Reviewed:** 2026-12-02 · **Artifact:** Google Drive `1SbWndE3IhOypcokRvA4N87anKB7FLNzm`,
`foundry-upgraded-20261202.zip`, 616,166 bytes, 333 files
**Compared against:** this repo at `b795090` (the commit the zip names as its base)
**Verdict:** **adopt the tree, don't cherry-pick** — with three defects fixed first
and one activation step after. Details in §5.

> **Status (this PR — "PR A").** The tree is landed as delivered, with the three
> defects below fixed: D1 (two delivery notes named an authoring-machine
> absolute path, so `make ci` could not pass on a fresh clone), D2 (`authz roles`
> raised `IndexError` instead of printing usage), D3 (the delivery's authz verify
> line omitted `--owner`, so it printed CANNOT). Each has an adoption test.
> `make ci` is green: **622 tests** (25 + 565 + 32; 4 skipped), `check-links`
> and `check-workflows --strict` ok.
>
> **Status (PR B — activation).** The live tick now runs under a profile, so the
> budget ceiling, the policy engine and the role model guard the path that
> actually runs (D4 closed). A profile is not decoration: it is the only switch
> for those three. The decision the activation forced — `ci` demands an operator
> token (`require_operator_token: true`), and an ephemeral Actions runner has
> nowhere to keep one before an identity provider exists, so `--profile ci`
> refuses its first tick (verified locally: tick ends `agent-needs-help`,
> "cannot read an operator token from '.factory/operator-token.json'").
> The default was therefore **not** silent: the workflow runs **`ci-bootstrap`** —
> `ci` with the token gate off and *nothing else* changed (budget 120k, policy,
> authz, scan gate all pinned identical by test) — and `ci` is left strict. The
> flip to `--profile ci` is the operator's attestation once a realm is live, not a
> code change. Runs now record a `controls` block in `state.json` (profile, budget,
> policy dir/backend, authz file, scan allowlist, token gate) so evidence can
> answer "was policy live in *this* run?" without reading the workflow.
> `scripts/check-workflows.sh` now fails a tick that names no profile or a profile
> with no file under `deploy/profiles/`, so this cannot regress quietly.
> G4a/G4c/G4d remain OPEN and `make g4-verify` exits 1 saying so — that is the
> honest board, not a failure.

---

## 1. What the upgrade actually is

Not a fork: a **strict superset of this tree**. The zip states its base as
`b795090` and that holds up — every file this repo owns is present, and the ones
that matter for our invariants are **byte-identical** (e.g.
`factory/runner/test/test_runner.py` md5 matches; `R-008`, `test_reviews.py`,
`reviews.py`, `qodo.py`, and the runbook's reviewer table are untouched). It
adds a platform layer on top:

| | ours (`b795090`) | upgraded |
|---|---|---|
| Files | 119 | 333 |
| Python LOC | 5,981 | 20,654 |
| Test count (measured here) | 201 | **612** — 25 (`tests/`) + 555 (`factory/runner/test`, 4 skipped) + 32 (`factory/test`); plus 5 spec tests |
| Rules | R-001…R-011 | **R-001…R-025** |
| New runner modules | — | 18: `journal, ledger, budget, teams, authz, policy, policy_opa, profiles, scan, index, memory, models, loopdetect, oidc, oidc_login, mcp, report, status, sandbox, shadowaudit` |
| Delivery notes | 7 | 12 |

Grouped, the new work is: **evidence integrity** (hash-chained journal R-012,
anchored ledger R-013), **cost** (budget meter R-014), **authorization**
(role model R-015, OIDC R-018), **policy as data** (R-016, optional OPA backend
R-021), **deployment** (profiles, k8s manifests), **agent-side governance**
(per-call loop detection R-017, governed MCP tool server R-023), **throughput**
(bounded fan-out R-025), **legibility** (evidence report + read-only server), and
**G4 last-mile tooling** (board verifier, shadow auditor, fixture-PR generator).

## 2. What I verified myself (not taken from the delivery notes)

| Claim | Check | Result |
|---|---|---|
| Stdlib only, no new dependencies | import scan across `factory/`, `pulse/`, `scripts/` | ✅ no third-party imports |
| R-005 intact — the agent holds no forge credentials | diff of `CREDENTIAL_ENV_KEYS`/`_ALLOW`/prefixes | ✅ byte-identical |
| AG1 — still no merge path | grep for `def merge`, `merge_pr`, `gh pr merge`, `--auto`; workflow scan | ✅ `merge_pr` exists only as a deny-everywhere policy entry + `forge.merge_pr` raise-trap; no merge in any workflow |
| Our R-008/R-009/R-010/R-011 work survived | run our 28 targeted tests inside their tree | ✅ 28 OK |
| Spec tests now green (ticket-03) | `make spec-tests` | ✅ 5 OK |
| `make ci` green | ran it | ⚠️ **fails on a clean clone** — see D1 |
| Ledger is tamper-*evident* | edited an entry / dropped one / truncated two, re-verified each | ✅ all three detected (hash mismatch, seq gap + prev_hash, truncation vs `ledger.head`) |
| Evidence server is read-only and traversal-safe | GET `/` → 200; POST → 405; `/evidence/../../../../etc/passwd` → 404 | ✅ |
| G4 board is honest, not decoration | `make g4-verify` | ✅ G4a OPEN, G4b PARTIAL, G4c OPEN, G4d OPEN — the "all PROVEN" output in `make ci` comes from **unit-test fixtures**, not artifacts |
| G4b equivalence artifact is real | recomputed sha256 of all 6 policy/rego inputs vs the artifact's digests | ✅ all match this tree (opa is not installed here, so 73/73 itself is not re-runnable) |
| No secrets in the delivered tree | regex sweep for `ghp_`, `sk-`, private keys | ✅ only a deliberate `e2e-fake-key-not-real` |
| OIDC RS256 core is sound | read `verify_rs256` / `verify_token` | ✅ exact length == modulus, `0 < s < n`, strict PKCS#1 v1.5 padding (≥8 `FF`), constant-time digest compare, RS256-only allow-list, `exp` required, `iss`/`aud` checked |

## 3. Defects found

**D1 — `make ci` cannot pass on a clean clone (blocks any PR).**
Two delivery notes link an absolute path from the authoring machine:
`deliveries/2026-12-02-g3-fanout-evidence-ui-sandbox.md:9` and
`deliveries/2026-12-02-g4-live-verification-start.md:13` both pointed at a
planning-package file under the authoring machine's home directory (an absolute
`/home/user/…` path). `check-links` resolves absolute paths, so `make lint`
failed, and `.github/workflows/ci.yml` runs `make lint` — the upgrade would have
landed red. **Fixed in this PR**: both now say "the planning package outside this
repo" instead of naming a path that only exists on one machine. (Verified both ways: fails without that
file, green once a placeholder exists outside the repo.) Fix is two lines:
reword to a non-link sentence, or drop the reference.

**D2 — `authz roles` crashes.** `python3 -m factory.runner.authz roles` →
`IndexError: list index out of range` at `authz.py:196` (`command, login = argv[0], argv[1]`
runs before the arity check). It is a documented CLI surface
(`python3 -m factory.runner.authz roles|can`), so it should print usage and exit 2.

**D3 — the delivery's verify transcript is not reproducible as written.**
`python3 -m factory.runner.authz can owner ready_ticket` prints
`owner CANNOT ready_ticket`, because the owner identity arrives via
`RunnerConfig.owner`, not the registry file. With `--owner owner` it prints
`owner CAN ready_ticket` and `owner CANNOT merge_pr` (correct).
**The live path is right** — `Runner.__init__` calls
`load_registry(config.authz_file, owner=config.owner)` and `admit()` consults it
with the owner — this is a doc/CLI-ergonomics bug, not an authorization bug.

**D4 — none of the new platform controls guard the path that actually runs.**
`.github/workflows/factory-run.yml` still invokes `python3 -m factory.runner.runner tick`
with **no `--profile`**, and every strong default is opt-in via a profile:
`token_budget=None`, `policy_dir=None`, `require_operator_token=False`. So on
GitHub Actions today: no 120k budget ceiling, no policy engine (hardcoded gates
only), no operator-token gate. `scan` (R-019) *is* on by default, and the MCP
server / loop detection / OIDC are opt-in too. This is documented as
backward-compatible behaviour, and it is honest — but it means the transform's
headline controls are not in the live loop yet. This is the most consequential
finding for the pending first run. **Closed in PR B** (see the status block): the
tick runs `--profile ci-bootstrap`, with the `ci` profile kept strict behind it.

**D5 — generated evidence is committed.** ~35 new `evidence/runs/*` dirs (5 files
each) plus a 140 KB `evidence/report.html` that is re-rendered on every
`make status-page` — the latter will conflict on every future evidence change.
Also: `make simulate` writes `state.json.lock`-adjacent churn; the repo's own
`.gitignore` handles the lock but not the report. **Closed**: both generated
pages (`evidence/report.html`, `evidence/final/status.html`) are untracked and
gitignored, `make status-page` still writes them where you ask, and the run
evidence itself stays committed (that is the durable record, not the rendering
of it). Correction to what this paragraph first implied: the 616 KB source zip
was never committed — `google_drive/` is gitignored and absent from `main`'s
tree, so there was nothing to remove.

**D6 — `.pr_agent.toml` configures a bot that does not run here.** It is Qodo
PR-Agent configuration (`issues_user_guidelines.enabled = false`). This repo has
no Qodo app and CodeRabbit skips it (<10 stars), so the file is inert — the same
"config for a reviewer that never reviews" trap our runbook §3 warns about. Harmless,
worth labelling.

**D7 — governance §5 not updated for the new required check.** The upgrade adds a
`scan-pr` job intended to become a required status check; §5's checklist still
lists only `ci`. A required check that the checklist doesn't mention is how the
two drift apart. **Closed**: §5 now names both checks, and the drift it warned
about is caught mechanically — `factory/protection.py` holds the required-check
list, a test cross-checks it against the job names in `.github/workflows/`
(renaming a job fails the build rather than silently unprotecting `main`), and
`--check` also reports a required check that nothing publishes.

**D8 — the policy-equivalence gate has a tolerance.** `threshold: 70` in the G4b
artifact against `checked: 73`: the acceptance gate would pass with up to 3
disagreements. It reported 73/73, so nothing is being hidden, but "EQUIVALENT"
here means "≥70 agree", not "100% agree".

## 4. What stays open, by the artifact's own admission (and I agree)

- **G4a Keycloak, G4c Docker sandbox, G4d fixture PRs: OPEN.** No Docker, no live
  IdP in the build sandbox; artifacts are authored, not proven. `make g4-verify`
  says so and exits 1.
- **G4b: PARTIAL** — equivalence artifact real; the 7-day shadow week not run.
- **Streaming loop detection is off by default** and unexercised against a real
  `stream-json` schema (degrades to not-detecting by design).
- **Operator tokens verified but not required** by the bootstrap runner path
  (see D4) — by decision, until a realm exists.
- **`merge` remains a playbook, not a feature** — correct, and matches the
  user's own decision.
- **Zero live runs.** 612 tests, still no real agent run, no real reviewer, no
  ruleset. The upgrade widens the gap between "tested" and "proven" rather than
  closing it.

## 5. The recommendation: adopt the tree (replace), then activate

**Replace, not cherry-pick**, for three reasons:

1. **It is already our tree plus work.** Our files are byte-identical; nothing
   we built is being traded away. "Adapt these features into our build" would
   mean re-deriving a strict superset by hand.
2. **Cherry-picking is the risky option here.** The valuable parts are entangled
   in `factory/runner/runner.py` (900 → 2,062 lines) and `agent.py`. Splitting
   journal/ledger/budget/policy/mcp into separate PRs means 5–6 manual merges of
   the same file, each verified only by the same test suite that already covers
   the whole tree. Copying once and reviewing once is fewer decisions with a
   smaller blast radius.
3. **The invariants that matter survived intact** — R-005, AG1, our review
   adapters, our rules and tests. The thing we were protecting is not at risk.

But land it in **two PRs**, not one, because the second is a policy decision, not
a merge:

**PR A — land the tree (mechanical).**
1. Copy the zip over the repo (it is a superset; no deletions).
2. Fix D1 (two absolute paths) so `make ci` can go green on CI.
3. Fix D2 (`authz roles` arity) and D3 (doc line → `--owner owner`).
4. ~~Decide D5~~ — **done**: generated pages are untracked and gitignored.
5. ~~Add D7's `scan-pr` to governance §5~~ — **done**, and §5 is now executable:
   `make protect` applies the ruleset (both `test` and `scan-pr` required, no
   bypassers, no force-push, no deletion) and `make protect-check` verifies it
   against the API. The ruleset itself is still **not applied on this repo** —
   creating one needs repo admin, and the App token gets `403`; that is a scope
   wall, not an open decision, and §5 says so in-line.
6. Run `make ci` **and** `make g4-verify` locally; expect green + an honest OPEN
   board. Open the PR; CI runs the same `make lint`/`make test`/`make simulate`.

**PR B — activate the controls in the live path (a decision, not a refactor).**
Add `--profile` (or the equivalent config) to the workflow's tick step so budget
and policy actually guard runs — with one trap to avoid: the `ci` profile sets
`require_operator_token: true`, which would refuse the *first* live tick until an
operator token exists, and on an ephemeral runner there is nowhere to keep one.
So for the first live run use a profile with `token_budget: 120000`,
`policy_dir`, `authz_file` and `require_operator_token: false` (i.e. a `ci-live`
variant, or the `ci` profile with that one key overridden and the override
documented), then flip the token on once a real realm exists. Without PR B the
upgrade is capability, not control.

**If you want lean instead:** the modules you could drop without touching the
core are `oidc*` + `deploy/keycloak`, `mcp`, `teams`, `policy_opa` + `rego`,
`report`/`status`, `shadowaudit`/`g4verify`, `deploy/{profiles,sandbox}` and the
k8s manifest rendering — roughly 40% of the new code. I do **not** recommend it:
the ledger/journal/budget trio is the strongest evidence story in the repo, the
MCP server is the only real tool-boundary enforcement (the deny list is post-hoc
by construction), and pruning 20 files by hand costs more than ignoring them.
Revisit only if maintenance becomes the bottleneck.

## 6. One honest caveat on the whole submission

The upgrade is unusually disciplined about labelling what is proven —
`g4-verify` refusing to call an unproven sandbox green is exactly right, and the
`make ci` failure in D1 is the same species of problem the project's own
governance exists to catch: a claim ("`make ci` green") that was true on the
authoring machine and false on a fresh clone. Fixing it before landing, rather
than accepting it as cosmetic, is the cheapest way to keep the repo's honesty
claim credible.
