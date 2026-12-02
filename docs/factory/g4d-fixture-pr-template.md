# G4d fixture evidence — template

Copy this file to `evidence/live/g4d-fixture-pr-<YYYY-MM-DD>.md`, fill
every `<…>` with real values from the live CI runs, and delete the
instruction lines. `python3 -m factory.g4verify` machine-checks the six
markers below — a missing or placeholder value keeps the board OPEN, so
there is no way to close G4d with a half-filled form.

The URLs must be real links to actual check runs: the markers are the
evidence, and evidence that points nowhere is not evidence.

---

```markdown
# G4d — CI scan step: fixture-pair evidence

Date: <YYYY-MM-DD> · Operator: <name> · Repo: <owner/repo>

- PR: <https://github.com/owner/repo/pull/N — the scan-step PR (body from docs/factory/g4d-scan-pr-body.md)>
- MERGED: <merge commit sha or "yes — <url>"> (human merge per docs/factory/human-merge-playbook.md)
- PLANTED: <https://github.com/owner/repo/pull/N+1> — scan-pr check <RED> (<check-run url>)
- CLEAN: <https://github.com/owner/repo/pull/N+2> — scan-pr check <GREEN> (<check-run url>)
- REQUIRED-CHECK: scan-pr added to branch protection/rulesets: <yes>
- SCAN-OUTPUT:
  ```
  <paste the planted PR's scan-pr job log lines: the `scan: deny — …` line
   and the [HIGH] finding line(s), and the clean PR's `scan: clean — …` line>
  ```

## Notes

- Fixture branches: <g4d-fixture/planted-…>, <g4d-fixture/clean-…> —
  closed and deleted via `scripts/g4d-fixture-pr.sh --cleanup <branch>`: <yes>
- The planted token was generated fake per run (`ghp_` + 36 chars, the
  scanner's own fixture shape) and existed only on the fixture branch.
- If scan-pr did not behave as expected: do NOT fill this file — record
  what happened (check URLs + logs) and fix the workflow first. A RED
  fixture that stayed GREEN is the one outcome that reopens the design.
```