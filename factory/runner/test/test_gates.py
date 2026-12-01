"""Gate-policy tests — the machine face of factory/gates/quality-gate.md."""
import os
import unittest

from factory.runner.gates import (
    ALL_DISPOSITIONS,
    CLEARING_DISPOSITIONS,
    GATE_FILE,
    GatePolicy,
    flagged,
    gate_file_exists,
    is_stall,
    must_fix,
    open_blockers,
)
from factory.runner.forge import Finding

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def f(id: int, severity: str, disposition: str | None = None) -> Finding:
    return Finding(id=id, severity=severity, ftype="Bug", title=f"finding {id}",
                   disposition=disposition)


class GatePolicyTests(unittest.TestCase):
    def test_high_and_medium_block(self) -> None:
        self.assertTrue(must_fix("High"))
        self.assertTrue(must_fix("Medium"))

    def test_low_does_not_block(self) -> None:
        self.assertFalse(must_fix("Low"))

    def test_open_blockers_excludes_cleared_dispositions(self) -> None:
        findings = [f(1, "High", "fixed"), f(2, "Medium", "disputed"),
                    f(3, "High"), f(4, "Low")]
        blockers = open_blockers(findings)
        self.assertEqual([b.id for b in blockers], [3])

    def test_needs_info_does_not_clear_a_blocker(self) -> None:
        # per the gate: an unresolved question at/above threshold = not done
        findings = [f(1, "Medium", "needs-info")]
        self.assertEqual([b.id for b in open_blockers(findings)], [1])

    def test_disposition_vocabulary_is_closed(self) -> None:
        self.assertEqual(ALL_DISPOSITIONS, frozenset({"fixed", "disputed", "needs-info"}))
        self.assertTrue(CLEARING_DISPOSITIONS <= ALL_DISPOSITIONS)

    def test_low_findings_are_flagged_not_fixed(self) -> None:
        findings = [f(1, "Low"), f(2, "High"), f(3, "Low")]
        self.assertEqual([x.id for x in flagged(findings)], [1, 3])

    def test_stall_detection(self) -> None:
        self.assertTrue(is_stall([]))
        self.assertFalse(is_stall(["pulse/digest.py"]))

    def test_gate_file_is_committed_in_the_repo(self) -> None:
        # the runner enforces a policy that humans can read at a known path
        self.assertTrue(gate_file_exists(REPO_ROOT),
                        f"{GATE_FILE} missing — runner and markdown gate must not diverge")

    def test_policy_defaults_mirror_the_markdown_gate(self) -> None:
        p = GatePolicy()
        self.assertEqual(p.max_fix_rounds, 2)
        self.assertEqual(p.wisdom_max_open_questions, 2)
        with open(os.path.join(REPO_ROOT, GATE_FILE), encoding="utf-8") as fh:
            content = fh.read()
        for token in ("High", "Medium", "Low", "stall", "not done", "quality-gate"):
            self.assertIn(token, content,
                          f"gate markdown no longer mentions {token!r} — re-sync gates.py")


if __name__ == "__main__":
    unittest.main()
