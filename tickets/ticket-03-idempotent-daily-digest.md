# Jobs: idempotent daily digest (only regenerate when stale)

## What/Why
The factory may re-run `jobs digest` from cron, a workflow, or a human — three
times a day. Regenerating identical digests burns time and creates churn in the
digest history. The command should be idempotent: regenerate only when today's
digest is missing or entries changed after it was built.

**Spec-backed:** see `specs/digest-idempotency/` (spec → plan → tasks) before
implementing; the Wisdom investigation (GATE 1) must reconcile the spec with the
current code.

## Acceptance criteria
- [ ] `python3 -m pulse.jobs digest --if-stale` regenerates only when today's
      digest is missing OR any entry's `created_at`/update is newer than the
      stored digest's build time; otherwise it exits 0 printing "up to date"
- [ ] `--if-stale` with no entries: writes nothing, exits 0, prints the quiet-day
      reason (house rule 1: explicit, not a crash)
- [ ] Plain `digest` (no flag) keeps today's behavior — always regenerate
- [ ] The stored digest records the source-entry watermark it was built from, so
      staleness is checkable without re-reading all entries
- [ ] Behavior is deterministic given (entries, watermark) — no wall-clock reads
      in the decision path beyond "today"

## Must not break
- `jobs seed` + `jobs digest` demo flow end-to-end
- `save_digest` UNIQUE(digest_date) contract
- All existing tests

## Allowed files
- pulse/jobs.py
- pulse/store.py
- pulse/digest.py
- tests/
