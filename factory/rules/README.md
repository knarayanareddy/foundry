# Mined rules (the learn-loop's output format)

A rule here is **adopted** only when it names an enforcement location with a
test. Prose rules without enforcement are wishes — the weekly cycle in
`docs/factory/learning.md` step 3 forces adopt-or-drop.

## Rule file format

```markdown
# R-NNN — <one-line rule>
- **Source:** lesson #N (docs/factory/lessons.md), date
- **Rule:** <the durable statement — what the factory must always do / never do>
- **Enforcement:** <file + mechanism: gate policy, runner check, CI lint, playbook step>
- **Adoption test:** <the test that fails if the rule is violated or removed>
- **Status:** adopted | candidate | pruned (<reason>)
- **Review:** <date of last weekly-cycle review>
```

## Active rules

| Id | Rule | Enforcement | Status |
|---|---|---|---|
| R-001 | Empty input never crashes a digest | `pulse/digest.py` + tests | adopted |
| R-002 | Agent commit claims verified by head movement | runner build + fix rounds | adopted |
| R-003 | Deny-lists are the tool boundary (allow-lists leak) | agent deny-list + tests | adopted |
| R-004 | The branch diff outranks the agent's change report | runner `_observed_changes` + scope gate | adopted |
| R-005 | The agent process holds no forge credentials | `build_agent_env` + `git_credentials_withheld` | adopted |
| R-006 | A review's findings live in the body *and* inline comments | `qodo.parse_inline_comments` + dual-endpoint fetch | adopted |
| R-007 | An unknown CI verdict is not a pass | `forge.classify_ci_checks` (allow-list) | adopted |
| R-008 | Reviewer silence is not approval (verdict bound to head SHA) | `reviews.review_for_head` + three-payload fetch | adopted |
| R-009 | Every push states its own rollback | `runner.rollback_note` → PR body + fix-round comments | adopted |
| R-010 | A run records its agent build and per-stage prompt digests | `_record_provenance` + `AgentResult.prompt_sha` | adopted |
| R-011 | A finding disposition is recorded as data, not prose | `_record_dispositions` + `triage_order` | adopted |

Adding a rule: copy the format above, file as `R-NNN-<slug>.md`, add a row
here. Pruning: move to `archive/` with the reason in the file.
