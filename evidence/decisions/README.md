# evidence/decisions/ — Agent Session Review exports

Making "what did the agent decide?" a product feature of the factory
(frontier gap #6), not a one-off exercise:

- **When:** every run that touches a guarded path (`governance.md` §3), every
  `agent-needs-help` escalation, and at least one clean run per week as a
  baseline sample.
- **How:** export the agent session (Claude Code: session JSON / ASR skill
  export; other agents: their equivalent transcript) into this directory as
  `<run-id>.md` — a summary of decisions + links to the full export.
- **Redaction:** exports pass through the same redaction discipline as run
  logs (`runner.py::redact()` shapes) before they leave the machine.
- **Use:** the monthly learning cycle (`docs/factory/learning.md`) reads these
  when a gate or playbook change is proposed — decisions are evidence, not vibes.

Status: **convention defined; first exports pending real agent runs.**
