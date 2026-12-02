"""G1 durable-journal tests — chain integrity, resume, crash tolerance.

Offline, stdlib only. These pin the journal's contract: appended events are
chained (seq + prev_hash + sha256), a torn tail is survived on resume and
preserved as evidence, and an edited or dropped event breaks verification.
"""
import json
import os
import tempfile
import unittest

from factory.runner.journal import (
    GENESIS,
    JOURNAL_NAME,
    Journal,
    canonical_json,
    event_hash,
    read_journal,
    verify_chain,
)


class JournalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = os.path.join(self.tmp.name, "run-1")

    def journal(self) -> Journal:
        return Journal(self.run_dir, "run-1")

    # ---- chain integrity ------------------------------------------------
    def test_appends_are_chained_from_genesis(self) -> None:
        j = self.journal()
        e0 = j.append("run", stage="start", ticket=7)
        e1 = j.append("stage", stage="wisdom", questions=0)
        e2 = j.append("finish", label="agent-done")
        self.assertEqual(e0["prev_hash"], GENESIS)
        self.assertEqual(e1["prev_hash"], e0["hash"])
        self.assertEqual(e2["prev_hash"], e1["hash"])
        self.assertEqual([e0["seq"], e1["seq"], e2["seq"]], [0, 1, 2])
        events = read_journal(j.path, strict=True)
        self.assertEqual(verify_chain(events), [])

    def test_canonical_json_is_key_order_independent(self) -> None:
        a = canonical_json({"b": 1, "a": {"y": 2, "x": 3}})
        b = canonical_json({"a": {"x": 3, "y": 2}, "b": 1})
        self.assertEqual(a, b)

    def test_event_hash_ignores_the_hash_field(self) -> None:
        ev = {"seq": 0, "kind": "x", "prev_hash": GENESIS}
        h = event_hash(ev)
        ev["hash"] = h
        self.assertEqual(event_hash(ev), h)  # stable whether or not hash is present

    def test_editing_an_event_breaks_verification(self) -> None:
        j = self.journal()
        j.append("run", stage="start")
        j.append("stage", stage="wisdom", questions=0)
        j.append("finish", label="agent-done")
        # tamper: rewrite the middle event's payload, keep its hash
        with open(j.path, encoding="utf-8") as fh:
            lines = fh.readlines()
        ev = json.loads(lines[1])
        ev["payload"]["questions"] = 99
        lines[1] = json.dumps(ev, sort_keys=True, separators=(",", ":")) + "\n"
        with open(j.path, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        problems = verify_chain(read_journal(j.path, strict=True))
        self.assertTrue(any("hash mismatch" in p for p in problems), problems)

    def test_dropping_an_event_breaks_verification(self) -> None:
        j = self.journal()
        for i in range(4):
            j.append("stage", stage=f"s{i}")
        with open(j.path, encoding="utf-8") as fh:
            lines = fh.readlines()
        with open(j.path, "w", encoding="utf-8") as fh:
            fh.writelines([lines[0]] + lines[2:])  # drop the second event
        problems = verify_chain(read_journal(j.path, strict=True))
        self.assertTrue(any("prev_hash" in p or "seq gap" in p for p in problems),
                        problems)

    # ---- resume / crash tolerance ----------------------------------------
    def test_resume_point_is_the_last_complete_event(self) -> None:
        j = self.journal()
        j.append("run", stage="start")
        j.append("stage", stage="wisdom")
        self.assertEqual(j.resume_point()["stage"], "wisdom")
        j2 = Journal(self.run_dir, "run-1")  # reopen: chain continues
        e = j2.append("stage", stage="build")
        self.assertEqual(e["seq"], 2)
        self.assertEqual(e["prev_hash"], j.last_hash())
        self.assertEqual(verify_chain(read_journal(j2.path, strict=True)), [])

    def test_torn_tail_survives_resume_and_is_preserved(self) -> None:
        j = self.journal()
        j.append("run", stage="start")
        j.append("stage", stage="wisdom")
        with open(j.path, "a", encoding="utf-8") as fh:
            fh.write('{"seq": 2, "kind": "stage", "stage": "build", "hal')  # crash mid-write
        # tolerant read: the two complete events survive
        events = read_journal(j.path, strict=False)
        self.assertEqual(len(events), 2)
        # strict read flags the torn line
        strict = read_journal(j.path, strict=True)
        self.assertIn("__torn_line__", strict[-1])
        # reopen: torn file is moved aside, a fresh chain starts — evidence kept
        j2 = Journal(self.run_dir, "run-1")
        corrupted = [f for f in os.listdir(self.run_dir) if f.startswith(JOURNAL_NAME)
                     and ".corrupt" in f]
        self.assertEqual(len(corrupted), 1)
        e = j2.append("run", stage="resumed")
        self.assertEqual(e["seq"], 0)
        self.assertEqual(e["prev_hash"], GENESIS)

    def test_empty_journal_has_no_resume_point(self) -> None:
        j = self.journal()
        self.assertIsNone(j.resume_point())
        self.assertEqual(j.count_events(j.path), 0)

    def test_journal_file_is_valid_jsonl(self) -> None:
        j = self.journal()
        for i in range(5):
            j.append("stage", stage=f"s{i}", data={"n": i})
        with open(j.path, encoding="utf-8") as fh:
            for raw in fh:
                json.loads(raw)  # every line parses


if __name__ == "__main__":
    unittest.main()
