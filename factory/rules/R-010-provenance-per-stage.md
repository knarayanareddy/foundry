# R-010 — A run records which agent build and which prompt produced it
- **Source:** roadmap R10-lite (Phase 4A), 12-Factor AgentOps pinning/replay;
  `deliveries/2026-12-01-stage-4a-remainder.md`.
- **Rule:** `state.json` records `agent.version` (the CLI build, `"stub"` for
  simulated runs, `"unknown"` when unreadable) and `prompts.<stage>` (a sha256
  prefix of the **built** prompt for `wisdom`, `build`, `fix_round_<n>`). The
  same facts also go to the run-log mirror, because the Actions workspace is
  ephemeral and the ticket comment is the durable copy. Provenance never gates a
  run: an unreadable version is recorded as `unknown`, never invented and never
  fatal.
- **Enforcement:** `agent.prompt_sha` / `agent.agent_version` on every
  `AgentResult` (both adapters), `runner._record_provenance` on every stage.
- **Adoption test:** `test_runner.py::ProvenanceTests`, `::PromptShaTests`
- **Status:** adopted
- **Review:** 2026-12-01
