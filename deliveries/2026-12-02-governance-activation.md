# Governance activation — §5, the generated pages, and the play button

**Date:** 2026-12-02 · follows `deliveries/2026-12-02-upgrade-assessment.md`
**PRs:** #8 (ruleset tool, D5, D7, dispatch), #9 (failure annotations)
**State after this note:** the drift is *visible and one command from fixed*, the
live path is *one secret from running* — and neither is done.

---

## 1. The ruleset: from paragraph to command

`POST /repos/<owner>/<repo>/rulesets` returns

    gh: Resource not accessible by integration (HTTP 403)

with the token this repo's automation holds, and it did today too. Rulesets are
an admin API; no amount of repo-side work changes that. What *was* fixable is
everything around it:

| Was | Now |
|---|---|
| A checklist item in `docs/factory/governance.md` §5 | `factory/protection.py` — the §5 body as data, `--print` / `--apply` / `--check` |
| A second, drifted copy of the same JSON inside `scripts/setup-repo.sh` (required only `test`, used `dismiss_stale_reviews`, a field the API ignores) | `setup-repo.sh` delegates; one body, one place |
| "Is `main` protected?" — nobody asked | `make protect-check`: asks the API, exits 1 with each deviation named |
| Renaming a workflow job silently unprotects `main` | a test cross-checks the required check names against the job names in `.github/workflows/` |
| Requiring a check that nothing publishes (blocks every merge) | reported by `--check`, with the mirror-case message |
| Drift only noticed when someone remembered | `governance.yml`, daily + dispatchable, red while `main` is naked |

`--check` is the half that matters. It was written against a ruleset that passes
and then edited until each §5 rule, removed, produces a sentence an operator can
act on — e.g. *"missing rule 'non_fast_forward': force-push is allowed (history
can be rewritten)"*.

## 2. Live evidence (not a claim)

**The governance check runs, and the token can read rulesets.** Dispatched on
`main` after landing: run `46880678572`, conclusion `failure`, single job
`protect-main`. Its annotation, read back through the checks API:

    no ruleset named 'protect-main' — `main` is unprotected: any push can
    rewrite history, and nothing requires CI

That is the intended red: `GITHUB_TOKEN` *can* read `/rulesets` (there is no
"cannot read rulesets" annotation), and the only missing thing is the ruleset
itself. The check will turn green the first time someone runs `make protect`
with admin rights.

**The play button works, and fails in the right place.** `factory-run.yml`
dispatched on `main`: run `46880799342`, event `workflow_dispatch`, conclusion
`failure` — steps: checkout ✅, setup-python ✅, **`Model key present?` ❌**,
nothing further. Six seconds, one annotation: *"The agent cannot authenticate."*
The agent CLI step, the preflight and the tick never ran, because there is
nothing to run them with. A missing key looks like a missing key, not like a
factory fault.

## 3. D5 — generated pages, closed

`evidence/report.html` (~155 KB, re-rendered on every `make status-page`) and
`evidence/final/status.html` are untracked and gitignored. `make status-page`
still writes both, to wherever you point it. The run evidence under
`evidence/runs/` stays committed: that is the durable record, the page is a
rendering of it, and a rendering that conflicts on every branch is not evidence.

**Correction to the assessment's own D5 text.** It said the 616 KB source zip was
committed. It was not: `google_drive/` is gitignored and `main`'s tree has no
such path. The claim was repeated from memory rather than checked; the check
took one command and is now in the record.

## 4. D7 — §5 names both checks, closed

`test` (`ci.yml`) and `scan-pr` (`factory-run.yml`), in the checklist that
`make protect` implements — so the doc, the script and the ruleset cannot drift
apart without a test failing.

## 5. The manual trigger

Actions → `factory-run` → **Run workflow** → `main`.

Two deliberate restrictions:

- **`main` only**, in the job `if:`. A dispatched run executes the workflow file
  *from the selected ref* with this repository's secrets in scope, so allowing
  any branch would let a branch with write access run with them.
- **No dry-run input.** A dispatched run is a real tick that claims the oldest
  ready ticket. A "dry run" sharing that path would be a second behaviour to
  keep honest, which is the class of bug this repo keeps fixing.

`scripts/check-workflows.sh` now fails a factory workflow that cannot be started
by hand, and one that has the trigger but no branch for it in `if:` — the second
is worse than the first, because the run appears and then skips in silence.

## 6. What is still not done, and who can do it

Both remaining steps need repository admin, which no token in this repo has:

    gh secret set AGENT_API_KEY --repo <owner>/<repo>   # then: Run workflow
    make protect                                        # then: make protect-check

Until the first: the factory cannot run a ticket (proved above, in six seconds).
Until the second: `main` can be force-pushed, the `governance` check stays red,
and `make protect-check` exits 1 saying so.

Neither is a decision left open — the decision has been made; these are two
commands that need a person with the right scope. That distinction is the honest
state of this delivery.

**Still true, and unchanged by this note:** zero live ticks have ever run; the
G4 board (G4a, G4c, G4d) remains OPEN and `make g4-verify` exits 1 saying so.
