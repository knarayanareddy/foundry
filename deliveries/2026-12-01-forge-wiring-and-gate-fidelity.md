# Delivery — forge wiring and gate fidelity (F2, F4, F5, F6, F8)

**Date:** 2026-12-01 · Closes the remaining findings from
`deliveries/2026-12-01-independent-review.md` · **Rules:** R-006, R-007

Five fixes. F2 is the one that unblocked a real end-to-end run; F4 is the one
that mattered most for honesty — it was a silent *pass*, not a crash.

## F2 — `factory-run.yml` could not push, and had no forge token

**Was:** `permissions: contents: read` on a job whose entire purpose is pushing a
branch, and no `GH_TOKEN` in the step environment (`gh` would have been
unauthenticated). Both failures happen before the interesting part of the run.

**Now:**

- `contents: write` alongside `issues: write` and `pull-requests: write`,
  with a comment saying *why* it is required.
- `GH_TOKEN: ${{ github.token }}` on the run step, and on the new preflight step.
- A **preflight step** runs `python3 -m factory.runner.runner preflight` before
  the tick. It checks git, `gh`, a forge token, `--repo`, and the agent binary,
  and exits non-zero with one line per problem. A misconfigured job now fails in
  seconds instead of burning an hour and labelling a ticket `agent-stuck` — which
  reads as a factory fault when it is an environment one.
- `tick` without `--repo` now prints a warning: labels and comments would go to
  the in-memory stub forge while `RealGit` still pushes.
- `scripts/check-workflows.sh` gained the guard that would have caught the
  original bug: any workflow running `factory.runner.runner tick` must grant
  `contents: write` and set `GH_TOKEN`/`GITHUB_TOKEN`.

## F4 — Qodo findings outside the review body

**Was:** `review_for` read only `pulls/{n}/reviews`, and only the `body` field. A
review whose body was empty or said "no issues" passed the gate while inline line
comments held the actual findings — a false *pass*, the worst failure mode here.

**Now:** `GhForge.review_for` reads `pulls/{n}/comments` as well and passes both
payloads to `review_from_gh`. `parse_inline_comments()` turns each Qodo comment
on the head commit into a `Finding`:

| Case | Behaviour |
|---|---|
| Comment carries a severity label | Mapped (`Critical→High`, `Major→Medium`, …) |
| Comment has no label | Blocks at `INLINE_DEFAULT_SEVERITY = "Medium"`, with a note saying so |
| Comment on an older `commit_id` | Ignored — not evidence about this head |
| Non-Qodo author, or body < 10 chars | Ignored |
| Comment endpoint unreadable | Review is `failed` — a body-only "clean" is not evidence |

Body findings and inline findings are merged, so the gate sees the union.

## F5 — Guarded-path flagging (documented, previously unimplemented)

`runner.py::GUARDED_PATHS` + `guarded_paths_touched()` now match the branch diff
against the governance §3 list (`pulse/auth.py`, `pulse/store.py`,
`factory/runner/agent.py`, `factory/**`, `.github/workflows/**`, `deploy/**`,
`LICENSE`, `SECURITY.md`). When one is touched the PR body carries a
**"Guarded paths touched — human review required"** section and the run log
records a `guarded` stage line. Advisory by design: it tells the human where to
look; the merge is where it bites.

## F6 — Redaction shapes

`redact()` was a list of patterns that only matched bare `key=value`. Rewritten as
labelled redactions and verified against a matrix:

| Shape | Before | Now |
|---|---|---|
| `PULSE_API_TOKEN=secret` | ✅ | ✅ |
| `token: secret` (YAML) | ✅ | ✅ |
| `{"token": "secret"}` (JSON) | ❌ leaked | ✅ |
| `environ["PULSE_API_TOKEN"] = "secret"` | ❌ leaked | ✅ |
| `https://user:pass@host` | ❌ leaked | ✅ |
| `ghp_…`, `sk-…`, `AKIA…`, `Bearer …` | ✅ | ✅ |

It stays best-effort — a log-hygiene control, not a security boundary; the boundary
is that the agent never receives the credential (R-005). The test asserts
idempotency and that ordinary text is untouched.

## F8 — CI verdicts fail closed

`classify_ci_checks()` replaces the fall-through mapping. Green is an explicit
allow-list (`SUCCESS`, `PASSED`, `NEUTRAL`, `SKIPPED`, `COMPLETED`); `CANCELLED`,
`ACTION_REQUIRED`, `STARTUP_FAILURE` and friends are **red**; an empty rollup and
any unrecognised conclusion are **pending**. An aborted run can no longer open the
gate, and a conclusion nobody has seen yet escalates instead of passing.

## Verification

```
make ci        # 165 tests: 22 product + 137 runner harness + 6 factory tools — green
make simulate  # 3/3 unchanged
make monitor   # 7/7
```

The workflow guard was negative-tested: restoring the previous `factory-run.yml`
makes `check-workflows.sh` fail with exactly the two problems F2 described, and
the fixed file passes `--strict`.

## Notes and what is still open

- **`"No issues found"` bodies still escalate.** The parser treats review-looking
  text with no parseable findings as `failed`. That is deliberate and safe
  (escalate, never pass), but it will be noisy against a real Qodo account, and
  the first live review should decide whether to add a clean-statement fixture.
- **`INLINE_DEFAULT_SEVERITY` is a guess** until the first live review shows Qodo's
  real inline shape. One constant, tuned from evidence.
- **Installing the agent is still an owner action.** Preflight now fails *clearly*
  when the `claude` CLI is absent instead of producing a misleading `agent-stuck`,
  but the install/pin step is a decision about which agent to run.
- **Nothing has been executed against a live GitHub repo yet.** These fixes make
  that possible rather than proving it; the first real tick is the remaining
  evidence, and it is the item worth doing next.
