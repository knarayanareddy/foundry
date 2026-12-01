# R-009 — Every push states its own rollback
- **Source:** roadmap R16 (planning package, Phase 4A — not in this repo), after
  Claude Ship PR Steward; `deliveries/2026-12-01-stage-4a-remainder.md`.
- **Rule:** Every push the runner makes — the opening PR and every fix round —
  carries, in the same place a reader is already looking, **what changed and how
  to undo it**: the `git revert` command for that commit, the branch it applies
  to, and the files it touched. Before merge the honest undo is "close the PR";
  after merge it is the revert. Both are stated, because the reader may be at
  either moment.
- **Enforcement:** `runner.rollback_note` rendered into the PR body (`_open_pr`)
  and into every fix-round comment; the same section exists in
  `.github/pull_request_template.md` for human PRs.
- **Adoption test:** `factory/runner/test/test_runner.py::RollbackTransparencyTests`
- **Status:** adopted
- **Review:** 2026-12-01
