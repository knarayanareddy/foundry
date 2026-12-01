# Digest: weekly rollup command

## What/Why
Teams read daily digests, but the weekly retro needs one artifact: a rollup of
the whole week — recurring blockers, who was blocked most, and the day-over-day
trend. Today that means reading seven digests by hand.

## Acceptance criteria
- [ ] `python3 -m pulse.jobs rollup --week-of YYYY-MM-DD` builds a rollup digest
      for the ISO week containing that date and saves it (re-running for the same
      week replaces, never duplicates)
- [ ] Rollup lists, per author: number of entries, days blocked, and the blocker
      texts (deduplicated, chronological)
- [ ] Rollup ends with a one-line trend summary computed from the week's entries
      (e.g. "blockers: 4 across 3 days, peaking Tuesday")
- [ ] A week with zero entries produces an explicit "quiet week" rollup — no
      crash, no empty sections (house rule 1)
- [ ] A week with entries from only some days still renders deterministically
      (missing days are shown, not skipped silently)

## Must not break
- `build_digest` daily behavior and its existing tests (tests/test_digest.py)
- `POST /api/digests` + `/api/digests/latest` shapes
- `python3 -m pulse.jobs digest|seed` behavior

## Allowed files
- pulse/digest.py
- pulse/jobs.py
- tests/test_digest.py
- tests/test_jobs.py
