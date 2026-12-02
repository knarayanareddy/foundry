"""Agent routing + sandbox-tier tests (R-010 amendment, R-020, R-023 — G1b/c/d).

Offline, stdlib only. The blocking path runs against a patched
`subprocess.run` (no CLI needed); the streaming path uses the injected
`popen` already exercised in test_loopdetect.py. What is pinned here:
stage->model resolution, the at-most-once fallback, usage stamping, the
sandbox wrappers, construction-time validation, and the MCP flag.
"""
import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from factory.runner.agent import ClaudeAgent
from factory.runner.models import ModelRoutes
from factory.runner.policy import Decision
from factory.runner.sandbox import SandboxError


def _routes(spec):
    return ModelRoutes({stage: dict(entry) for stage, entry in spec.items()})


class _RunResult:
    """Stands in for subprocess.CompletedProcess."""

    def __init__(self, returncode=0, stderr=""):
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = ""


class ConstructionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_sandbox_vocabulary_is_closed(self) -> None:
        with self.assertRaises(ValueError):
            ClaudeAgent(workdir=self.tmp, sandbox="vm")

    def test_docker_requires_scrubbing_and_an_image(self) -> None:
        with self.assertRaises(SandboxError):
            ClaudeAgent(workdir=self.tmp, sandbox="docker",
                        sandbox_image="img", scrub_credentials=False)
        with self.assertRaises(SandboxError):
            ClaudeAgent(workdir=self.tmp, sandbox="docker")  # no image
        # the happy construction is accepted (nothing is booted here)
        ClaudeAgent(workdir=self.tmp, sandbox="docker", sandbox_image="img")

    def test_limits_are_validated_at_construction(self) -> None:
        with self.assertRaises(SandboxError):
            ClaudeAgent(workdir=self.tmp, sandbox_limits={"nope": 1})
        agent = ClaudeAgent(workdir=self.tmp,
                            sandbox_limits={"cpu_sec": 5})
        self.assertEqual(agent.sandbox_limits, {"cpu_sec": 5})

    def test_main_wiring_kwargs_are_all_accepted(self) -> None:
        # exactly the kwargs runner.main() passes when a profile enables the
        # G1 features — never exercised elsewhere, pinned here
        agent = ClaudeAgent(
            workdir=self.tmp, model=None, disallowed_tools=None,
            timeout_sec=1800, scrub_credentials=True, stream=False,
            popen=None, loop_max_identical=3, loop_max_calls=None,
            model_router=_routes({"build": {"model": "m"}}),
            sandbox="worktree", sandbox_image=None, sandbox_mem="2g",
            sandbox_cpus="2", sandbox_limits=None, tool_policy=None,
            mcp_config_path=None)
        self.assertEqual(agent._stage, "")


class ResolveModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_no_router_keeps_the_cli_default(self) -> None:
        agent = ClaudeAgent(workdir=self.tmp, model="explicit-model")
        self.assertEqual(agent._resolve_model(), "explicit-model")

    def test_router_resolves_per_stage(self) -> None:
        router = _routes({"wisdom": {"model": "opus", "fallback": "sonnet"},
                          "build": {"model": "sonnet"}})
        agent = ClaudeAgent(workdir=self.tmp, model="explicit",
                            model_router=router)
        agent._stage = "wisdom"
        self.assertEqual(agent._resolve_model(), "opus")
        agent._stage = "build"
        self.assertEqual(agent._resolve_model(), "sonnet")
        agent._stage = "fix_round"  # unrouted -> the explicit model
        self.assertEqual(agent._resolve_model(), "explicit")

    def test_wrap_cmd_applies_the_declared_tier(self) -> None:
        base = ["claude", "-p", "hi"]
        plain = ClaudeAgent(workdir=self.tmp)
        self.assertEqual(plain._wrap_cmd(base), base)
        limited = ClaudeAgent(workdir=self.tmp, sandbox_limits={"cpu_sec": 5})
        wrapped = limited._wrap_cmd(base)
        self.assertEqual(wrapped[0], "sh")
        self.assertIn("ulimit -t 5", wrapped[2])
        docker = ClaudeAgent(workdir=self.tmp, sandbox="docker",
                             sandbox_image="img:tag")
        cmd = docker._wrap_cmd(base)
        self.assertEqual(cmd[0], "docker")
        self.assertIn("--network=none", cmd)
        self.assertIn("img:tag", cmd)


class BlockingRunTests(unittest.TestCase):
    """The blocking path: routing in the command, one fallback, stamping."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        contract = os.path.join(self.tmp, "factory", ".run")
        os.makedirs(contract, exist_ok=True)
        with open(os.path.join(contract, "result.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"committed": True, "changed_files": ["a.py"],
                       "usage": {"input_tokens": 100, "output_tokens": 50,
                                 "cost_usd": 0.01}}, fh)

    def _run(self, agent, results):
        import subprocess as real_subprocess
        real_run = real_subprocess.run
        calls = []

        def fake_run(cmd, **kwargs):
            if not (isinstance(cmd, list) and cmd and cmd[0] == "claude"):
                # credential-withholding git calls run for real
                return real_run(cmd, **kwargs)
            calls.append(cmd)
            return results[min(len(calls) - 1, len(results) - 1)]

        with mock.patch("factory.runner.agent.subprocess.run", fake_run):
            out = agent.implement("body", 7, "ctx")
        return out, calls

    def test_routed_model_reaches_the_command(self) -> None:
        router = _routes({"build": {"model": "sonnet-x"}})
        agent = ClaudeAgent(workdir=self.tmp, model="explicit",
                            model_router=router)
        out, calls = self._run(agent, [_RunResult(0)])
        self.assertTrue(out.committed)
        cmd = calls[0]
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet-x")
        self.assertEqual(out.usage.get("model"), "sonnet-x")

    def test_reported_model_wins_over_the_routed_stamp(self) -> None:
        with open(os.path.join(self.tmp, "factory", ".run", "result.json"),
                  "w", encoding="utf-8") as fh:
            json.dump({"committed": True,
                       "usage": {"model": "reported-by-cli"}}, fh)
        router = _routes({"build": {"model": "sonnet-x"}})
        agent = ClaudeAgent(workdir=self.tmp, model_router=router)
        out, _ = self._run(agent, [_RunResult(0)])
        self.assertEqual(out.usage.get("model"), "reported-by-cli")

    def test_fallback_fires_at_most_once_then_fails_loud(self) -> None:
        router = _routes({"build": {"model": "primary", "fallback": "backup"}})
        agent = ClaudeAgent(workdir=self.tmp, model_router=router)
        out, calls = self._run(agent, [_RunResult(1, "boom"),
                                       _RunResult(2, "still broken")])
        self.assertFalse(out.committed)
        self.assertEqual(len(calls), 2, "exactly one fallback attempt")
        models = [c[c.index("--model") + 1] for c in calls]
        self.assertEqual(models, ["primary", "backup"])
        self.assertIn("primary", out.notes)
        self.assertIn("fallback", out.notes)

    def test_fallback_success_is_attributed_to_the_fallback(self) -> None:
        router = _routes({"build": {"model": "primary", "fallback": "backup"}})
        agent = ClaudeAgent(workdir=self.tmp, model_router=router)
        out, calls = self._run(agent, [_RunResult(1, "boom"), _RunResult(0)])
        self.assertTrue(out.committed)
        self.assertEqual(len(calls), 2)
        self.assertEqual(out.usage.get("model"), "backup")
        self.assertIn("primary", out.notes)  # the failed attempt is recorded

    def test_without_a_fallback_the_failure_names_the_routed_model(self) -> None:
        router = _routes({"build": {"model": "primary"}})
        agent = ClaudeAgent(workdir=self.tmp, model_router=router)
        out, calls = self._run(agent, [_RunResult(1, "boom")])
        self.assertFalse(out.committed)
        self.assertEqual(len(calls), 1)
        self.assertIn("primary", out.notes)

    def test_mcp_config_reaches_the_command(self) -> None:
        agent = ClaudeAgent(workdir=self.tmp, mcp_config_path="/etc/mcp.json")
        out, calls = self._run(agent, [_RunResult(0)])
        cmd = calls[0]
        self.assertEqual(cmd[cmd.index("--mcp-config") + 1], "/etc/mcp.json")
        self.assertTrue(out.committed)


class ToolPolicyStreamTests(unittest.TestCase):
    """The G1d PEP hook on the streaming path: observe-and-abort."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _policy(self, denied_tool):
        seen = []

        def evaluate(action, context):
            seen.append((action, context))
            if context.get("tool_name") == denied_tool:
                return Decision(effect="deny", reasons=("git push is forbidden",),
                                matched=("no-push",))
            return Decision(effect="allow", matched=("baseline",))

        return types.SimpleNamespace(evaluate=evaluate), seen

    def test_denied_tool_call_aborts_the_stream(self) -> None:
        import io
        lines = [json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}),
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Bash",
                 "input": {"command": "git push"}}]}})]

        class FakeProc:
            def __init__(self):
                self.stdout = iter(lines)
                self.stderr = io.StringIO("")
                self.killed = False

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.killed = True

        proc = FakeProc()
        policy, seen = self._policy("Bash")  # deny everything observed
        agent = ClaudeAgent(
            workdir=self.tmp, stream=True,
            popen=lambda cmd, **kw: proc, tool_policy=policy)
        result = agent.implement("body", 7, "ctx")
        self.assertFalse(result.committed)
        self.assertIn("tool policy denied", result.notes)
        self.assertIn("git push is forbidden", result.notes)
        self.assertTrue(proc.killed)
        actions = {a for a, _ in seen}
        self.assertEqual(actions, {"tool_call"})
        self.assertEqual(seen[0][1]["tool_name"], "Bash")
        self.assertIn("tool_args", seen[0][1])


if __name__ == "__main__":
    unittest.main()
