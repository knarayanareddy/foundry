"""Loop-detection tests (R-017) — detector, stream parser, streaming agent.

Offline, stdlib only. The streaming path is exercised with an injected `popen`
(no CLI needed); the permissive parser is exercised with fixture lines, so a
schema drift degrades detection to not-detecting — these tests pin that it
never false-aborts and never deadlocks a clean run.
"""
import io
import json
import os
import shutil
import tempfile
import unittest

from factory.runner.agent import ClaudeAgent
from factory.runner.loopdetect import (
    LoopDetector,
    guard_stream,
    tool_uses_from_event,
)


def tool_line(name: str, arguments: dict) -> str:
    return json.dumps({"type": "assistant",
                       "message": {"content": [
                           {"type": "tool_use", "name": name, "input": arguments}]}})


class DetectorTests(unittest.TestCase):
    def test_identical_calls_stick_at_the_threshold(self) -> None:
        d = LoopDetector(max_identical=3)
        self.assertFalse(d.observe("git_list_files", {"path": "src"}).stuck)
        self.assertFalse(d.observe("git_list_files", {"path": "src"}).stuck)
        verdict = d.observe("git_list_files", {"path": "src"})
        self.assertTrue(verdict.stuck)
        self.assertIn("STUCK", verdict.reason)
        self.assertIn("3 times", verdict.reason)

    def test_varied_arguments_never_stick(self) -> None:
        d = LoopDetector(max_identical=3)
        for i in range(10):
            v = d.observe("read_file", {"path": f"src/file{i}.py"})
            self.assertFalse(v.stuck)
        self.assertEqual(d.calls, 10)

    def test_argument_key_order_does_not_matter(self) -> None:
        d = LoopDetector(max_identical=2)
        d.observe("t", {"a": 1, "b": 2})
        v = d.observe("t", {"b": 2, "a": 1})  # same call, different order
        self.assertTrue(v.stuck)

    def test_total_cap_catches_variety_loops(self) -> None:
        d = LoopDetector(max_identical=99, max_calls=5)
        for i in range(4):
            self.assertFalse(d.observe("t", {"i": i}).stuck)
        verdict = d.observe("t", {"i": 4})
        self.assertTrue(verdict.stuck)
        self.assertIn("cap", verdict.reason)

    def test_unserializable_arguments_do_not_crash(self) -> None:
        d = LoopDetector(max_identical=2)
        class Odd:
            def __repr__(self): return "<odd>"
        self.assertFalse(d.observe("t", {"x": Odd()}).stuck)
        self.assertTrue(d.observe("t", {"x": Odd()}).stuck)  # repr is stable

    def test_invalid_configuration_fails_loudly(self) -> None:
        with self.assertRaises(ValueError):
            LoopDetector(max_identical=1)
        with self.assertRaises(ValueError):
            LoopDetector(max_calls=0)

    def test_summary_profiles_repeats(self) -> None:
        d = LoopDetector(max_identical=99)
        d.observe("git_list_files", {"p": 1})
        d.observe("git_list_files", {"p": 1})
        d.observe("read_file", {"p": 2})
        summary = d.summary()
        self.assertIn("3 tool call(s)", summary)
        self.assertIn("git_list_files×2", summary)


class StreamParserTests(unittest.TestCase):
    def test_assistant_content_shape_is_parsed(self) -> None:
        event = json.loads(tool_line("Bash", {"command": "ls"}))
        self.assertEqual(tool_uses_from_event(event), [("Bash", {"command": "ls"})])

    def test_top_level_tool_use_shape_is_parsed(self) -> None:
        event = {"type": "tool_use", "name": "read_file", "input": {"path": "x"}}
        self.assertEqual(tool_uses_from_event(event), [("read_file", {"path": "x"})])

    def test_unknown_shapes_yield_nothing(self) -> None:
        for event in ({"type": "result", "subtype": "success"},
                      {"type": "assistant", "message": {"content": "text"}},
                      "a string", 42, None, {}):
            self.assertEqual(tool_uses_from_event(event), [])

    def test_guard_stream_stops_at_the_first_stuck(self) -> None:
        d = LoopDetector(max_identical=2)
        lines = [tool_line("t", {"a": 1}), tool_line("t", {"a": 1}),
                 tool_line("t", {"a": 1})]  # third is stuck
        stuck, reason, calls = guard_stream(lines, d)
        self.assertTrue(stuck)
        self.assertIn("STUCK", reason)
        self.assertEqual(calls, 2)  # stopped at the stuck call, consumed 2

    def test_guard_stream_skips_garbage_and_heartbeats(self) -> None:
        d = LoopDetector(max_identical=2)
        lines = ["", "   ", "not json at all", "{broken",
                 tool_line("t", {"a": 1}), "", tool_line("t", {"a": 1})]
        stuck, reason, calls = guard_stream(lines, d)
        self.assertTrue(stuck)
        self.assertEqual(calls, 2)

    def test_clean_stream_passes_through(self) -> None:
        d = LoopDetector(max_identical=3)
        lines = [tool_line("t", {"a": i}) for i in range(5)]
        stuck, reason, calls = guard_stream(lines, d)
        self.assertFalse(stuck)
        self.assertEqual(reason, "")
        self.assertEqual(calls, 5)


class OnCallGuardTests(unittest.TestCase):
    """guard_stream's on_call hook (G1d): a deny reason aborts like STUCK."""

    def test_deny_reason_aborts_the_stream(self) -> None:
        lines = [tool_line("Bash", {"command": "ls"}),
                 tool_line("Bash", {"command": "git push"})]
        seen = []

        def on_call(name, args):
            seen.append(name)
            if "push" in str(args.get("command", "")):
                return "pushing is forbidden (R-016)"
            return None

        stuck, reason, calls = guard_stream(lines, LoopDetector(3),
                                           on_call=on_call)
        self.assertTrue(stuck)
        self.assertIn("tool policy denied", reason)
        self.assertIn("pushing is forbidden", reason)
        self.assertEqual(seen, ["Bash", "Bash"])
        self.assertEqual(calls, 1, "the denied call must not be counted")

    def test_allow_everything_passes_through(self) -> None:
        lines = [tool_line("Read", {"path": "a"}),
                 tool_line("Read", {"path": "b"})]
        stuck, reason, calls = guard_stream(lines, LoopDetector(3),
                                           on_call=lambda n, a: None)
        self.assertFalse(stuck)
        self.assertEqual(reason, "")
        self.assertEqual(calls, 2)

    def test_detector_still_counts_with_on_call_present(self) -> None:
        lines = [tool_line("Bash", {"command": "ls"})] * 3
        stuck, reason, calls = guard_stream(
            lines, LoopDetector(3), on_call=lambda n, a: None)
        self.assertTrue(stuck, "loop detection must not be disabled by the hook")
        self.assertIn("STUCK", reason)


class _FakeProc:
    def __init__(self, lines, rc=0, stderr_text=""):
        self.stdout = iter(lines)
        self.stderr = io.StringIO(stderr_text)
        self.rc = rc
        self.killed = False

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        self.killed = True


def _fake_popen(lines, rc=0, stderr_text=""):
    captured = {}

    def popen(cmd, **kwargs):
        proc = _FakeProc(lines, rc, stderr_text)
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        captured["proc"] = proc
        return proc

    return popen, captured


class StreamingAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _agent(self, lines, rc=0, stderr_text="", **kwargs):
        popen, captured = _fake_popen(lines, rc, stderr_text)
        agent = ClaudeAgent(workdir=self.tmp, stream=True, popen=popen, **kwargs)
        return agent, captured

    def test_loop_aborts_the_run_and_kills_the_process(self) -> None:
        lines = [tool_line("Bash", {"command": "git list-files"})] * 3
        agent, captured = self._agent(lines)
        result = agent.implement("body", 7, "ctx")
        self.assertFalse(result.committed)
        self.assertIn("loop detected", result.notes)
        self.assertIn("STUCK", result.notes)
        self.assertIn("nothing was pushed", result.notes)
        self.assertTrue(captured["proc"].killed, "the looped process must be killed")
        cmd = captured["cmd"]
        self.assertIn("--output-format", cmd)
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "stream-json")

    def test_clean_stream_reads_the_result_contract(self) -> None:
        result_dir = os.path.join(self.tmp, "factory", ".run")
        os.makedirs(result_dir, exist_ok=True)
        with open(os.path.join(result_dir, "result.json"), "w", encoding="utf-8") as fh:
            json.dump({"changed_files": ["pulse/digest.py"], "committed": True,
                       "usage": {"input_tokens": 10, "output_tokens": 5}}, fh)
        lines = [tool_line("Bash", {"command": "git status"}),
                 tool_line("Read", {"path": "pulse/digest.py"})]
        agent, captured = self._agent(lines, rc=0)
        result = agent.implement("body", 7, "ctx")
        self.assertTrue(result.committed)
        self.assertEqual(result.changed_files, ["pulse/digest.py"])
        self.assertEqual(result.usage, {"input_tokens": 10, "output_tokens": 5})

    def test_nonzero_exit_is_reported_not_guessed(self) -> None:
        agent, _ = self._agent(["not json"], rc=1, stderr_text="boom")
        result = agent.implement("body", 7, "ctx")
        self.assertFalse(result.committed)
        self.assertIn("agent run failed (exit 1)", result.notes)
        self.assertIn("boom", result.notes)

    def test_streamed_run_scrubs_credentials_like_the_blocking_one(self) -> None:
        popen, captured = _fake_popen([tool_line("t", {"a": 1})])
        os.environ["GH_TOKEN"] = "ghp_secret"
        self.addCleanup(os.environ.pop, "GH_TOKEN", None)
        agent = ClaudeAgent(workdir=self.tmp, stream=True, popen=popen)
        agent.implement("body", 7, "ctx")
        env = captured["kwargs"]["env"]
        self.assertIsNotNone(env)
        self.assertNotIn("GH_TOKEN", env)

    def test_invalid_loop_config_fails_at_construction(self) -> None:
        with self.assertRaises(ValueError):
            ClaudeAgent(workdir=self.tmp, loop_max_identical=1)
        with self.assertRaises(ValueError):
            ClaudeAgent(workdir=self.tmp, loop_max_calls=0)

    def test_stream_off_by_default_keeps_subprocess_run(self) -> None:
        # The default agent never touches popen: streaming is opt-in (R-017),
        # and the blocking path (pinned by test_agent_credentials.py) stands.
        agent = ClaudeAgent(workdir=self.tmp)
        self.assertFalse(agent.stream)


if __name__ == "__main__":
    unittest.main()
