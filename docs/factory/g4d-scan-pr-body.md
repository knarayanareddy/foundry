# G4d — PR body draft: the scan step for `factory-run.yml`

The plan-06 G4d row: *"PR adding the scan step to `.github/workflows/factory-run.yml`
(guarded path — governance §3 obligations in PR body; **you** merge via the
human-merge playbook) | planted-secret fixture PR is blocked by the scan step;
clean PR passes."*

The workflow change is **staged in the working tree** (`.github/workflows/
factory-run.yml`: a `pull_request` trigger + the read-only `scan-pr` job).
This document is the PR body to paste when opening it, the §3 obligations it
must carry, and the fixture-PR acceptance recipe that closes G4d live.

---

## PR title

```
ci: scan PR diffs in factory-run (G4d, R-019 at the PR gate)
```

## PR body (paste as-is)

> **Guarded paths touched (governance §3 — CI is a trust root):**
> - `.github/workflows/factory-run.yml`
>
> This PR changes a trust root, so per §3 it needs human review even with a
> green gate — and per `docs/factory/human-merge-playbook.md` a **human
> merges it**. The change is additive: a second job (`scan-pr`) on a new
> trigger (`pull_request`), least-privilege `contents: read`, SHA-pinned
> actions, and an explicit `github.event_name == 'issues'` guard added to the
> existing factory job so PR events can never trigger a run.
>
> **What/Why.** The runner already scans its own diff in-loop before pushing
> (R-019). This adds the human-side net: every PR is scanned by CI too.
> `python3 -m factory.runner.scan diff --base origin/<base>` exits 1 on a
> deny verdict (high-severity finding), which fails the check — make it a
> **required status check** in branch protection and a planted-secret PR
> cannot merge even by accident. Medium findings ride as visible obligations;
> a scan that cannot run is a named failure, never a silent pass.
>
> **Acceptance criteria**
> - [ ] `bash scripts/check-workflows.sh --strict` passes (SHA-pinned actions,
>       permissions block, no `pull_request_target`, no secret echo)
> - [ ] Local proof: planted-secret diff → `scan ... stdin` exits 1; clean
>       diff → exits 0 (commands below)
> - [ ] **Live fixture:** open a draft PR adding `SECRET.md` containing a
>       planted high-entropy secret → the `scan-pr` check goes RED and the PR
>       cannot merge while it is a required check; close/delete the PR and
>       its branch afterwards (the planted secret never stays in the repo)
> - [ ] **Live fixture:** open a clean PR (any trivial doc change) →
>       `scan-pr` goes GREEN
> - [ ] `scan-pr` is added as a required status check in branch protection
>       (the one-time server-side act that turns the red check into a block)
> - [ ] Evidence: the two fixture runs' check URLs + verdicts saved under
>       `evidence/live/` (e.g. `g4d-fixture-pr-<date>.md` with links,
>       timestamps, and the scan output lines)
>
> **Rollback.** `git revert` of this commit removes the job and the trigger;
> the in-loop R-019 scan gate is untouched and keeps protecting pushes.
>
> **Verification (local, no CI needed):**
> ```bash
> bash scripts/check-workflows.sh --strict
> python3 - <<'EOF'
> # the same fixture the offline suite uses (test_scan.py::SECRET_DIFF)
> import subprocess, sys
> from factory.runner.test.test_scan import SECRET_DIFF
> rc = subprocess.run([sys.executable, "-m", "factory.runner.scan", "stdin"],
>                     input=SECRET_DIFF, capture_output=True).returncode
> print("planted-secret ->", rc); assert rc == 1
> clean = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -0,0 +1 @@\n+hello\n"
> rc = subprocess.run([sys.executable, "-m", "factory.runner.scan", "stdin"],
>                     input=clean, capture_output=True).returncode
> print("clean ->", rc); assert rc == 0
> EOF
> ```
>
> _Opened for human review and merge — the factory never merges its own
> trust-root changes (governance §3, AG1)._

---

## Obligations this PR carries (governance §3 checklist)

1. **Human merge** — no agent, no runner, no policy rule can merge this;
   the merge is done per `docs/factory/human-merge-playbook.md`.
2. **Least privilege** — the new job requests `contents: read` only; the
   factory job's write permissions are unchanged and still gated on
   `event_name == 'issues'`.
3. **No new secrets** — the scan job reads no secrets and calls no forge
   API; it diffs and scans locally.
4. **Fail-closed naming** — a scan that errors (bad base ref, missing
   module) exits 2 and fails the check loudly; it never degrades to a pass.
5. **Required-check flip is the operator's act** — the check only becomes a
   *block* when added to branch protection; that step is listed in the
   acceptance criteria so it cannot be forgotten silently.

## After the merge (closing G4d)

- Run the two fixture PRs (planted-secret → RED; clean → GREEN).
- Save the evidence under `evidence/live/` (links + scan output).
- Mark G4d done on the board in `evidence/live/README.md`.