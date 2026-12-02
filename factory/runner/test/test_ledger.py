"""G10 hash-chained-ledger tests — verify, tamper/truncation detection, CLI.

Offline, stdlib only. These pin the ledger's contract: decision entries are
chained like the journal, the head file anchors count+hash so truncation is
detectable, and the CLI turns verification into an exit code CI can gate on.
"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from factory.runner.journal import GENESIS
from factory.runner.ledger import (
    HEAD_NAME,
    LEDGER_NAME,
    Ledger,
    main,
    read_head,
    verify_ledger,
)


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = os.path.join(self.tmp.name, "run-1")

    def ledger(self) -> Ledger:
        return Ledger(self.run_dir, "run-1")

    # ---- happy path -------------------------------------------------------
    def test_entries_are_chained_and_head_matches(self) -> None:
        led = self.ledger()
        e0 = led.append("admission", stage="admit", outcome="allow", ticket=7)
        e1 = led.append("gate", stage="scope", outcome="pass", changed=["a.py"])
        e2 = led.append("finish", outcome="agent-done", label="agent-done")
        self.assertEqual(e0["prev_hash"], GENESIS)
        self.assertEqual(e1["prev_hash"], e0["hash"])
        self.assertEqual(e2["prev_hash"], e1["hash"])
        ok, problems, count = verify_ledger(led.path)
        self.assertTrue(ok, problems)
        self.assertEqual(count, 3)
        head = read_head(led.path)
        self.assertEqual(head["count"], 3)
        self.assertEqual(head["head"], e2["hash"])

    def test_reopen_continues_the_chain(self) -> None:
        led = self.ledger()
        led.append("admission", outcome="allow")
        led2 = Ledger(self.run_dir, "run-1")
        e = led2.append("gate", outcome="pass")
        self.assertEqual(e["seq"], 1)
        ok, problems, count = verify_ledger(led2.path)
        self.assertTrue(ok, problems)
        self.assertEqual(count, 2)

    # ---- tamper / truncation detection ------------------------------------
    def test_edited_entry_is_detected(self) -> None:
        led = self.ledger()
        led.append("admission", outcome="allow")
        led.append("gate", stage="scope", outcome="pass")
        with open(led.path, encoding="utf-8") as fh:
            lines = fh.readlines()
        ev = json.loads(lines[1])
        ev["outcome"] = "fail"  # flip a gate verdict, keep the hash
        lines[1] = json.dumps(ev, sort_keys=True, separators=(",", ":")) + "\n"
        with open(led.path, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        ok, problems, _ = verify_ledger(led.path)
        self.assertFalse(ok)
        self.assertTrue(any("hash mismatch" in p for p in problems), problems)

    def test_truncation_is_detected_via_head(self) -> None:
        led = self.ledger()
        for i in range(4):
            led.append("stage", stage=f"s{i}")
        with open(led.path, encoding="utf-8") as fh:
            lines = fh.readlines()
        with open(led.path, "w", encoding="utf-8") as fh:
            fh.writelines(lines[:2])  # drop the tail; head still names 4
        ok, problems, count = verify_ledger(led.path)
        self.assertFalse(ok)
        self.assertEqual(count, 2)
        self.assertTrue(any("truncation" in p for p in problems), problems)

    def test_rechained_after_truncation_still_fails_on_head(self) -> None:
        """An attacker who re-chains the JSONL cannot also fake the anchor
        without editing two files consistently — the head still names the
        original count, so the divergence is visible."""
        led = self.ledger()
        for i in range(4):
            led.append("stage", stage=f"s{i}")
        with open(led.path, encoding="utf-8") as fh:
            lines = fh.readlines()
        # truncate to 2 entries and re-chain them honestly (fresh genesis run)
        from factory.runner.journal import event_hash
        rechain = []
        prev = GENESIS
        for i, raw in enumerate(lines[:2]):
            ev = json.loads(raw)
            ev["seq"] = i
            ev["prev_hash"] = prev
            ev["hash"] = event_hash(ev)
            rechain.append(json.dumps(ev, sort_keys=True, separators=(",", ":")) + "\n")
            prev = ev["hash"]
        with open(led.path, "w", encoding="utf-8") as fh:
            fh.writelines(rechain)
        ok, problems, count = verify_ledger(led.path)
        self.assertFalse(ok)
        self.assertEqual(count, 2)
        self.assertTrue(any("head" in p for p in problems), problems)

    def test_missing_ledger_fails_cleanly(self) -> None:
        ok, problems, count = verify_ledger(os.path.join(self.run_dir, "nope.jsonl"))
        self.assertFalse(ok)
        self.assertEqual(count, 0)
        self.assertTrue(problems)

    # ---- CLI ----------------------------------------------------------------
    def run_cli(self, argv) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_cli_verify_exit_codes(self) -> None:
        led = self.ledger()
        led.append("admission", outcome="allow")
        code, out = self.run_cli(["verify", led.path])
        self.assertEqual(code, 0)
        self.assertIn("ledger OK", out)
        # tamper, then verify again
        with open(led.path, "a", encoding="utf-8") as fh:
            fh.write('{"seq": 99, "hash": "bad"}\n')
        code, out = self.run_cli(["verify", led.path])
        self.assertEqual(code, 1)
        self.assertIn("ledger FAILED", out)

    def test_cli_head(self) -> None:
        led = self.ledger()
        led.append("admission", outcome="allow")
        code, out = self.run_cli(["head", led.path])
        self.assertEqual(code, 0)
        self.assertIn("head", json.loads(out))
        empty_dir = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty_dir)
        code, out = self.run_cli(["head", os.path.join(empty_dir, LEDGER_NAME)])
        self.assertEqual(code, 1)

    def test_cli_usage(self) -> None:
        code, _ = self.run_cli([])
        self.assertEqual(code, 2)

    def test_head_file_name_is_stable(self) -> None:
        led = self.ledger()
        led.append("x")
        self.assertEqual(os.path.basename(led.head_path), HEAD_NAME)
        self.assertEqual(os.path.basename(led.path), LEDGER_NAME)


if __name__ == "__main__":
    unittest.main()
