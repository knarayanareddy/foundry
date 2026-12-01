# R-003 — Deny-lists are the tool boundary; allow-lists leak
- **Source:** lesson #1 (docs/factory/lessons.md), 2026-12-01 — vinculo's
  finding: `--allowedTools` is additive to host settings; deny wins overlaps.
- **Rule:** The agent's tool boundary is expressed as an explicit deny list of
  dangerous commands (push, merge, forge API, force-push, reset, curl/wget).
  Never rely on an allow-list alone to contain the agent.
- **Enforcement:** `factory/runner/agent.py::DEFAULT_DISALLOWED_TOOLS` (passed
  as `--disallowedTools` on every headless run)
- **Adoption test:** `factory/runner/test/test_runner.py::SafetyStructureTests::test_deny_list_covers_the_dangerous_tools`
- **Status:** adopted
- **Review:** 2026-12-01
