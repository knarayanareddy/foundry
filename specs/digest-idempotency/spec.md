# Spec — idempotent daily digest

**Ticket:** `tickets/ticket-03-idempotent-daily-digest.md` (post as an issue;
record the issue number here when created: #___)
**Status:** DRAFT — GATE 1 (Wisdom investigation) must reconcile this spec with
the current code before any implementation starts.
**Layer:** L2 (Context & Planning) — spec → plan → tasks, per `specs/README.md`.

## What / Why

The digest command may be invoked from cron, a workflow, or a human — multiple
times a day. Regenerating an identical digest burns time and churns digest
history. `jobs digest` should be idempotent: rebuild only when today's digest
is missing or entries are newer than the stored digest.

## Acceptance criteria (the contract — mirrors the ticket)

- [ ] AC1: `digest --if-stale` regenerates only when today's digest is missing
      OR any entry newer than the stored digest exists; otherwise exits 0 with
      an "up to date" message.
- [ ] AC2: With no entries, `--if-stale` writes nothing, exits 0, and prints the
      quiet-day reason (house rule 1 / R-001: explicit, not a crash).
- [ ] AC3: Plain `digest` (no flag) keeps today's behavior — always regenerate.
- [ ] AC4: The stored digest records the source-entry watermark it was built
      from, so staleness is checkable without re-reading all entries.
- [ ] AC5: Deterministic given (entries, watermark) — no wall-clock reads in the
      decision path beyond "which day is today".

## Non-goals

- No scheduler daemon — cron / Actions trigger the command.
- No change to digest content or format.
- No change to the HTTP API.

## Open design questions (must be < 2 before GATE 1 passes)

1. Watermark storage: a new `digests.built_from` column vs. comparing
   `digests.created_at` against `max(entries.created_at)` for the day?
   → `plan.md` takes a position; Wisdom may override with evidence.
