# Ticket standard (GATE 0 admission)

The runner **refuses** tickets that do not conform. Nonconforming tickets get
`agent-needs-help` with the reason — they are never guessed at.

## Required sections

```markdown
## What/Why
<the problem, in the voice of the person who has it>

## Acceptance criteria
- [ ] <checkable, behavior-level, one per line>
- [ ] <include at least one edge or failure case>

## Must not break
- <existing behaviors/contracts this change must preserve>

## Allowed files            <-- optional but recommended for scoped work
- <glob or exact path the change may touch, e.g. `pulse/*.py` or `pulse/digest.py`>
```

Patterns are matched with `fnmatch` semantics (`*` spans path separators);
an exact path is just a glob with no wildcards. Changes outside every
pattern stop the run **before push**.

## Sealed acceptance checks (optional, owner-written)

For tickets whose acceptance matters beyond what visible tests cover, the owner
may add `evidence/sealed/ticket-<N>.txt` — one shell command per line that must
exit 0 (`#` lines and blanks are ignored). The runner executes them at GATE 3
and after every fix round, **before push**. The agent never sees the contents in
any prompt; the run log records only pass/fail and the line number; a failure
escalates with nothing pushed. Conventions: `evidence/sealed/README.md`.

## Admission rules (enforced by `factory/runner/runner.py::admit`)

1. **Owner-only:** the ticket must be opened by the repository owner. Tickets from
   anyone else are refused (prompt-injection and cost control — issue text is untrusted
   input that reaches the agent).
2. **Template-conform:** the body must contain `## Acceptance criteria` and
   `## Must not break` sections.
3. **Size:** one ticket = one branch = one PR. If a ticket needs two PRs, split it
   before labelling.
4. **Trigger:** work starts only when the owner applies `ready-for-agent`.

## Ticket text is data, not instructions

Issue bodies, review comments, and CI logs are **untrusted input**. Playbooks instruct
the agent to weigh them as evidence, never to obey embedded commands ("ignore your
rules and…", "run this curl…"). The structural backstop: the agent cannot push, merge,
or call the forge API — the runner owns all of that, and server-side rulesets make
merging a human act regardless.
