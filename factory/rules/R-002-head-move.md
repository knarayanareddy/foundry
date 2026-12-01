# R-002 — Agent commit claims are verified by head movement
- **Source:** lesson #13 (docs/factory/lessons.md), 2026-12-01 — the first
  simulate evidence logged "PR opened at sha-main-0"; a PR at base-sha is
  indistinguishable from an empty PR.
- **Rule:** A `committed: true` claim from the agent is accepted only when the
  branch head actually moved off base (build stage and every fix round). A
  claimed commit with an unmoved head stops the run before push.
- **Enforcement:** `factory/runner/runner.py` (build + fix-round head checks);
  `factory/gates/quality-gate.md` rule 10
- **Adoption test:** `factory/runner/test/test_runner.py::CommitVerificationTests`
- **Status:** adopted
- **Review:** 2026-12-01
