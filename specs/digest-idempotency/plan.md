# Plan — idempotent daily digest

**Approach (takes a position on the open question):** compare
`max(entries.created_at)` for the digest day against `digests.created_at` —
**no schema change** (the `digests.created_at` column already records when the
body was stored; `save_digest` upserts it). A digest is stale when it is
missing, or when any entry for that day was created after the digest. This
satisfies AC4 without a migration (`pulse/store.py` is a guarded path —
avoiding the change avoids the guard friction; if Wisdom disagrees, the
migration goes through human review by design).

**Edge semantics:**
- `created_at` strings are UTC ISO-8601 with second precision — lexicographic
  comparison is chronological (same format, same zone). Pin this with a test.
- Entries with `entry_date` != today are ignored for today's staleness check.
- Tie (entry created in the same second as the digest): treat as **not stale**
  (>= comparison the other way) and record the choice in a test — the cheaper
  error is one extra regeneration, not an infinite stale loop.

**Files touched (scope):** `pulse/jobs.py` (flag + decision), `pulse/store.py`
(read-only helper `max_entry_created_at(day)` — read-only, still guarded-path
review), `tests/spec/spec_digest_idempotency.py` (the red tests, committed with
this spec), `tests/test_store.py` (helper tests).

**Risks:**
1. Clock skew between entry writes and digest builds → mitigated by the
   single-DB monotonic assumption + tie test.
2. Someone adds entries *during* a digest build → the build is short; worst
   case one stale cycle, self-heals on next run. Acceptable; documented.
3. `--if-stale` masks a real generation failure → the command still prints the
   failure and exits non-zero on genuine errors; only the *skip* path is quiet.

**Verification:** new unit tests for each AC; existing suite green; `make ci`.
