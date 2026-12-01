# R-005 — The agent process holds no forge credentials
- **Source:** independent review 2026-12-01 (F3), `deliveries/2026-12-01-independent-review.md`;
  corroborated by arXiv:2601.17548 (filters collapse under adaptive attack;
  architectural isolation is the mitigation).
- **Rule:** Authorization is a credential, not a command filter. The agent
  subprocess is started with every forge/VCS/cloud token removed from its
  environment, and with the worktree's persisted git auth (`http.<url>.extraheader`,
  credential helpers) withheld for the duration of the run and restored before
  the runner pushes. The model provider key is kept — the agent cannot think
  without it, and it grants nothing on the forge. The deny list is a second
  layer, never the only one.
- **Enforcement:** `factory/runner/agent.py::build_agent_env` +
  `git_credentials_withheld`, wired into `ClaudeAgent._run`.
- **Adoption test:** `factory/runner/test/test_agent_credentials.py`
  (`AgentEnvironmentTests`, `ClaudeAgentWiringTests`, `GitCredentialWithholdTests`)
- **Status:** adopted
- **Review:** 2026-12-01
