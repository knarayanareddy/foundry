# R-004 — The branch diff outranks the agent's change report
- **Source:** independent review 2026-12-01 (F1), `deliveries/2026-12-01-independent-review.md`;
  reproduced: an agent that edited `factory/runner/runner.py` but reported only
  `pulse/digest.py` reached `agent-done`, and the PR's changed-files list showed
  the allowed file only.
- **Rule:** A gate that bounds blast radius must read the branch, not the agent.
  `changed_files` in the result contract is *output*: the observed diff
  (`git diff --name-only <base>..HEAD`) is authoritative and the claim is only
  additive. Silence is not permission — a run stops when the diff contains files
  the agent never reported, and it stops when the diff cannot be read at all.
- **Enforcement:** `factory/runner/runner.py::Runner._observed_changes` (union +
  unclaimed set), consumed by the GATE 2 scope check and by `_open_pr`; fail-closed
  when the diff is unreadable.
- **Adoption test:** `factory/runner/test/test_runner.py::ScopeAndBuildTests`
  (`test_under_reported_diff_cannot_hide_an_out_of_scope_edit`,
  `test_unreported_in_scope_change_is_a_claim_mismatch`,
  `test_unverifiable_diff_fails_closed`,
  `test_pr_changed_files_list_comes_from_the_branch`)
- **Status:** adopted
- **Review:** 2026-12-01
