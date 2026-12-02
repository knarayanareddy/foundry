"""Scheduled-job entry points (the factory's async surface; later wired to Vercel cron)."""
from __future__ import annotations

import argparse
import sys
from datetime import date

from pulse.digest import build_digest
from pulse.store import Store

_DEMO = [
    ("ada", "shipped the digest renderer", "wire the cron trigger", ""),
    ("grace", "reviewed the auth guard PR", "", "staging DB migration pending"),
    ("katherine", "load-tested the entries API", "add pagination", ""),
]


def run_digest(store: Store, digest_date: str | None = None) -> str:
    day = digest_date or date.today().isoformat()
    entries = store.list_entries(day)
    body = build_digest(entries, day)
    store.save_digest(day, body)
    return body


#: The stable reason string for the quiet-day case. `is_stale` is its only
#: producer and `tests/spec/spec_digest_idempotency.py` pins the substring, so
#: the CLI can match on the constant instead of free-text (R-001: explicit,
#: machine-checkable — not a crash, not a guess).
NO_ENTRIES_REASON = "no entries for this day — nothing to build"


def is_stale(store: Store, digest_date: str | None = None) -> tuple[bool, str]:
    """Pure staleness decision (T2) — AC1/AC2 of `specs/digest-idempotency/`.

    Returns `(stale, reason)`. A digest for `digest_date` is stale when:
      - the day has no entries (AC2 quiet day: nothing to build; the reason is
        explicit per house rule 1 / R-001),
      - no digest is stored for the day,
      - any entry was created after the stored digest (the entry watermark is
        newer than `digests.created_at`).

    A same-second tie is NOT stale — `specs/digest-idempotency/plan.md` takes
    the position that the cheaper error is one extra regeneration, not an
    infinite stale loop. No printing and no wall-clock reads beyond "which day
    is today" (AC5): the decision is deterministic given (entries, digest).
    """
    day = digest_date or date.today().isoformat()
    watermark = store.max_entry_created_at(day)
    if watermark is None:
        return True, NO_ENTRIES_REASON
    digest = store.digest_for(day)
    if digest is None:
        return True, f"no stored digest for {day}"
    if watermark > digest.created_at:
        return True, (f"entries newer than the stored digest "
                      f"(watermark {watermark} > digest {digest.created_at})")
    return False, "stored digest is newer than every entry for this day"


def seed(store: Store, digest_date: str | None = None) -> int:
    day = digest_date or date.today().isoformat()
    n = 0
    for author, did, will, blockers in _DEMO:
        store.add_entry(author, did=did, will=will, blockers=blockers, entry_date=day)
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pulse.jobs", description="Pulse jobs")
    parser.add_argument("command", choices=["digest", "seed"])
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (default: today)")
    parser.add_argument("--db", default="pulse.db")
    parser.add_argument("--if-stale", action="store_true",
                        help="regenerate only when the stored digest is missing or "
                             "entries are newer than it (idempotent-digest spec AC1/AC2)")
    args = parser.parse_args(argv)

    store = Store(args.db)
    try:
        if args.command == "digest":
            if args.if_stale:
                stale, reason = is_stale(store, args.date)
                if not stale:
                    # AC1 skip path: quiet, exit 0, still says why.
                    print(f"digest up to date ({reason})")
                    return 0
                if reason == NO_ENTRIES_REASON:
                    # AC2 quiet day: write nothing, exit 0, print the reason.
                    print(f"digest skipped: {reason}")
                    return 0
                # A genuine regeneration still prints and can fail loudly
                # (plan.md risk 3: --if-stale must not mask generation errors).
                print(f"digest stale: {reason} — regenerating")
            print(run_digest(store, args.date))
        else:
            count = seed(store, args.date)
            print(f"seeded {count} demo entries for {args.date or date.today().isoformat()}")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
