"""GhForge tests — fully offline: `_gh` is stubbed, subprocess is mocked.

The real adapter must not be a blind spot: Stage 1 wires these exact command
shapes to a live repo, so argument construction and response parsing are
pinned here (commet lesson: the runner is tested software — stub the CLI).
"""
import json
import unittest
from unittest import mock

from factory.runner.forge import ForgeIntegrationError, GhForge, classify_ci_checks


class RecordingGhForge(GhForge):
    """GhForge with `_gh` replaced: records calls, replays scripted stdout."""

    def __init__(self, repo: str = "owner/repo", script: dict | None = None) -> None:
        self.repo = repo
        self.calls: list[tuple[tuple, str | None]] = []
        self.script = script or {}

    def _gh(self, *args: str, stdin: str | None = None) -> str:
        self.calls.append((args, stdin))
        words = [str(a) for a in args]
        for key in (" ".join(words[:2]), words[0]):  # two-word command, then single word
            if key in self.script:
                return self.script[key]
        raise AssertionError(f"unexpected gh call: {args}")


class GhForgePresenceTests(unittest.TestCase):
    def test_init_requires_gh_binary(self) -> None:
        with mock.patch("factory.runner.forge.shutil.which", return_value=None):
            with self.assertRaises(ForgeIntegrationError):
                GhForge("owner/repo")

    def test_review_for_parses_qodo_review(self) -> None:
        forge = RecordingGhForge(script={
            "pr view": json.dumps([]),
            "api repos/owner/repo/pulls/42/reviews": json.dumps([
                {"user": {"login": "qodo-ai[bot]"}, "state": "COMMENTED",
                 "body": "#### 1. [High] [Bug] Something wrong\nfile: `x.py`, line 1\n",
                 "commit_id": "sha-1"},
            ]),
            "api repos/owner/repo/pulls/42/comments": json.dumps([]),
            "api repos/owner/repo/issues/42/comments": json.dumps([]),
        })
        r = forge.review_for(42, "sha-1")
        assert r is not None
        self.assertEqual(r.status, "completed")
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0].severity, "High")

    def test_review_for_unparseable_payload_fails_loud(self) -> None:
        forge = RecordingGhForge(script={
            "api repos/owner/repo/pulls/42/reviews": "not json",
        })
        r = forge.review_for(42, "sha-1")
        assert r is not None
        self.assertEqual(r.status, "failed")  # never silently clean


class GhForgeCommandTests(unittest.TestCase):
    def test_list_ready_tickets_parses_rows(self) -> None:
        forge = RecordingGhForge(script={"issue list": json.dumps([
            {"number": 7, "title": "Digest ordering", "body": "## What/Why\nx",
             "author": {"login": "owner"},
             "labels": [{"name": "ready-for-agent"}], "state": "OPEN"},
        ])})
        tickets = forge.list_ready_tickets()
        self.assertEqual(len(tickets), 1)
        t = tickets[0]
        self.assertEqual((t.number, t.author, t.labels), (7, "owner", ["ready-for-agent"]))
        args, _ = forge.calls[0]
        self.assertIn("--label", args)
        self.assertIn("ready-for-agent", args)
        self.assertIn("--state", args)

    def test_list_ready_tickets_empty(self) -> None:
        forge = RecordingGhForge(script={"issue list": ""})
        self.assertEqual(forge.list_ready_tickets(), [])

    def test_set_labels_builds_add_and_remove(self) -> None:
        forge = RecordingGhForge(script={"issue edit": ""})
        forge.set_labels(7, add=["agent-working"], remove=["ready-for-agent"])
        args, _ = forge.calls[0]
        self.assertIn("--add-label", args)
        self.assertIn("agent-working", args)
        self.assertIn("--remove-label", args)
        self.assertIn("ready-for-agent", args)

    def test_comment_passes_body_via_stdin(self) -> None:
        forge = RecordingGhForge(script={"issue comment": ""})
        forge.comment(7, "hello 🏭 — Bearer SECRET must never appear raw here")
        args, stdin = forge.calls[0]
        self.assertIn("--body-file", args)
        self.assertEqual(args[-1], "-")
        self.assertIsNotNone(stdin)
        self.assertIn("hello", stdin)

    def test_create_pr_parses_number_from_url(self) -> None:
        forge = RecordingGhForge(script={"pr create": "https://github.com/owner/repo/pull/42\n"})
        pr = forge.create_pr("agent/issue-7-x", "Title", "Body", "sha-9")
        self.assertEqual(pr.number, 42)
        self.assertEqual(pr.head_sha, "sha-9")

    def test_head_sha_strips_output(self) -> None:
        forge = RecordingGhForge(script={"api repos/owner/repo/commits/main": "  abc1234\n"})
        self.assertEqual(forge.head_sha("main"), "abc1234")

    def test_ci_status_mapping(self) -> None:
        cases = [
            (json.dumps([{"conclusion": "SUCCESS"}, {"conclusion": "SKIPPED"}]), "green"),
            (json.dumps([{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}]), "red"),
            (json.dumps([{"conclusion": "ERROR"}]), "red"),
            (json.dumps([{"conclusion": "TIMED_OUT"}]), "red"),
            (json.dumps([{"conclusion": "CANCELLED"}]), "red"),
            (json.dumps([{"conclusion": "WOBBLE"}]), "pending"),
            (json.dumps([{"conclusion": None, "state": "IN_PROGRESS"}]), "pending"),
            (json.dumps([{"conclusion": "SUCCESS"}, {"state": "QUEUED"}]), "pending"),
            ("[]", "pending"),
            ("", "pending"),
            ("not json", "pending"),
        ]
        for rollup, expected in cases:
            forge = RecordingGhForge(script={"pr view": rollup})
            self.assertEqual(forge.ci_status(42), expected, msg=f"rollup={rollup!r}")


class ReviewEndpointTests(unittest.TestCase):
    """`review_for` reads both endpoints: a body-only read is the F4 blind spot."""

    def _forge(self, reviews, comments, issue_comments=None):
        return RecordingGhForge(script={
            "api repos/owner/repo/pulls/42/reviews": json.dumps(reviews),
            "api repos/owner/repo/pulls/42/comments": json.dumps(comments),
            "api repos/owner/repo/issues/42/comments": json.dumps(issue_comments or []),
        })

    def test_inline_findings_reach_the_review(self) -> None:
        forge = self._forge(
            [{"user": {"login": "qodo-ai[bot]"}, "state": "COMMENTED",
              "body": "Summary only.", "commit_id": "sha-1"}],
            [{"user": {"login": "qodo-ai[bot]"}, "commit_id": "sha-1",
              "path": "pulse/digest.py", "line": 9,
              "body": "**High** · Bug · empties crash the digest"}],
        )
        r = forge.review_for(42, "sha-1")
        assert r is not None
        self.assertEqual(r.status, "completed")
        self.assertEqual([f.severity for f in r.findings], ["High"])

    def test_unreadable_comment_endpoint_fails_loud(self) -> None:
        forge = RecordingGhForge(script={
            "api repos/owner/repo/pulls/42/reviews": json.dumps(
                [{"user": {"login": "qodo-ai[bot]"}, "state": "COMMENTED",
                  "body": "LGTM", "commit_id": "sha-1"}]),
            "api repos/owner/repo/pulls/42/comments": "not json",
            "api repos/owner/repo/issues/42/comments": "[]",
        })
        r = forge.review_for(42, "sha-1")
        assert r is not None
        self.assertEqual(r.status, "failed")  # cannot verify inline findings

    def test_all_three_payloads_are_requested(self) -> None:
        forge = self._forge([], [])
        forge.review_for(42, "sha-1")
        requested = [" ".join(str(a) for a in args) for args, _ in forge.calls]
        self.assertTrue(any(c.endswith("/pulls/42/reviews") for c in requested))
        self.assertTrue(any(c.endswith("/pulls/42/comments") for c in requested))
        self.assertTrue(any(c.endswith("/issues/42/comments") for c in requested),
                        "issue comments are where Codex and CodeRabbit publish")

    def test_codex_issue_comment_yields_a_verdict(self) -> None:
        body = ('<!-- codex-review-state:v1 {"code_review":{"commit_sha":"sha-1",'
                '"has_any_findings":false,"has_unresolved_findings":false,'
                '"status":"completed"},"security_review":{}} -->')
        forge = self._forge([], [], [{"user": {"login": "chatgpt-codex-connector[bot]"},
                                      "body": body}])
        r = forge.review_for(42, "sha-1")
        assert r is not None
        self.assertEqual(r.status, "completed")


class CiClassificationTests(unittest.TestCase):
    """F8: an unknown or aborted conclusion must never read as green."""

    def test_aborted_and_blocked_conclusions_are_red(self) -> None:
        for conclusion in ("CANCELLED", "TIMED_OUT", "ACTION_REQUIRED",
                           "STARTUP_FAILURE", "FAILURE", "ERROR"):
            self.assertEqual(classify_ci_checks([{"conclusion": conclusion}]), "red",
                             msg=conclusion)

    def test_success_family_is_green(self) -> None:
        for conclusion in ("SUCCESS", "NEUTRAL", "SKIPPED"):
            self.assertEqual(classify_ci_checks([{"conclusion": conclusion}]), "green",
                             msg=conclusion)

    def test_running_checks_are_pending(self) -> None:
        for state in ("IN_PROGRESS", "QUEUED", "PENDING", "WAITING", "STALE"):
            self.assertEqual(classify_ci_checks([{"state": state}]), "pending", msg=state)

    def test_unreported_is_pending_not_green(self) -> None:
        self.assertEqual(classify_ci_checks([]), "pending")

    def test_unknown_conclusion_is_pending(self) -> None:
        self.assertEqual(classify_ci_checks([{"conclusion": "WOBBLE"}]), "pending")

    def test_red_wins_over_green_and_pending_wins_over_green(self) -> None:
        self.assertEqual(classify_ci_checks(
            [{"conclusion": "SUCCESS"}, {"conclusion": "CANCELLED"}]), "red")
        self.assertEqual(classify_ci_checks(
            [{"conclusion": "SUCCESS"}, {"state": "IN_PROGRESS"}]), "pending")


class GhTransportTests(unittest.TestCase):
    """Tests the real `_gh` transport (subprocess mocked, gh presence faked)."""

    def _real_forge(self) -> GhForge:
        with mock.patch("factory.runner.forge.shutil.which", return_value="/usr/bin/gh"):
            return GhForge("owner/repo")

    def test_gh_failure_raises_with_stderr(self) -> None:
        forge = self._real_forge()
        proc = mock.Mock(returncode=1, stdout="", stderr="gh: some failure")
        with mock.patch("factory.runner.forge.subprocess.run", return_value=proc):
            with self.assertRaises(RuntimeError) as ctx:
                forge._gh("issue", "list")
        self.assertIn("some failure", str(ctx.exception))

    def test_gh_success_returns_stdout_and_passes_stdin(self) -> None:
        forge = self._real_forge()
        proc = mock.Mock(returncode=0, stdout="ok\n", stderr="")
        with mock.patch("factory.runner.forge.subprocess.run", return_value=proc) as run:
            out = forge._gh("issue", "comment", "7", "--body-file", "-", stdin="body text")
        self.assertEqual(out, "ok\n")
        self.assertEqual(run.call_args.kwargs["input"], "body text")


if __name__ == "__main__":
    unittest.main()
