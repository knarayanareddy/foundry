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
    args = parser.parse_args(argv)

    store = Store(args.db)
    try:
        if args.command == "digest":
            print(run_digest(store, args.date))
        else:
            count = seed(store, args.date)
            print(f"seeded {count} demo entries for {args.date or date.today().isoformat()}")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
