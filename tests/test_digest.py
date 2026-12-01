"""Digest tests — AGENTS.md rule 1 lives here: empty input must not crash."""
import unittest

from pulse.digest import build_digest
from pulse.store import Entry


def _entry(id: int, author: str, did: str = "", will: str = "", blockers: str = "") -> Entry:
    return Entry(id=id, author=author, did=did, will=will, blockers=blockers,
                 entry_date="2026-11-02", created_at="2026-11-02T09:00:00+00:00")


class DigestTests(unittest.TestCase):
    def test_empty_input_returns_note_not_crash(self) -> None:
        body = build_digest([], "2026-11-02")
        self.assertIn("No standup entries", body)
        self.assertIn("2026-11-02", body)

    def test_groups_sorted_by_author(self) -> None:
        entries = [_entry(1, "zoe"), _entry(2, "ada"), _entry(3, "mia")]
        body = build_digest(entries, "2026-11-02")
        self.assertLess(body.index("## ada"), body.index("## mia"))
        self.assertLess(body.index("## mia"), body.index("## zoe"))

    def test_blockers_first_within_group(self) -> None:
        entries = [_entry(1, "ada", did="did things", will="will things", blockers="db down")]
        body = build_digest(entries, "2026-11-02")
        self.assertLess(body.index("BLOCKED"), body.index("Did:"))
        self.assertLess(body.index("Did:"), body.index("Will:"))

    def test_empty_fields_skipped_and_placeholder_used(self) -> None:
        body = build_digest([_entry(1, "ada")], "2026-11-02")
        self.assertIn("(no details recorded)", body)
        self.assertNotIn("Did:", body)

    def test_footer_counts(self) -> None:
        entries = [_entry(1, "a", blockers="x"), _entry(2, "b")]
        body = build_digest(entries, "2026-11-02")
        self.assertIn("2 entries, 1 blocked.", body)
        self.assertIn("1 entry, 0 blocked.", build_digest([_entry(1, "a")], "2026-11-02"))


if __name__ == "__main__":
    unittest.main()
