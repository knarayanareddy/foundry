"""Review adapters — fixtures captured from the live repo (PRs #1/#5, 2026-12-01).

These are not invented shapes: the Codex state block and the CodeRabbit skip
notice below are verbatim (trimmed) from knarayanareddy/foundry. They matter
because the repo's actual reviewer is not Qodo, and its evidence is not in
`/pulls/{n}/reviews` at all — reading only that endpoint finds nothing and a run
escalates forever.
"""
import unittest

from factory.runner.reviews import (
    parse_codex_state,
    review_for_head,
    reviewer_name,
)

HEAD = "01f7914158c1f26d714cd7348418530c25a5af79"

CODEX_RUNNING = """<!-- codex-pull-request-review-summary -->
<!-- codex-review-state:v1 {"code_review":{"commit_sha":"01f7914158c1f26d714cd7348418530c25a5af79","has_any_findings":null,"has_unresolved_findings":null,"status":"running"},"security_review":{"commit_sha":null,"has_any_findings":null,"has_unresolved_findings":null,"status":null}} -->

<details>
<summary><strong>Codex Review Summary</strong>: 🔄 Running</summary>
</details>
"""


def _flag(value):
    """JSON literal for a tri-state flag (None -> null)."""
    return "null" if value is None else str(bool(value)).lower()


def codex_state(status="completed", any_findings=False, unresolved=False, sha=HEAD):
    return (f'<!-- codex-review-state:v1 {{"code_review":{{"commit_sha":"{sha}",'
            f'"has_any_findings":{_flag(any_findings)},'
            f'"has_unresolved_findings":{_flag(unresolved)},'
            f'"status":"{status}"}},"security_review":{{}}}} -->')


CODERABBIT_SKIP = """<!-- coderabbit-ai-generated:v1 -->

<!-- This is an auto-generated comment: skip review by coderabbit.ai -->

> [!IMPORTANT]
> - [ ] Trigger review
>
> This repository does not receive automatic reviews because it has fewer than 10 stars.

<!-- end of auto-generated comment: skip review by coderabbit.ai -->
"""


def comment(login, body):
    return {"user": {"login": login}, "body": body}


class ReviewerDetectionTests(unittest.TestCase):
    def test_known_bots(self) -> None:
        self.assertEqual(reviewer_name("qodo-ai[bot]"), "qodo")
        self.assertEqual(reviewer_name("chatgpt-codex-connector[bot]"), "codex")
        self.assertEqual(reviewer_name("coderabbitai[bot]"), "coderabbit")
        self.assertEqual(reviewer_name("devin-ai-integration[bot]"), "devin")

    def test_humans_are_not_bots(self) -> None:
        for login in ("knarayanareddy", "octocat", ""):
            self.assertIsNone(reviewer_name(login), msg=login)


class CodexAdapterTests(unittest.TestCase):
    def test_state_block_is_parsed(self) -> None:
        state = parse_codex_state(CODEX_RUNNING)
        self.assertIsNotNone(state)
        self.assertEqual(state["code_review"]["status"], "running")
        self.assertEqual(state["code_review"]["commit_sha"], HEAD)

    def test_missing_or_broken_block_is_none(self) -> None:
        self.assertIsNone(parse_codex_state("just prose"))
        self.assertIsNone(parse_codex_state("<!-- codex-review-state:v1 {not json} -->"))

    def test_running_is_pending(self) -> None:
        review = review_for_head([], [], [comment("chatgpt-codex-connector[bot]", CODEX_RUNNING)], HEAD)
        self.assertIsNotNone(review)
        self.assertEqual(review.status, "pending")

    def test_completed_clean_is_completed(self) -> None:
        review = review_for_head([], [], [comment("chatgpt-codex-connector[bot]", codex_state())], HEAD)
        self.assertEqual(review.status, "completed")
        self.assertEqual(review.findings, [])

    def test_completed_with_findings_fails_loud(self) -> None:
        # We know there are findings but cannot enumerate them: escalate, never clean.
        review = review_for_head(
            [], [], [comment("chatgpt-codex-connector[bot]",
                             codex_state(any_findings=True, unresolved=True))], HEAD)
        self.assertEqual(review.status, "failed")
        self.assertIn("cannot enumerate", review.notes)

    def test_completed_without_flags_fails_loud(self) -> None:
        review = review_for_head(
            [], [], [comment("chatgpt-codex-connector[bot]",
                             codex_state(any_findings=None, unresolved=None))], HEAD)
        self.assertEqual(review.status, "failed")

    def test_state_for_an_older_head_is_ignored(self) -> None:
        stale = comment("chatgpt-codex-connector[bot]", codex_state(sha="0" * 40))
        self.assertIsNone(review_for_head([], [], [stale], HEAD))

    def test_newest_state_wins(self) -> None:
        comments = [
            comment("chatgpt-codex-connector[bot]", codex_state(status="running")),
            comment("chatgpt-codex-connector[bot]", codex_state()),
        ]
        self.assertEqual(review_for_head([], [], comments, HEAD).status, "completed")


class CodeRabbitAdapterTests(unittest.TestCase):
    def test_skip_notice_is_skipped_never_clean(self) -> None:
        review = review_for_head([], [], [comment("coderabbitai[bot]", CODERABBIT_SKIP)], HEAD)
        self.assertIsNotNone(review)
        self.assertEqual(review.status, "skipped")
        self.assertNotEqual(review.status, "completed")
        self.assertIn("not a pass", review.notes)

    def test_unparseable_review_body_fails_loud(self) -> None:
        review = review_for_head([], [], [comment("coderabbitai[bot]", "### Some review\nlooks fine")], HEAD)
        self.assertEqual(review.status, "failed")


class PriorityTests(unittest.TestCase):
    def test_qodo_taketh_priority_over_codex(self) -> None:
        reviews = [{"user": {"login": "qodo-ai[bot]"}, "state": "COMMENTED",
                    "body": "#### 1. [High] [Bug] real problem", "commit_id": HEAD}]
        review = review_for_head(reviews, [], [comment("chatgpt-codex-connector[bot]", codex_state())], HEAD)
        self.assertEqual(review.status, "completed")
        self.assertEqual(len(review.findings), 1)  # Qodo's finding, not Codex's silence

    def test_nothing_anywhere_is_none(self) -> None:
        self.assertIsNone(review_for_head([], [], [], HEAD))
        self.assertIsNone(review_for_head([], [], [comment("octocat", "hi")], HEAD))

    def test_devin_alone_contributes_no_verdict(self) -> None:
        # Devin publishes a check run only; there is nothing to read, so no verdict.
        self.assertIsNone(review_for_head([], [], [comment("devin-ai-integration[bot]", "Review passed")], HEAD))


if __name__ == "__main__":
    unittest.main()
