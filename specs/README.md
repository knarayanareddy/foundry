# specs/ — the specification layer (A-SDLC L2)

Per-feature specs live here: `specs/<feature>/spec.md` (what/why/acceptance),
`plan.md` (approach, files touched, risks), `tasks.md` (ordered, ticket-sized).

A spec is **ticket-backed**: every spec links the GitHub issue it came from, and
the runner's Wisdom investigation (GATE 1) verifies the spec against the codebase
before any implementation starts.

Status: layer contract defined; first spec-backed feature is live:
**`digest-idempotency/`** (ticket-03) — spec → plan → tasks, with its contract
tests committed as red-by-design under `tests/spec/` (`make spec-tests`; the
names keep them out of the green suite until the ticket is implemented).

## Writing a new spec

1. Copy the three-file shape from `digest-idempotency/`.
2. `plan.md` must **take a position** on every open question in `spec.md`
   (Wisdom may override with evidence — that's GATE 1's job, not an excuse for
   an unpositioned plan).
3. Contract tests go in `tests/spec/spec_<feature>.py` — red until done, green
   when the ticket lands, then promoted into the normal suite.
4. Link the GitHub issue number in `spec.md` once the ticket is posted.
