# Delivery — scope gate + agent credential boundary

**Date:** 2026-12-01 · **Addresses:** F1 and F3 in
`deliveries/2026-12-01-independent-review.md` · **Rule:** R-004, R-005

Two fixes, both small, both behaviour-verified rather than asserted. Nothing else
in the review (F2, F4, F5, F6, F8) is touched here.

## 1. The scope gate reads the branch, not the agent (F1)

**Was:** `changed = result.changed_files or self.git.changed_files(base_sha)` —
the agent's self-report won, and the real diff was only consulted when the report
was empty. Reproduced in the review: an agent that edited
`factory/runner/runner.py` while reporting only `pulse/digest.py` reached
`agent-done`, and the PR body listed the allowed file only.

**Now:** `Runner._observed_changes(base_sha, reported)` returns the union of the
branch diff and the claim, plus the set of files the diff contains that the agent
never reported. The union drives the GATE 2 scope check, the run log, and the
PR's changed-files list. Three stop conditions:

| Situation | Outcome |
|---|---|
| Observed file is outside `## Allowed files` | `agent-needs-help` — scope violation (words changed to "the branch touched", since the branch is the witness now) |
| Observed file is allowed but unreported | `agent-needs-help` — an understated report is not reviewable evidence |
| The diff cannot be read at all | `agent-needs-help` — fail closed; the gate cannot run, so nothing is pushed |

Fix rounds use the same observation against the previous head for an honest log
entry, but degrade to the report if the diff is unreadable — a run that already
pushed once should not wedge on a git quirk, and the head-move check still
applies there.

**Verified:** four tests in `ScopeAndBuildTests`. Three of them **fail against
the previous commit** (`test_under_reported_diff_cannot_hide_an_out_of_scope_edit`,
`test_unreported_in_scope_change_is_a_claim_mismatch`,
`test_unverifiable_diff_fails_closed`) and pass now — checked by stashing the
runner change and re-running.

## 2. The agent process holds no forge credentials (F3)

**Was:** `ClaudeAgent._run` inherited the runner's whole environment and the
worktree's git config. The deny list was therefore the *only* boundary, and
prefix-matched `--disallowedTools` rules are walked around by shell indirection
(`bash -c "gh pr merge 12"`, `xargs`, `python -c`). `governance.md` §2 claimed
the agent "isn't in the same trust domain" — it was.

**Now:** two mechanisms in `agent.py`:

- `build_agent_env()` — pure; drops `GH_TOKEN`, `GITHUB_TOKEN`,
  `GIT_ASKPASS`, `SSH_AUTH_SOCK`, `PULSE_API_TOKEN`, `PULSE_MONITOR_TOKEN`,
  `NPM_TOKEN`, `NODE_AUTH_TOKEN`, and the `AWS_*` / `AZURE_*` / `ARM_*` /
  `GCLOUD_*` / `GOOGLE_*` / `VERCEL_*` / `DIGITALOCEAN_*` / `DOCKER_*` /
  `HETZNER_*` / `CLOUDFLARE_*` / `FLY_*` families. The model provider key
  (`ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `OPENAI_API_KEY`) is kept:
  the agent cannot run without it and it grants nothing on the forge.
- `git_credentials_withheld()` — context manager that saves, removes, and
  restores the worktree's `http.<url>.extraheader` and `credential.*` entries.
  This matters because `actions/checkout` persists a token in `.git/config`, so
  an empty environment alone would still have allowed a push. `ClaudeAgent._run`
  wraps the agent invocation in it; scrubbing is opt-out via
  `scrub_credentials=False` for tests that need inherited state.

**Verified:** `factory/runner/test/test_agent_credentials.py` — 10 tests covering
what is removed, what survives, that no key in the declared deny-set can leak by
construction, that the subprocess really receives the scrubbed env (captured at
the `subprocess.run` boundary), and that a fake `.extraheader` is invisible
inside the context manager and restored byte-for-byte afterwards.

## Verification

```
make ci        # 132 tests: 22 product + 104 runner harness + 6 factory tools — green
make simulate  # 3/3 scenarios unchanged (done / refusal / wisdom stop)
make monitor   # 7/7
```

`docs/factory/governance.md` §2 was rewritten to describe the three layers
honestly, and R-004/R-005 were added with their adoption tests.

## Still open from the review

F2 (the `factory-run.yml` step grants `contents: read` and sets no `GH_TOKEN` —
the first live tick still cannot push), F4 (Qodo inline comments are not parsed;
a body-only "clean" review can pass a run), F5 (guarded-path flagging is
documented, not implemented), F6 (redaction misses JSON-shaped and URL-embedded
secrets), F8 (`CANCELLED` CI reads as green).
