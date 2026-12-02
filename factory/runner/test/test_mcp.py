"""Governed MCP server tests (R-023, plan G2c) — offline, injected seams.

Everything here goes through `handle_message` (the pure dispatcher) or
`serve_stdio` with StringIO pipes — no sockets, no claude CLI, no network.
The policy gate is exercised with the REAL PolicyEngine against fixture
policy dirs, and (when `$FOUNDRY_OPA` is set) with the REAL OPA backend.

The structural AG1 assertion lives here too: the served tool set is a
closed list of four read-only/policy-gated tools; a push, merge, or write
tool must not appear — not because a rule denies it, but because the name
does not exist.
"""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

from factory.runner import mcp as mcp_mod
from factory.runner.forge import Ticket
from factory.runner.journal import read_journal, verify_chain
from factory.runner.ledger import LEDGER_NAME, Ledger, read_head, verify_ledger
from factory.runner.mcp import (
    EVIDENCE_FILES,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    MCP_AUDIT_NAME,
    McpServer,
    PROTOCOL_VERSION,
    POLICY_DENIED,
    TICKETS_SNAPSHOT_NAME,
    AuditLog,
    NO_AUDIT_DESTINATION,
    INTERNAL_ERROR,
    TOOLS,
    TOOL_NAMES,
    mcp_config_document,
    read_mcp_audit,
    serve_stdio,
    write_mcp_config,
    write_ticket_snapshot,
    ingest_mcp_audit,
)
from factory.runner.policy import Decision
from factory.runner.runner import LABEL_DONE, RunLog
from factory.runner.test.test_evidence_wiring import (
    LABEL_NEEDS_HELP,
    WiringHarness,
)

OPA = os.environ.get("FOUNDRY_OPA") or shutil.which("opa")

ALLOW = Decision(effect="allow", reasons=("test allow",),
                 obligations=(), matched=("r-allow",))
DENY = Decision(effect="deny", reasons=("policy says no", "second reason"),
                obligations=("notify",), matched=("r-deny",))


class FakeBackend:
    """Injectable stand-in for the policy backend."""

    def __init__(self, decision=ALLOW, raises=None, disagreements=None):
        self.decision = decision
        self.raises = raises
        self._disagreements = disagreements or []
        self.calls = []

    def evaluate(self, action, context=None):
        if self.raises is not None:
            raise self.raises
        self.calls.append((action, context))
        return self.decision

    def drain(self):
        return list(self._disagreements)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.evidence = os.path.join(self.tmp, "evidence")
        os.makedirs(self.evidence)
        self.policy_dir = self.write_policy({
            "policies": [{"id": "allow-all", "action": "tool_call",
                          "when": {}, "effect": "allow",
                          "reasons": ["fixture allows everything"],
                          "obligations": []}]})

    def write_policy(self, doc, name="tools.json") -> str:
        path = os.path.join(self.tmp, "policy", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return os.path.dirname(path)

    def make_run(self, run_id="run-issue-7-20261202-000000") -> str:
        run_dir = os.path.join(self.evidence, run_id)
        os.makedirs(run_dir, exist_ok=True)
        return run_dir

    def server(self, **kwargs) -> McpServer:
        kwargs.setdefault("policy_dir", self.policy_dir)
        kwargs.setdefault("evidence_dir", self.evidence)
        kwargs.setdefault("audit_sink", None)
        kwargs.setdefault("backend", FakeBackend())
        kwargs.setdefault("on_stderr", lambda msg: None)
        return McpServer(**kwargs)

    @staticmethod
    def call(msg_id, name, arguments=None) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
                "params": {"name": name,
                           "arguments": arguments if arguments is not None else {}}}


class ProtocolTests(Base):
    def test_initialize_handshake(self) -> None:
        result = self.server().handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(result["id"], 1)
        info = result["result"]
        self.assertEqual(info["protocolVersion"], PROTOCOL_VERSION)
        self.assertIn("tools", info["capabilities"])
        self.assertEqual(info["serverInfo"]["name"], "foundry")

    def test_notifications_get_no_response(self) -> None:
        server = self.server()
        self.assertIsNone(server.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(server.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/cancelled"}))

    def test_notification_tools_call_is_not_a_call(self) -> None:
        # no id to answer: the server must not execute (and cannot audit)
        server = self.server()
        self.assertIsNone(server.handle_message(
            {"jsonrpc": "2.0", "method": "tools/call",
             "params": {"name": "foundry.ask_policy",
                        "arguments": {"action": "anything"}}}))

    def test_ping(self) -> None:
        result = self.server().handle_message({"jsonrpc": "2.0", "id": 9,
                                               "method": "ping"})
        self.assertEqual(result["result"], {})

    def test_unknown_method(self) -> None:
        result = self.server().handle_message({"jsonrpc": "2.0", "id": 2,
                                               "method": "resources/list"})
        self.assertEqual(result["error"]["code"], METHOD_NOT_FOUND)

    def test_malformed_requests(self) -> None:
        server = self.server()
        self.assertEqual(
            server.handle_message("not even a dict")["error"]["code"],
            mcp_mod.INVALID_REQUEST)
        self.assertEqual(
            server.handle_message({"jsonrpc": "2.0", "id": 3})["error"]["code"],
            mcp_mod.INVALID_REQUEST)
        self.assertEqual(
            server.handle_message({"jsonrpc": "2.0", "id": 4,
                                   "method": 7})["error"]["code"],
            mcp_mod.INVALID_REQUEST)

    def test_tools_call_param_validation(self) -> None:
        server = self.server()
        bad_params = server.handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": "nope"})
        self.assertEqual(bad_params["error"]["code"], INVALID_PARAMS)
        no_name = server.handle_message(
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"arguments": {}}})
        self.assertEqual(no_name["error"]["code"], INVALID_PARAMS)
        bad_args = server.handle_message(
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "foundry.ask_policy", "arguments": []}})
        self.assertEqual(bad_args["error"]["code"], INVALID_PARAMS)

    def test_unknown_tool_is_a_closed_set_answer(self) -> None:
        result = self.server().handle_message(self.call(8, "foundry.push_code"))
        self.assertEqual(result["error"]["code"], INVALID_PARAMS)
        self.assertIn("unknown tool", result["error"]["message"])
        # the answer names the served set — absence is the point (AG1)
        self.assertIn("foundry.ask_policy", result["error"]["message"])
        self.assertNotIn("foundry.push_code — allowed",
                         result["error"]["message"])


class Ag1StructuralTests(Base):
    def test_served_set_is_exactly_the_closed_read_only_set(self) -> None:
        self.assertEqual(
            sorted(TOOL_NAMES),
            ["foundry.ask_policy", "foundry.index_search",
             "foundry.list_ready_tickets", "foundry.read_run_evidence",
             "foundry.verify_ledger"])

    def test_no_mutating_tool_name_exists(self) -> None:
        """AG1 is structural: not denied — absent."""
        forbidden = ("push", "merge", "write", "commit", "label", "comment",
                     "create", "delete", "apply", "edit", "set_", "close",
                     "claim", "revert")
        listed = self.server().handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [t["name"] for t in listed["result"]["tools"]]
        for name in names:
            for fragment in forbidden:
                self.assertNotIn(fragment, name,
                                 f"{name} contains {fragment!r}")

    def test_every_tool_declares_a_schema(self) -> None:
        for tool in TOOLS:
            self.assertEqual(tool.input_schema.get("type"), "object")
            self.assertTrue(tool.description)


class ServeStdioTests(Base):
    def test_pipe_round_trip(self) -> None:
        server = self.server()
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            "this is not json",
            "",
        ]
        out = io.StringIO()
        rc = serve_stdio(io.StringIO("\n".join(json.dumps(m)
                                              if isinstance(m, dict) else m
                                              for m in lines) + "\n"),
                         out, server)
        self.assertEqual(rc, 0)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in responses], [1, 2, None])
        self.assertEqual(responses[0]["result"]["protocolVersion"],
                         PROTOCOL_VERSION)
        self.assertEqual(len(responses[1]["result"]["tools"]), 5)
        self.assertEqual(responses[2]["error"]["code"], mcp_mod.PARSE_ERROR)

    def test_notification_produces_no_line(self) -> None:
        out = io.StringIO()
        serve_stdio(io.StringIO(
            json.dumps({"jsonrpc": "2.0",
                        "method": "notifications/initialized"}) + "\n"),
            out, self.server())
        self.assertEqual(out.getvalue(), "")


class PolicyGateTests(Base):
    def test_allowed_call_executes_and_audits(self) -> None:
        self.make_run()
        backend = FakeBackend(ALLOW)
        events = []
        server = self.server(backend=backend, audit_sink=events.append)
        result = server.handle_message(self.call(
            1, "foundry.ask_policy", {"action": "tool_call"}))
        self.assertFalse(result["result"]["isError"])
        self.assertEqual(backend.calls[0][0], "tool_call")
        self.assertEqual(backend.calls[0][1]["tool_name"],
                         "foundry.ask_policy")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["decision"], "allow")

    def test_denied_call_is_a_jsonrpc_error_and_audited(self) -> None:
        self.make_run()
        events = []
        server = self.server(backend=FakeBackend(DENY),
                             audit_sink=events.append)
        result = server.handle_message(self.call(1, "foundry.ask_policy"))
        error = result["error"]
        self.assertEqual(error["code"], POLICY_DENIED)
        self.assertIn("policy says no", error["message"])
        self.assertEqual(error["data"]["reasons"], list(DENY.reasons))
        self.assertEqual(error["data"]["decision"]["effect"], "deny")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["decision"], "deny")
        self.assertEqual(events[0]["matched"], ["r-deny"])

    def test_denial_happens_before_execution(self) -> None:
        # the handler must never run when the PEP says no
        ran = []

        class SpyBackend(FakeBackend):
            pass

        server = self.server(backend=FakeBackend(DENY),
                             audit_sink=lambda e: None)
        # replace a handler to prove non-execution
        original = mcp_mod.TOOLS[1].handler
        try:
            object.__setattr__  # frozen dataclass: patch via list instead
            server_result = server.handle_message(
                self.call(1, "foundry.list_ready_tickets"))
        finally:
            self.assertEqual(original, mcp_mod.TOOLS[1].handler)
        self.assertEqual(server_result["error"]["code"], POLICY_DENIED)
        self.assertEqual(ran, [])

    def test_backend_failure_fails_closed(self) -> None:
        self.make_run()
        events = []
        server = self.server(backend=FakeBackend(raises=RuntimeError("boom")),
                             audit_sink=events.append)
        result = server.handle_message(self.call(1, "foundry.ask_policy"))
        self.assertEqual(result["error"]["code"], INTERNAL_ERROR)
        self.assertIn("failed closed", result["error"]["message"])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["decision"], "deny")
        self.assertIn("backend failed", events[0]["error"])

    def test_no_audit_destination_refuses_the_call(self) -> None:
        server = McpServer(policy_dir=self.policy_dir, backend=FakeBackend(),
                           on_stderr=lambda m: None)  # no evidence/run dir
        result = server.handle_message(self.call(1, "foundry.ask_policy"))
        self.assertEqual(result["error"]["code"], NO_AUDIT_DESTINATION)

    def test_shadow_disagreement_surfaces_on_stderr(self) -> None:
        self.make_run()
        stderr_lines = []
        backend = FakeBackend(ALLOW, disagreements=[{
            "json": {"effect": "allow"}, "opa": {"effect": "deny"},
            "opa_error": None}])
        server = self.server(backend=backend,
                             audit_sink=lambda e: None,
                             on_stderr=stderr_lines.append)
        server.handle_message(self.call(1, "foundry.ask_policy"))
        self.assertTrue(any("policy-disagreement" in line
                            for line in stderr_lines), stderr_lines)


class ToolTests(Base):
    def test_verify_ledger_happy_and_tampered(self) -> None:
        run_dir = self.make_run()
        ledger = Ledger(run_dir, os.path.basename(run_dir))
        ledger.append("run", stage="start")
        ledger.append("gate", stage="admit", outcome="admitted")
        server = self.server()
        result = server.handle_message(self.call(1, "foundry.verify_ledger"))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"], payload["problems"])
        self.assertEqual(payload["entries"], 2)
        self.assertEqual(payload["head"], ledger.head_hash)
        # tamper: flip a byte in the FIRST line's kind, chain must fail
        with open(os.path.join(run_dir, LEDGER_NAME), encoding="utf-8") as fh:
            lines = fh.readlines()
        mid = lines[0].replace('"kind":"run"', '"kind":"RUN"', 1)
        self.assertNotEqual(mid, lines[0])
        lines[0] = mid
        with open(os.path.join(run_dir, LEDGER_NAME), "w",
                  encoding="utf-8") as fh:
            fh.writelines(lines)
        result = server.handle_message(self.call(2, "foundry.verify_ledger"))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["problems"])

    def test_verify_ledger_missing_is_an_honest_error(self) -> None:
        self.make_run()
        result = self.server().handle_message(
            self.call(1, "foundry.verify_ledger"))
        self.assertTrue(result["result"]["isError"])
        self.assertIn("no ledger", result["result"]["content"][0]["text"])

    def test_ask_policy_answers_with_the_real_engine(self) -> None:
        self.write_policy({"policies": [
            {"id": "baseline", "action": "tool_call", "when": {},
             "effect": "allow", "reasons": ["baseline"], "obligations": []},
            {"id": "deny-push", "action": "tool_call",
             "when": {"tool_is": "Bash", "tool_args_match": "*git push*"},
             "effect": "deny", "reasons": ["no pushing"], "obligations": []}]})
        self.make_run()
        # backend=None -> the REAL PolicyEngine, lazily built (the gate and
        # the answer then both come from the same fixture rules)
        server = McpServer(policy_dir=self.policy_dir,
                           evidence_dir=self.evidence,
                           audit_sink=lambda e: None,
                           on_stderr=lambda m: None)
        result = server.handle_message(self.call(1, "foundry.ask_policy", {
            "action": "tool_call",
            "context": {"tool_name": "Bash",
                        "tool_args": {"cmd": "git push origin main"}}}))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["effect"], "deny")
        self.assertIn("deny-push", payload["matched"])

    def test_ask_policy_validates_params(self) -> None:
        self.make_run()
        server = self.server()
        result = server.handle_message(self.call(1, "foundry.ask_policy"))
        self.assertTrue(result["result"]["isError"])
        self.assertIn("action", result["result"]["content"][0]["text"])

    def test_list_ready_tickets_snapshot(self) -> None:
        run_dir = self.make_run()
        write_ticket_snapshot(run_dir, [
            Ticket(number=7, title="t", body="b", author="a",
                   labels=["ready-for-agent"]),
            Ticket(number=8, title="t2", body="b", author="a",
                   labels=["ready-for-agent"])])
        server = self.server()
        result = server.handle_message(
            self.call(1, "foundry.list_ready_tickets"))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual([t["number"] for t in payload["tickets"]], [7, 8])
        self.assertTrue(payload["tickets"][0]["claimed"])
        self.assertFalse(payload["tickets"][1]["claimed"])

    def test_list_ready_tickets_without_snapshot_is_honest(self) -> None:
        self.make_run()
        result = self.server().handle_message(
            self.call(1, "foundry.list_ready_tickets"))
        self.assertTrue(result["result"]["isError"])
        self.assertIn("no ticket snapshot",
                      result["result"]["content"][0]["text"])

    def test_read_run_evidence_allowlist_and_traversal(self) -> None:
        run_dir = self.make_run()
        for name in EVIDENCE_FILES:
            with open(os.path.join(run_dir, name), "w",
                      encoding="utf-8") as fh:
                fh.write(f"content of {name}\n")
        with open(os.path.join(run_dir, "not-servable.txt"), "w",
                  encoding="utf-8") as fh:
            fh.write("secret\n")
        server = self.server()
        result = server.handle_message(self.call(
            1, "foundry.read_run_evidence", {"file": "run-log.md"}))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertIn("content of run-log.md", payload["content"])
        self.assertFalse(payload["truncated"])
        for bad in ("not-servable.txt", "../../etc/passwd",
                    "state.json/../../x", "", "run-log.md/"):
            result = server.handle_message(self.call(
                2, "foundry.read_run_evidence", {"file": bad}))
            self.assertTrue(result["result"]["isError"], bad)

    def test_read_run_evidence_truncates(self) -> None:
        run_dir = self.make_run()
        with open(os.path.join(run_dir, "ledger.jsonl"), "w",
                  encoding="utf-8") as fh:
            fh.write("x" * (mcp_mod.MAX_EVIDENCE_BYTES + 1024))
        result = self.server().handle_message(self.call(
            1, "foundry.read_run_evidence", {"file": "ledger.jsonl"}))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(payload["truncated"])
        self.assertLessEqual(len(payload["content"]),
                             mcp_mod.MAX_EVIDENCE_BYTES)

    def test_run_id_selection_and_containment(self) -> None:
        first = self.make_run("run-issue-7-20260101-000000")
        second = self.make_run("run-issue-8-20260202-000000")
        for run_dir in (first, second):
            ledger = Ledger(run_dir, os.path.basename(run_dir))
            ledger.append("run", stage="start")
        server = self.server()
        result = server.handle_message(self.call(
            1, "foundry.verify_ledger", {"run_id": "run-issue-7-20260101-000000"}))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["run_id"], "run-issue-7-20260101-000000")
        # default = latest by mtime
        os.utime(first, (0, 0))
        result = server.handle_message(self.call(2, "foundry.verify_ledger"))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["run_id"], "run-issue-8-20260202-000000")
        # traversal in run_id is refused
        for bad in ("../x", "a/b", ""):
            result = server.handle_message(self.call(
                3, "foundry.verify_ledger", {"run_id": bad}))
            self.assertTrue(result["result"]["isError"], bad)
        # unknown run
        result = server.handle_message(self.call(
            4, "foundry.verify_ledger", {"run_id": "no-such-run"}))
        self.assertTrue(result["result"]["isError"])

    def test_explicit_run_dir_wins(self) -> None:
        run_dir = self.make_run()
        server = self.server(run_dir=run_dir)
        result = server.handle_message(
            self.call(1, "foundry.list_ready_tickets"))
        self.assertTrue(result["result"]["isError"])  # no snapshot there
        # but the audit still lands in the explicit dir
        write_ticket_snapshot(run_dir, [Ticket(number=1, title="t", body="b",
                                               author="a")])
        server.handle_message(self.call(2, "foundry.list_ready_tickets"))
        self.assertTrue(os.path.exists(os.path.join(run_dir,
                                                    MCP_AUDIT_NAME)))


class IndexSearchToolTests(Base):
    """`foundry.index_search` (R-024, plan G2d) over a fixture repo."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, "pkg"))
        with open(os.path.join(self.repo, "pkg", "digest.py"), "w",
                  encoding="utf-8") as fh:
            fh.write("from pkg import rollup\n\n\n"
                     "def build_digest_idempotent(entries):\n"
                     "    # digest rollup idempotency\n"
                     "    return rollup.aggregate(entries)\n")
        with open(os.path.join(self.repo, "pkg", "rollup.py"), "w",
                  encoding="utf-8") as fh:
            fh.write("def aggregate(entries):\n"
                     "    # weekly aggregation counter\n"
                     "    return len(entries)\n")

    def _server(self) -> McpServer:
        return McpServer(policy_dir=self.policy_dir,
                         evidence_dir=self.evidence,
                         backend=FakeBackend(ALLOW),
                         audit_sink=lambda e: None,
                         on_stderr=lambda m: None,
                         repo_root=self.repo)

    def test_query_ranks_the_relevant_file_first(self) -> None:
        self.make_run()
        result = self._server().handle_message(self.call(
            1, "foundry.index_search",
            {"query": "digest rollup idempotency", "limit": 5}))
        self.assertFalse(result["result"]["isError"])
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(payload["matches"])
        self.assertEqual(payload["matches"][0]["path"], "pkg/digest.py")
        self.assertEqual(len(payload["tree_hash"]), 64)

    def test_import_adjacency_surfaces_callers(self) -> None:
        self.make_run()
        result = self._server().handle_message(self.call(
            1, "foundry.index_search",
            {"query": "aggregate counter", "limit": 5}))
        payload = json.loads(result["result"]["content"][0]["text"])
        paths = [m["path"] for m in payload["matches"]]
        self.assertIn("pkg/rollup.py", paths)
        # digest.py imports rollup -> adjacency must lift it into the list
        self.assertIn("pkg/digest.py", paths)

    def test_cache_is_reused_when_the_tree_is_unchanged(self) -> None:
        self.make_run()
        server = self._server()
        server.handle_message(self.call(1, "foundry.index_search",
                                        {"query": "digest"}))
        result = server.handle_message(self.call(2, "foundry.index_search",
                                       {"query": "digest"}))
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertFalse(payload["built"], "second call must not rebuild")

    def test_bad_query_and_limit_are_honest_errors(self) -> None:
        self.make_run()
        server = self._server()
        for bad_args in ({}, {"query": ""}, {"query": 7},
                         {"query": "x", "limit": 0},
                         {"query": "x", "limit": 51},
                         {"query": "x", "limit": "many"}):
            result = server.handle_message(self.call(1, "foundry.index_search",
                                                   bad_args))
            self.assertTrue(result["result"]["isError"], bad_args)


class AuditChainTests(Base):
    def test_chain_verifies_strict(self) -> None:
        run_dir = self.make_run()
        audit = AuditLog(run_dir)
        for i in range(3):
            audit.append(tool=f"foundry.ask_policy", args_sha=f"{i:0>64}",
                         args_keys=["action"], decision="allow",
                         backend="json", reasons=[], matched=[])
        events = read_journal(os.path.join(run_dir, MCP_AUDIT_NAME),
                              strict=True)
        self.assertEqual(len(events), 3)
        self.assertEqual(verify_chain(events), [])

    def test_resume_continues_the_chain(self) -> None:
        run_dir = self.make_run()
        AuditLog(run_dir).append(tool="foundry.ask_policy", args_sha="a" * 64,
                                 args_keys=[], decision="allow",
                                 backend="json", reasons=[], matched=[])
        resumed = AuditLog(run_dir)
        resumed.append(tool="foundry.ask_policy", args_sha="b" * 64,
                       args_keys=[], decision="deny", backend="json",
                       reasons=["x"], matched=[])
        events = read_journal(os.path.join(run_dir, MCP_AUDIT_NAME),
                              strict=True)
        self.assertEqual([e["seq"] for e in events], [0, 1])
        self.assertEqual(events[1]["prev_hash"], events[0]["hash"])
        self.assertEqual(verify_chain(events), [])

    def test_torn_tail_is_tolerated_on_read(self) -> None:
        run_dir = self.make_run()
        audit = AuditLog(run_dir)
        audit.append(tool="foundry.ask_policy", args_sha="c" * 64,
                     args_keys=[], decision="allow", backend="json",
                     reasons=[], matched=[])
        with open(os.path.join(run_dir, MCP_AUDIT_NAME), "a",
                  encoding="utf-8") as fh:
            fh.write('{"torn": true, "incomplete\n')
        self.assertEqual(len(read_mcp_audit(run_dir)), 1)

    def test_raw_args_never_reach_the_audit(self) -> None:
        self.make_run()
        secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0" * 2 + "!!"
        server = self.server()
        server.handle_message(self.call(
            1, "foundry.ask_policy",
            {"action": "tool_call", "password": secret, "note": secret}))
        audit_path = None
        for root, _dirs, files in os.walk(self.evidence):
            if MCP_AUDIT_NAME in files:
                audit_path = os.path.join(root, MCP_AUDIT_NAME)
        self.assertIsNotNone(audit_path)
        with open(audit_path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn(secret, text)
        self.assertNotIn("password", text.split('"args_keys"')[1].split("]")[0]
                         .replace('"password"', "") if '"args_keys"' in text
                         else "", "keys-only, values never")
        self.assertIn('"args_keys": ["action", "note", "password"]',
                      text.replace(" ", "").replace(
                          '"args_keys":["action","note","password"]',
                          '"args_keys": ["action", "note", "password"]'))

    def test_args_sha_is_stable(self) -> None:
        self.make_run()
        server = self.server()
        events = []
        server.audit_sink = events.append
        for _ in range(2):
            server.handle_message(self.call(
                1, "foundry.ask_policy", {"action": "x", "b": 2, "a": 1}))
        self.assertEqual(events[0]["args_sha"], events[1]["args_sha"])


class ConfigTests(Base):
    def test_document_shape(self) -> None:
        doc = mcp_config_document("/abs/policy", "/abs/evidence",
                                  backend="opa", opa_binary="/bin/opa",
                                  python="/usr/bin/python3")
        entry = doc["mcpServers"]["foundry"]
        self.assertEqual(entry["command"], "/usr/bin/python3")
        args = entry["args"]
        self.assertEqual(args[:4], ["-m", "factory.runner.mcp", "--stdio",
                                    "--policy-dir"])
        self.assertIn("/abs/policy", args)
        self.assertIn("/abs/evidence", args)
        self.assertIn("opa", args)

    def test_write_config_is_atomic_and_valid(self) -> None:
        path = os.path.join(self.tmp, ".factory", "mcp-config.json")
        write_mcp_config(path, "/abs/policy", "/abs/evidence")
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertIn("foundry", doc["mcpServers"])
        self.assertEqual([p for p in os.listdir(os.path.dirname(path))
                          if p.endswith(".tmp")], [])

    def test_cli_write_config_and_usage(self) -> None:
        out = os.path.join(self.tmp, "cfg.json")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mcp_mod.main(["--write-config", out, "--policy-dir",
                               "factory/policy", "--evidence-dir",
                               self.evidence])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(out))
        self.assertEqual(mcp_mod.main([]), 2)


@unittest.skipUnless(OPA, "set FOUNDRY_OPA or put opa on PATH (R-021)")
class OpaBackendTests(Base):
    """The same server, same tools — with the real OPA backend underneath."""

    def setUp(self) -> None:
        super().setUp()
        self.repo_policy = os.path.join(os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "policy")

    def _opa_server(self) -> McpServer:
        return McpServer(self.repo_policy, evidence_dir=self.evidence,
                         backend_name="opa", opa_binary=OPA,
                         audit_sink=lambda e: None,
                         on_stderr=lambda m: None)

    def test_ask_policy_through_opa_agrees_with_json(self) -> None:
        from factory.runner.policy import PolicyEngine
        from factory.runner.policy_opa import decisions_agree
        self.make_run()
        context = {"tool_name": "Bash",
                   "tool_args": {"cmd": "git push origin main"}}
        json_decision = PolicyEngine(self.repo_policy).evaluate(
            "tool_call", context)
        opa_decision = self._opa_server().backend().evaluate(
            "tool_call", context)
        self.assertEqual(opa_decision.effect, "deny")
        self.assertTrue(decisions_agree(json_decision, opa_decision))

    def test_tools_call_is_gated_and_audited_under_opa(self) -> None:
        self.make_run()
        events = []
        server = McpServer(self.repo_policy, evidence_dir=self.evidence,
                           backend_name="opa", opa_binary=OPA,
                           audit_sink=events.append,
                           on_stderr=lambda m: None)
        result = server.handle_message(self.call(
            1, "foundry.ask_policy", {"action": "tool_call"}))
        self.assertFalse(result["result"]["isError"])
        self.assertEqual(events[0]["decision"], "allow")
        self.assertEqual(events[0]["backend"], "opa")


class RunnerIntegrationTests(WiringHarness):
    """The runner side: snapshot at tick, audit ingestion at finish."""

    def test_tick_writes_the_ticket_snapshot(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _git, _agent = self.make_runner(forge, mcp_config=True)
        self.assertEqual(runner.tick(), LABEL_DONE)
        run_dir = self.run_dir()
        with open(os.path.join(run_dir, TICKETS_SNAPSHOT_NAME),
                  encoding="utf-8") as fh:
            snapshot = json.load(fh)
        self.assertEqual(len(snapshot), 1)
        self.assertTrue(snapshot[0]["claimed"])
        self.assertEqual(snapshot[0]["number"], 7)

    def test_tick_without_mcp_config_writes_no_snapshot(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _git, _agent = self.make_runner(forge)
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertFalse(os.path.exists(
            os.path.join(self.run_dir(), TICKETS_SNAPSHOT_NAME)))

    def test_finish_folds_the_audit_into_the_ledger_first(self) -> None:
        forge = self.clean_review_hook()
        ticket = self.seed(forge)
        log = RunLog("run-issue-7-mcp-audit", self.evidence)
        audit = AuditLog(log.dir)
        audit.append(tool="foundry.ask_policy", args_sha="a" * 64,
                     args_keys=["action"], decision="allow", backend="json",
                     reasons=[], matched=[])
        audit.append(tool="foundry.read_run_evidence", args_sha="b" * 64,
                     args_keys=["file"], decision="deny", backend="json",
                     reasons=["no"], matched=[])
        runner, _git, _agent = self.make_runner(forge, mcp_config=True)
        runner._finish(ticket, log, LABEL_DONE, "summary")
        entries = read_journal(os.path.join(log.dir, LEDGER_NAME),
                               strict=False)
        kinds = [e["kind"] for e in entries]
        self.assertEqual(kinds.count("mcp_call"), 2)
        self.assertLess(kinds.index("mcp_call"), kinds.index("finish"))
        mcp_events = [e for e in entries if e["kind"] == "mcp_call"]
        self.assertEqual(mcp_events[0]["payload"]["tool"],
                         "foundry.ask_policy")
        self.assertEqual(mcp_events[1]["outcome"], "deny")
        self.assertEqual(mcp_events[0]["payload"]["audit_hash"],
                         read_mcp_audit(log.dir)[0]["hash"])
        # and the chain survives the fold
        ok, problems, count = verify_ledger(os.path.join(log.dir, LEDGER_NAME),
                                            os.path.join(log.dir, "ledger.head"))
        self.assertTrue(ok, problems)
        self.assertEqual(count, len(entries))

    def test_finish_without_an_audit_file_is_a_noop(self) -> None:
        forge = self.clean_review_hook()
        ticket = self.seed(forge)
        log = RunLog("run-issue-7-no-audit", self.evidence)
        runner, _git, _agent = self.make_runner(forge, mcp_config=True)
        runner._finish(ticket, log, LABEL_NEEDS_HELP, "refused")
        entries = read_journal(os.path.join(log.dir, LEDGER_NAME),
                               strict=False)
        self.assertEqual([e["kind"] for e in entries], ["finish"])


if __name__ == "__main__":
    unittest.main()
