# Playbook: ci-failure (red build → useful feedback)

When CI is red, the first job is **diagnosis**, not fixing. A red status is not a
diagnosis; guessing sends the agent after the wrong thing.

## Steps
1. Collect: PR URL, failed **Actions job URL** (full `/actions/runs/.../job/...`),
   failed commit, and the relevant error lines from the **source logs**.
2. Ask Qodo for structured CI-failure feedback — comment on the PR:
   ```
   /checks "<failed Actions job URL>"
   ```
   Save what it posts (`persistent_comment` may update an existing comment).
3. **Verify the summary against the source logs** at the failed commit: failed stage,
   failed test/job name, extracted error lines. Separate *what failed* from *guessed
   cause*. If the summary omits context or misattributes, write the mismatch down
   **before** editing code. (Note: lint jobs are excluded by Qodo's default
   `excluded_checks_list` — don't assume lint was analyzed.)
4. Hand the **checked** evidence to the coding agent: job URL, commit, Qodo feedback,
   verified log excerpts. Ask for one cause, justified by evidence, change proposed
   only when justified.
5. Act: transient/infra ⇒ rerun and record the attempt. Real defect ⇒ fix with a
   failing test first, through the normal gate. **Environment-only root causes with no
   code change are valid outcomes.**
6. Record the follow-up run: job URL, attempt, commit, actual result — **even if it
   still fails**. Never weaken checks to turn the build green.

## Runner integration
On red CI the runner stops with `agent-needs-help` pointing here (it will not auto-fix
a red build in v1); Stage 1 wires the `/checks` round into the fix loop once the repo
is connected.
