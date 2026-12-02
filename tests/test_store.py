"""Store tests — schema versioning, entry round-trip, digest persistence."""
import unittest

from pulse.store import SCHEMA_VERSION, Store


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")

    def tearDown(self) -> None:
        self.store.close()

    def test_schema_version_recorded(self) -> None:
        row = self.store._conn.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        self.assertEqual(int(row["value"]), SCHEMA_VERSION)

    def test_entry_round_trip(self) -> None:
        entry = self.store.add_entry("ada", did="built X", will="test X", blockers="none",
                                     entry_date="2026-11-02")
        self.assertGreater(entry.id, 0)
        fetched = self.store.get_entry(entry.id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(fetched.author, "ada")
        self.assertEqual(fetched.entry_date, "2026-11-02")

    def test_entry_author_required(self) -> None:
        with self.assertRaises(ValueError):
            self.store.add_entry("   ")

    def test_list_entries_filtered_by_date_and_ordered(self) -> None:
        self.store.add_entry("a", entry_date="2026-11-01")
        self.store.add_entry("b", entry_date="2026-11-02")
        self.store.add_entry("c", entry_date="2026-11-01")
        day1 = self.store.list_entries("2026-11-01")
        self.assertEqual([e.author for e in day1], ["a", "c"])
        self.assertEqual(len(self.store.list_entries()), 3)

    def test_digest_save_and_latest(self) -> None:
        self.store.save_digest("2026-11-01", "old body")
        self.store.save_digest("2026-11-02", "new body")
        latest = self.store.latest_digest()
        assert latest is not None
        self.assertEqual(latest.digest_date, "2026-11-02")
        self.assertEqual(self.store.digest_for("2026-11-01").body, "old body")  # type: ignore[union-attr]

    def test_digest_upsert_same_date(self) -> None:
        self.store.save_digest("2026-11-02", "v1")
        self.store.save_digest("2026-11-02", "v2")
        rows = self.store._conn.execute("SELECT COUNT(*) c FROM digests").fetchone()
        self.assertEqual(rows["c"], 1)
        self.assertEqual(self.store.latest_digest().body, "v2")  # type: ignore[union-attr]

    # ---- T1: read-only watermark helper (digest-idempotency spec) --------
    def test_max_entry_created_at_empty_day_returns_none(self) -> None:
        self.assertIsNone(self.store.max_entry_created_at("2026-11-01"))

    def test_max_entry_created_at_latest_wins(self) -> None:
        first = self.store.add_entry("a", entry_date="2026-11-01")
        second = self.store.add_entry("b", entry_date="2026-11-01")
        self.store.add_entry("c", entry_date="2026-11-02")  # other day, ignored
        self.assertEqual(self.store.max_entry_created_at("2026-11-01"),
                         max(first.created_at, second.created_at))

    def test_max_entry_created_at_lexographic_is_chronological(self) -> None:
        # Same-format UTC ISO-8601 second-precision stamps compare in the
        # same order chronologically (pinned per specs/digest-idempotency/plan.md).
        self.store.add_entry("a", entry_date="2026-11-01")
        self.store.add_entry("b", entry_date="2026-11-01")
        stamps = [e.created_at for e in self.store.list_entries("2026-11-01")]
        self.assertEqual(max(stamps),
                         self.store.max_entry_created_at("2026-11-01"))


if __name__ == "__main__":
    unittest.main()
