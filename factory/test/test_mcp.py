"""The MCP server, driven the way a client drives it: a real process, real pipes.

There is no mocking here on purpose. `python3 -m factory.mcp` is spawned as a
child, spoken to in newline-delimited JSON-RPC over its stdin, and read back over
its stdout — because the failure modes that matter (a stray print, a missing
newline, a handshake that never answers, a tool that hangs on a model's argument)
only appear when it is a process.

The refusals get as much attention as the successes: a job name that is not in
the registry, a parameter outside the whitelist, a run id that does not exist, a
malformed message. Those are the calls an assistant will get wrong, and the
server's job is to say so without running anything.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Stdio:
    """A minimal MCP client: one JSON object per line, in and out."""

    def __init__(self, root: str = ROOT) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "factory.mcp", "--root", root],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1)

    def send(self, payload: dict) -> None:
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def read(self, timeout: float = 30.0) -> dict:
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read()
            raise AssertionError(f"no reply; stderr was: {err[:800]}")
        return json.loads(line)

    def call(self, msg_id: int, method: str, params: dict | None = None) -> dict:
        self.send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        return self.read()

    def tool(self, msg_id: int, name: str, args: dict | None = None) -> dict:
        reply = self.call(msg_id, "tools/call", {"name": name, "arguments": args or {}})
        return reply["result"]

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        finally:
            self.proc.stdout.close()
            self.proc.stderr.close()


def payload(result: dict):
    return json.loads(result["content"][0]["text"])


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = Stdio()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def test_the_handshake_answers_with_tools(self) -> None:
        reply = self.client.call(1, "initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        })
        self.assertEqual(reply["jsonrpc"], "2.0")
        self.assertEqual(reply["id"], 1)
        result = reply["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(result["serverInfo"]["name"], "foundry")

    def test_an_unknown_protocol_falls_back_rather_than_failing(self) -> None:
        reply = self.client.call(2, "initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(reply["result"]["protocolVersion"], "2024-11-05")

    def test_notifications_get_no_reply(self) -> None:
        self.client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        # the next real call must still be answered — i.e. nothing was consumed twice
        reply = self.client.call(3, "ping")
        self.assertEqual(reply["result"], {})

    def test_every_tool_is_described_and_typed(self) -> None:
        reply = self.client.call(4, "tools/list")
        tools = reply["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(tools), 9, names)
        self.assertIn("foundry_board", names)
        self.assertIn("foundry_job_start", names)
        for tool in tools:
            self.assertTrue(tool["description"].strip(), tool["name"])
            self.assertEqual(tool["inputSchema"]["type"], "object", tool["name"])
            self.assertIn("properties", tool["inputSchema"], tool["name"])

    def test_only_one_tool_can_write(self) -> None:
        """The registry is the whole write surface. If a second tool ever gains the
        power to change something, this is the test that should stop it."""
        tools = self.client.call(5, "tools/list")["result"]["tools"]
        writers = [t["name"] for t in tools
                   if "start" in t["name"] or "write" in t["name"] or "apply" in t["name"]]
        self.assertEqual(writers, ["foundry_job_start"])

    def test_an_unknown_method_is_an_error_not_a_silence(self) -> None:
        reply = self.client.call(6, "resources/list")
        self.assertEqual(reply["error"]["code"], -32601)

    def test_a_malformed_message_is_a_parse_error(self) -> None:
        self.client.proc.stdin.write("{not json\n")
        self.client.proc.stdin.flush()
        reply = self.client.read()
        self.assertEqual(reply["error"]["code"], -32700)
        self.assertIsNone(reply["id"])


class ReadToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = Stdio()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def test_the_board_matches_the_screens(self) -> None:
        from factory.web import data
        result = self.client.tool(10, "foundry_board")
        self.assertFalse(result["isError"])
        body = payload(result)
        totals = data.machine(ROOT)["totals"]
        self.assertEqual(body["runs"], totals["runs"])
        self.assertEqual(body["done"], totals["done"])
        self.assertEqual(body["needs_help"], totals["needs_help"])
        self.assertEqual(body["spend_usd"], totals["cost_usd"])
        self.assertIn("evals", body)

    def test_the_board_says_why_runs_are_stuck_in_the_same_call(self) -> None:
        from factory.web import data
        body = payload(self.client.tool(14, "foundry_board"))
        roll = body["stop_reasons"]
        self.assertEqual(roll["total"], body["needs_help"])
        self.assertEqual(sum(g["runs"] for g in roll["groups"]), roll["total"])
        self.assertEqual([g["cause"] for g in roll["groups"]],
                         [g["key"] for g in data.stop_reasons(ROOT)["groups"]])
        for group in roll["groups"]:
            self.assertTrue(group["label"] and group["next"])
            self.assertTrue(all("\n" not in str(t) for t in group["tickets"]))

    def test_the_run_list_narrows_like_the_tab_does(self) -> None:
        everything = payload(self.client.tool(11, "foundry_runs", {"limit": 100}))
        done = payload(self.client.tool(12, "foundry_runs", {"tab": "done", "limit": 100}))
        self.assertLessEqual(done["matched"], everything["matched"])
        for row in done["runs"]:
            self.assertEqual(row["outcome"], "agent-done")
        nochain = payload(self.client.tool(13, "foundry_runs",
                                           {"tab": "nochain", "limit": 100}))
        for row in nochain["runs"]:
            self.assertNotEqual(row["ledger"], "ok")

    def test_one_run_carries_both_chains(self) -> None:
        listed = payload(self.client.tool(14, "foundry_runs", {"limit": 1}))
        run_id = listed["runs"][0]["run_id"]
        body = payload(self.client.tool(15, "foundry_run", {"run_id": run_id}))
        self.assertEqual(body["run_id"], run_id)
        self.assertIn("journal", body["integrity"])
        self.assertIn("ledger", body["integrity"])
        self.assertTrue(body["counts"]["trace"] >= 0)

    def test_gate_and_evidence_agree_with_their_screens(self) -> None:
        from factory.web import data
        gate = payload(self.client.tool(16, "foundry_gate"))
        self.assertEqual(gate["must_fix"], sorted(data.gate(ROOT)["policy"].fix_severities))
        ev = payload(self.client.tool(17, "foundry_evidence"))
        self.assertEqual(ev["verified"], data.evidence(ROOT)["verified"])
        self.assertEqual(ev["total"], len(data.evidence(ROOT)["chains"]))

    def test_policy_lists_the_five_editable_files_and_reads_one(self) -> None:
        listing = payload(self.client.tool(18, "foundry_policy"))
        names = [f["file"] for f in listing["files"]]
        self.assertIn("budget.json", names)
        body = payload(self.client.tool(19, "foundry_policy", {"file": "budget.json"}))
        self.assertIn("default_token_budget", body["text"])

    def test_no_tool_publishes_a_host_path(self) -> None:
        """The console hides the directory a job log lives in; a tool that hands a
        model an absolute path is the same leak in a different socket."""
        for tool, args in (("foundry_board", {}), ("foundry_jobs", {}),
                           ("foundry_evidence", {}), ("foundry_runs", {"limit": 3})):
            text = self.client.tool(20, tool, args)["content"][0]["text"]
            self.assertNotIn(os.path.abspath(ROOT), text, tool)
            self.assertNotIn("/home/", text, tool)

    def test_the_registry_is_what_a_model_is_allowed_to_see(self) -> None:
        body = payload(self.client.tool(21, "foundry_jobs"))
        names = [j["name"] for j in body["registry"]]
        self.assertIn("simulate", names)
        self.assertIn("evals", names)
        self.assertNotIn("shell", names)
        for job in body["registry"]:
            self.assertTrue(job["why"], job["name"])


class RefusalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = Stdio()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def test_an_invented_job_name_runs_nothing(self) -> None:
        before = len(os.listdir(os.path.join(ROOT, "evidence", "ui", "jobs"))) \
            if os.path.isdir(os.path.join(ROOT, "evidence", "ui", "jobs")) else 0
        for name in ("rm -rf /", "shell", "simulate; echo pwned", ""):
            result = self.client.tool(30, "foundry_job_start", {"name": name})
            self.assertTrue(result["isError"], name)
            self.assertIn("no such job", result["content"][0]["text"], name)
        after = len(os.listdir(os.path.join(ROOT, "evidence", "ui", "jobs"))) \
            if os.path.isdir(os.path.join(ROOT, "evidence", "ui", "jobs")) else 0
        self.assertEqual(before, after, "a refused job must not create a job directory")

    def test_a_parameter_outside_the_whitelist_runs_nothing(self) -> None:
        result = self.client.tool(31, "foundry_job_start",
                                  {"name": "preflight", "params": {"profile": "../../etc/passwd"}})
        self.assertTrue(result["isError"])
        self.assertIn("not one of the known values", result["content"][0]["text"])

    def test_an_extra_parameter_is_refused(self) -> None:
        result = self.client.tool(32, "foundry_job_start",
                                  {"name": "kpi", "params": {"extra": "--force"}})
        self.assertTrue(result["isError"])
        self.assertIn("unexpected parameter", result["content"][0]["text"])

    def test_an_unknown_run_is_an_error(self) -> None:
        result = self.client.tool(33, "foundry_run", {"run_id": "run-does-not-exist"})
        self.assertTrue(result["isError"])
        self.assertIn("no such run", result["content"][0]["text"])

    def test_a_traversing_job_id_is_refused(self) -> None:
        result = self.client.tool(34, "foundry_job", {"id": "../../../etc/passwd"})
        self.assertTrue(result["isError"])

    def test_an_unknown_tool_is_an_error(self) -> None:
        result = self.client.tool(35, "foundry_shell", {"cmd": "ls"})
        self.assertTrue(result["isError"])
        self.assertIn("no such tool", result["content"][0]["text"])


class JobToolTests(unittest.TestCase):
    """One real job, started through the protocol and followed to its exit."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = Stdio()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()

    def test_a_named_job_starts_is_audited_and_reports_its_log(self) -> None:
        started = self.client.tool(40, "foundry_job_start", {"name": "kpi"})
        self.assertFalse(started["isError"], started["content"][0]["text"])
        job = payload(started)
        self.assertEqual(job["name"], "kpi")
        self.assertFalse(job["mutating"])
        self.assertIn("audit", job["note"])

        deadline = time.time() + 120
        status = {}
        while time.time() < deadline:
            status = payload(self.client.tool(41, "foundry_job", {"id": job["id"]}))
            if status["status"] not in ("queued", "running"):
                break
            time.sleep(0.5)
        self.assertIn(status["status"], ("ok", "failed"), status)
        self.assertEqual(status["name"], "kpi")
        self.assertIsNotNone(status["rc"])
        # the tail is capped at 4KB, so the argv line can be gone; the footer the
        # job writes on exit is the proof that this log is the log of a finished run
        self.assertIn("[exit", status["log_tail"])
        self.assertIn("run-issue-", status["log_tail"])

        audit = os.path.join(ROOT, "evidence", "ui", "audit.jsonl")
        self.assertTrue(os.path.isfile(audit))
        with open(audit, encoding="utf-8") as fh:
            events = [json.loads(line) for line in fh if line.strip()]
        mine = [e for e in events if e.get("job") == job["id"]]
        self.assertTrue(any(e["event"] == "job.start" for e in mine), mine)
        self.assertTrue(any(e["event"] == "job.finish" for e in mine), mine)


if __name__ == "__main__":
    unittest.main()
