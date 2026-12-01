"""Qodo review parser tests — fixtures stand in for live review shapes.

The parser's contract: recognize known Qodo markdown shapes; map Critical→High;
fail loud (status="failed") on review-looking text it cannot parse; never
invent findings; treat empty/approve bodies as clean. When the live review
format differs, the first real connection produces a `failed` escalation with
the raw shape in notes — add a fixture here, extend the parser, move on.
"""
import unittest

from factory.runner.qodo import (
    is_qodo_reviewer,
    parse_qodo_review,
    review_from_gh,
)

HEADING_FIXTURE = """## Pull Request Review

### Summary
The digest ordering change looks mostly right. Found issues below.

#### 1. [Critical] [Bug] Blockers do not sort first when entry is None
file: `pulse/digest.py`, line 42
The sort key assumes every entry has blockers...

#### 2. [High] [Rule violation] Missing failing-test-first for the sort fix
No test demonstrates the previous ordering failure.

#### 3. [Medium] [Requirement gap] Empty-input note not surfaced in digest
Acceptance criterion 2 unmet.

#### 4. [Low] [Style] Variable name `e` is not descriptive
Nit.
"""

BOLD_FIXTURE = """**Review summary:** 3 findings.

- **High** · Bug · Off-by-one in blocker count
  file: `pulse/digest.py` line 17
- **Medium** · Requirement gap · Criteria unchecked
- **Low** · Style · naming nit
"""

UNPARSEABLE_FIXTURE = """## Review

We noticed some things that may or may not matter.
The analysis pipeline returned an unexpected result shape.
"""


class ReviewerDetectionTests(unittest.TestCase):
    def test_qodo_logins_detected(self) -> None:
        for login in ("qodo-ai[bot]", "Qodo-CR", "qodo-reviewer", "qodo"):
            self.assertTrue(is_qodo_reviewer(login), msg=login)
        for login in ("", "octocat", "dependabot[bot]"):
            self.assertFalse(is_qodo_reviewer(login), msg=login)


class ParseShapeTests(unittest.TestCase):
    def test_heading_shape(self) -> None:
        outcome = parse_qodo_review(HEADING_FIXTURE)
        self.assertEqual(outcome.status, "completed")
        sev = [f.severity for f in outcome.findings]
        self.assertEqual(sev, ["High", "High", "Medium", "Low"])  # Critical->High
        titles = [f.title for f in outcome.findings]
        self.assertIn("Blockers do not sort first when entry is None", titles[0])
        self.assertEqual(outcome.findings[0].ftype, "Bug")
        self.assertIn("pulse/digest.py:42", outcome.findings[0].body)  # file:line captured

    def test_bold_list_shape(self) -> None:
        outcome = parse_qodo_review(BOLD_FIXTURE)
        self.assertEqual(outcome.status, "completed")
        self.assertEqual([f.severity for f in outcome.findings],
                         ["High", "Medium", "Low"])
        self.assertEqual(outcome.findings[0].ftype, "Bug")

    def test_empty_body_is_clean(self) -> None:
        outcome = parse_qodo_review("")
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.findings, [])

    def test_approve_text_is_clean(self) -> None:
        outcome = parse_qodo_review("Looks good to me.")
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.findings, [])

    def test_unparseable_review_fails_loud(self) -> None:
        outcome = parse_qodo_review(UNPARSEABLE_FIXTURE)
        self.assertEqual(outcome.status, "failed")
        self.assertIn("parser fixture", outcome.notes)
        self.assertEqual(outcome.findings, [])  # never invent findings


class ReviewSelectorTests(unittest.TestCase):
    def _review(self, login="qodo-ai[bot]", state="COMMENTED", body="", commit="sha-head"):
        return {"user": {"login": login}, "state": state, "body": body, "commit_id": commit}

    def test_picks_qodo_review_covering_head(self) -> None:
        reviews = [self._review(body=HEADING_FIXTURE, commit="sha-old"),
                   self._review(body=HEADING_FIXTURE, commit="sha-head")]
        r = review_from_gh(reviews, "sha-head")
        self.assertIsNotNone(r)
        self.assertEqual(r.status, "completed")
        self.assertTrue(r.findings)

    def test_stale_review_only_returns_none(self) -> None:
        reviews = [self._review(body=HEADING_FIXTURE, commit="sha-old")]
        self.assertIsNone(review_from_gh(reviews, "sha-head"))

    def test_non_qodo_reviews_ignored(self) -> None:
        reviews = [self._review(login="octocat", body=HEADING_FIXTURE)]
        self.assertIsNone(review_from_gh(reviews, "sha-head"))

    def test_pending_state(self) -> None:
        r = review_from_gh([self._review(state="PENDING")], "sha-head")
        self.assertEqual(r.status, "pending")

    def test_missing_commit_id_accepted_with_note(self) -> None:
        r = review_from_gh([self._review(body="", commit="")], "sha-head")
        self.assertEqual(r.status, "completed")
        self.assertIn("coverage unverified", r.notes)

    def test_failed_parse_carries_notes(self) -> None:
        r = review_from_gh([self._review(body=UNPARSEABLE_FIXTURE)], "sha-head")
        self.assertEqual(r.status, "failed")
        self.assertTrue(r.notes)


if __name__ == "__main__":
    unittest.main()
