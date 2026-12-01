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


class InlineCommentTests(unittest.TestCase):
    """Findings that live in `pulls/{n}/comments` — the F4 blind spot.

    A review body of "looks fine" does not mean the PR is clean: Qodo posts its
    findings as line comments. Reading only the body reports green on unfixed
    issues, which is worse than a loud failure.
    """

    def _comment(self, body, path="pulse/digest.py", line=17,
                 login="qodo-ai[bot]", commit="sha-head"):
        return {"user": {"login": login}, "body": body, "path": path,
                "line": line, "commit_id": commit}

    def _review(self, body="", state="COMMENTED", commit="sha-head"):
        return {"user": {"login": "qodo-ai[bot]"}, "state": state,
                "body": body, "commit_id": commit}

    def test_body_clean_with_inline_finding_is_not_clean(self) -> None:
        r = review_from_gh(
            [self._review(body="LGTM — nothing to flag.")], "sha-head",
            [self._comment("**High** · Bug · Blockers sort after did")])
        self.assertEqual(r.status, "completed")
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0].severity, "High")
        self.assertIn("pulse/digest.py:17", r.findings[0].body)

    def test_empty_body_with_inline_finding_is_not_clean(self) -> None:
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment("Critical: the digest drops empty input")])
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0].severity, "High")  # Critical maps to High

    def test_unlabelled_comment_blocks_at_default_severity(self) -> None:
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment("The sort key assumes blockers is never None")])
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0].severity, "Medium")
        self.assertIn("no severity label", r.notes)

    def test_stale_inline_comment_ignored(self) -> None:
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment("High: old problem", commit="sha-old")])
        self.assertEqual(r.status, "completed")
        self.assertEqual(r.findings, [])

    def test_non_qodo_inline_comment_ignored(self) -> None:
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment("High: from a human", login="octocat")])
        self.assertEqual(r.findings, [])

    def test_trivial_comment_ignored(self) -> None:
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment("👍")])
        self.assertEqual(r.findings, [])

    def test_inline_suggested_code_is_kept(self) -> None:
        """R8: the reviewer's proposed patch is the strongest triage signal."""
        body = ("**High** · Bug · Blockers sort after did\n"
                "```suggestion\nif not entry.blockers:\n    continue\n```\n")
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment(body)])
        self.assertEqual(len(r.findings), 1)
        self.assertIn("if not entry.blockers", r.findings[0].suggested_code)

    def test_inline_identifier_backticks_are_not_suggested_code(self) -> None:
        """Inline `code` is an identifier, not a patch — inflating this signal
        would make the triage order meaningless."""
        r = review_from_gh([self._review(body="")], "sha-head",
                           [self._comment("High: `pulse/digest.py` sorts wrong")])
        self.assertEqual(r.findings[0].suggested_code, "")

    def test_body_and_inline_findings_are_merged(self) -> None:
        r = review_from_gh([self._review(body=HEADING_FIXTURE)], "sha-head",
                           [self._comment("**Medium** · Requirement gap · AC2 unmet")])
        self.assertEqual(len(r.findings), 5)  # 4 in the body fixture + 1 inline
        self.assertIn("inline review comment", r.notes)


if __name__ == "__main__":
    unittest.main()
