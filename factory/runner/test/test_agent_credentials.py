"""Agent credential boundary — the child process must not inherit authority.

The deny list stops the *listed* command shapes; it cannot stop `bash -c "gh pr
merge 12"`, `xargs`, or `python -c`. What closes that gap is the agent simply not
having the credential, so these tests pin the environment and worktree-config
contracts that make "the agent cannot push or merge" structural.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from factory.runner.agent import (
    CREDENTIAL_ENV_KEYS,
    ClaudeAgent,
    build_agent_env,
    git_credentials_withheld,
)

DIRTY_ENV = {
    "PATH": "/usr/bin",
    "HOME": "/home/agent",
    "LANG": "C.UTF-8",
    "ANTHROPIC_API_KEY": "sk-ant-model-key",
    "CLAUDE_CODE_OAUTH_TOKEN": "oauth-model-key",
    "GH_TOKEN": "ghp_forge_token",
    "GITHUB_TOKEN": "ghp_forge_token_2",
    "GITHUB_REPOSITORY": "owner/repo",
    "PULSE_API_TOKEN": "pulse-secret",
    "PULSE_MONITOR_TOKEN": "pulse-monitor-secret",
    "AWS_SECRET_ACCESS_KEY": "aws-secret",
    "AWS_SESSION_TOKEN": "aws-session",
    "VERCEL_TOKEN": "vercel-token",
    "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/sa.json",
    "SSH_AUTH_SOCK": "/tmp/ssh-agent.sock",
}


class AgentEnvironmentTests(unittest.TestCase):
    def test_forge_credentials_are_removed(self) -> None:
        env = build_agent_env(dict(DIRTY_ENV))
        for leaked in ("GH_TOKEN", "GITHUB_TOKEN", "PULSE_API_TOKEN",
                       "PULSE_MONITOR_TOKEN", "AWS_SECRET_ACCESS_KEY",
                       "AWS_SESSION_TOKEN", "VERCEL_TOKEN",
                       "GOOGLE_APPLICATION_CREDENTIALS", "SSH_AUTH_SOCK"):
            self.assertNotIn(leaked, env, f"{leaked} reached the agent process")

    def test_model_key_and_basics_survive(self) -> None:
        env = build_agent_env(dict(DIRTY_ENV))
        self.assertEqual(env["ANTHROPIC_API_KEY"], "sk-ant-model-key")
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "oauth-model-key")
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["HOME"], "/home/agent")
        self.assertEqual(env["LANG"], "C.UTF-8")

    def test_no_declared_credential_survives_by_construction(self) -> None:
        # A key added to the deny set can never leak through this function.
        env = build_agent_env(dict(DIRTY_ENV))
        self.assertFalse(set(env) & CREDENTIAL_ENV_KEYS)

    def test_nothing_else_is_dropped(self) -> None:
        env = build_agent_env({"PATH": "/bin", "TERM": "xterm", "EDITOR": "vi"})
        self.assertEqual(env, {"PATH": "/bin", "TERM": "xterm", "EDITOR": "vi"})

    def test_reads_os_environ_by_default(self) -> None:
        with mock.patch.dict(os.environ, {"GH_TOKEN": "ghp_x"}, clear=False):
            self.assertNotIn("GH_TOKEN", build_agent_env())


class ClaudeAgentWiringTests(unittest.TestCase):
    def _capture_runs(self, **agent_kwargs):
        calls: list[dict] = []

        def fake_run(cmd, **kwargs):
            calls.append({"cmd": cmd, **kwargs})
            return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="boom")

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        agent = ClaudeAgent(workdir=tmp, **agent_kwargs)
        with mock.patch.dict(os.environ, {"GH_TOKEN": "ghp_x",
                                          "ANTHROPIC_API_KEY": "sk-ant-k"}, clear=False), \
                mock.patch("factory.runner.agent.subprocess.run", side_effect=fake_run):
            agent.implement("body", 7, "ctx")
        claude_calls = [c for c in calls if c["cmd"] and c["cmd"][0] == "claude"]
        self.assertEqual(len(claude_calls), 1, "expected exactly one agent invocation")
        return claude_calls[0]

    def test_agent_subprocess_gets_a_scrubbed_environment(self) -> None:
        call = self._capture_runs()
        self.assertIsNotNone(call.get("env"), "the agent must not inherit the parent env")
        self.assertNotIn("GH_TOKEN", call["env"])
        self.assertEqual(call["env"]["ANTHROPIC_API_KEY"], "sk-ant-k")

    def test_scrubbing_can_be_disabled_explicitly(self) -> None:
        call = self._capture_runs(scrub_credentials=False)
        self.assertIsNone(call.get("env"))


@unittest.skipUnless(shutil.which("git"), "git required to exercise worktree config")
class GitCredentialWithholdTests(unittest.TestCase):
    HEADER_KEY = "http.https://github.com/.extraheader"
    HEADER_VALUE = "AUTHORIZATION: basic Zm9vYmFy"

    def _repo_with_credentials(self) -> str:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        subprocess.run(["git", "init", "-q", tmp], check=True)
        subprocess.run(["git", "-C", tmp, "config", "--local",
                        self.HEADER_KEY, self.HEADER_VALUE], check=True)
        return tmp

    def _header(self, repo: str) -> str | None:
        proc = subprocess.run(["git", "-C", repo, "config", "--local", "--get-all",
                               self.HEADER_KEY], capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def test_checkout_token_is_hidden_during_the_run_and_restored(self) -> None:
        repo = self._repo_with_credentials()
        self.assertEqual(self._header(repo), self.HEADER_VALUE)
        with git_credentials_withheld(repo):
            self.assertIsNone(self._header(repo), "agent could still push with .git/config")
        self.assertEqual(self._header(repo), self.HEADER_VALUE, "runner lost its push path")

    def test_disabled_is_a_noop(self) -> None:
        repo = self._repo_with_credentials()
        with git_credentials_withheld(repo, enabled=False):
            self.assertEqual(self._header(repo), self.HEADER_VALUE)

    def test_missing_repo_does_not_block_the_run(self) -> None:
        with git_credentials_withheld("/nonexistent/repo/path"):
            pass  # best-effort: a git-config quirk must never wedge a run


if __name__ == "__main__":
    unittest.main()
