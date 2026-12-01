"""GhForge tests — fully offline: `_gh` is stubbed, subprocess is mocked.

The real adapter must not be a blind spot: Stage 1 wires these exact command
shapes to a live repo, so argument construction and response parsing are
pinned here (commet lesson: the runner is tested software — stub the CLI).
"""
import json
import unittest
from unittest import mock

from factory.runner.forge import ForgeIntegrationError, GhForge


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
        forge = RecordingGhForge(script={"api": json.dumps([
            {"user": {"login": "qodo-ai[bot]"}, "state": "COMMENTED",
             "body": "#### 1. [High] [Bug] Something wrong\nfile: `x.py`, line 1\n",
             "commit_id": "sha-1"},
        ])})
        r = forge.review_for(42, "sha-1")
        assert r is not None
        self.assertEqual(r.status, "completed")
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0].severity, "High")

    def test_review_for_unparseable_payload_fails_loud(self) -> None:
        forge = RecordingGhForge(script={"api": "not json"})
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
            (json.dumps([{"conclusion": None, "state": "IN_PROGRESS"}]), "pending"),
            (json.dumps([{"conclusion": "SUCCESS"}, {"state": "QUEUED"}]), "pending"),
            ("[]", "pending"),
            ("", "pending"),
            ("not json", "pending"),
        ]
        for rollup, expected in cases:
            forge = RecordingGhForge(script={"pr view": rollup})
            self.assertEqual(forge.ci_status(42), expected, msg=f"rollup={rollup!r}")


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
