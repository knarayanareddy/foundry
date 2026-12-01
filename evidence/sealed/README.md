# evidence/sealed/ — sealed acceptance checks

One file per ticket: `ticket-<N>.txt`. Each non-empty line that does not
start with `#` is a shell command that **must exit 0** at GATE 3 (after local
checks, before push) and is **re-run after every fix round**.

## Rules

- The **owner** writes these when creating the ticket — an acceptance check
  for something the visible tests do not cover (the *sealed-envelope* pattern).
- Contents and command output **never appear** in prompts, run logs, or ticket
  comments — the runner records only pass/fail and the line number.
- Failure ⇒ `agent-needs-help`, nothing pushed. The owner reads the file
  locally to diagnose; the agent is never shown what it missed.
- A missing file ⇒ runs proceed normally (sealed checks are optional).
- An unreadable sealed file ⇒ the run **fails closed** (escalates), never skips.

## Why

An agent motivated to game its own visible tests cannot tailor code to checks
it has never seen. This closes the last gaming surface the visible-test
discipline (red test first, gates, review) leaves open.

Source: the dark-factory "sealed-envelope" pattern (awesome-software-factories
catalog) and the AgentDojo lesson that gates an agent can see are gates an
agent can game — Stage-4A roadmap item R2 of the factory-research package
(sibling directory of this repo). Enforced by
`factory/runner/runner.py::_run_sealed_checks`; pinned by
`factory/runner/test/test_sealed.py`.
