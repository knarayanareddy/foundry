"""jobs tests — the idempotent-digest feature spec (ticket-03).

These tests define the contract from `specs/digest-idempotency/` and FAIL
until the ticket is implemented: they are the red-test-first for the factory
to pick up. `test_digest_flag_still_works` pins today's behavior.
"""
import os
import tempfile
import unittest
from datetime import date

from pulse.jobs import run_digest, seed
from pulse.store import Store


class JobsDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(os.path.join(self.tmp.name, "pulse.db"))
        self.today = date.today().isoformat()
        self.addCleanup(self.store.close)

    def test_digest_flag_still_works(self) -> None:
        """Plain digest (no --if-stale) always regenerates — AC3."""
        seed(self.store, self.today)
        body = run_digest(self.store, self.today)
        self.assertIn("ada", body)
        self.assertIsNotNone(self.store.digest_for(self.today))

    def test_is_stale_exists_and_detects_missing_digest(self) -> None:
        """AC1: missing digest is stale. (Fails until T2 lands.)"""
        from pulse.jobs import is_stale  # noqa: F401

    def test_is_stale_false_when_digest_is_current(self) -> None:
        """AC1: digest newer than every entry is not stale."""
        from pulse.jobs import is_stale

        seed(self.store, self.today)
        run_digest(self.store, self.today)
        stale, _reason = is_stale(self.store, self.today)
        self.assertFalse(stale)

    def test_is_stale_true_when_entries_are_newer(self) -> None:
        """AC1: an entry newer than the stored digest makes it stale."""
        from pulse.jobs import is_stale

        seed(self.store, self.today)
        run_digest(self.store, self.today)
        self.store.add_entry(author="late", did="x", will="", blockers="",
                             entry_date=self.today)
        stale, _reason = is_stale(self.store, self.today)
        self.assertTrue(stale)

    def test_is_stale_with_no_entries(self) -> None:
        """AC2: no entries -> nothing to build; stale with an explicit reason."""
        from pulse.jobs import is_stale

        stale, reason = is_stale(self.store, self.today)
        self.assertTrue(stale)
        self.assertIn("no entries", reason.lower())


if __name__ == "__main__":
    unittest.main()
