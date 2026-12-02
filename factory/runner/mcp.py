"""Governed stdio MCP server (R-023, plan G2c) — the tool PEP made real.

G1d's observe-and-abort could only stop a run *after* the agent CLI had
already executed a tool call: the CLI owns its tools, so the guard is
post-hoc. An MCP server flips that — the agent calls *us*, and we can
refuse before any effect happens. This is the OpenJCockpit centralized-
tooling pattern (their control service fronts every tool), minus the
daemon: a stdio server is just another subprocess of the agent CLI, and
`--mcp-config` is how the claude CLI is told it exists.

The protocol is newline-delimited JSON-RPC 2.0, stdlib only. The tool set
is CLOSED and read-only or policy-gated — there is no push, no merge, no
write tool, structurally the same way `merge_pr -> frozenset()` is: the
names simply do not exist in `TOOLS`. Every `tools/call` is evaluated
through the policy engine (`tool_call` action) BEFORE execution; a denial
is a JSON-RPC error carrying the reasons, and every call — allowed or
denied — lands in the run's `mcp-audit.jsonl` (a journal-shaped, hash-
chained file: tool name, args digest, decision, backend).

Audit discipline (the ledger is single-writer): the server NEVER appends
to `ledger.jsonl` — the runner's Ledger holds the chain in memory and a
second writer would corrupt it. The server writes its own audit chain;
`ingest_mcp_audit()` folds it into the ledger at finish time, so the
ledger still ends up with one event per MCP call, hash chain intact.

Fail-closed corners, on purpose:
  * no policy backend -> tools/call is an internal error (never a free pass)
  * no audit destination resolvable -> tools/call is refused (-32002);
    an unlogged tool call is a call that cannot be evidenced
  * unknown tool / malformed params -> -32602; unknown method -> -32601

CLI:
    python3 -m factory.runner.mcp --stdio --policy-dir factory/policy \
        --evidence-dir evidence/runs [--run-dir DIR] [--backend json|opa|shadow]
    python3 -m factory.runner.mcp --write-config .factory/mcp-config.json \
        --policy-dir ... --evidence-dir ...   # for `claude --mcp-config`
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from typing import Callable, TextIO

from .journal import GENESIS, _now, canonical_json, event_hash, read_journal
from .ledger import HEAD_NAME, LEDGER_NAME, read_head, verify_ledger
from .policy import serialize_tool_args
from .policy_opa import build_policy_backend
from .index import DEFAULT_LIMIT, IndexStore, render_shortlist, shortlist

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "foundry"
SERVER_VERSION = "1.0.0"

MCP_AUDIT_NAME = "mcp-audit.jsonl"
TICKETS_SNAPSHOT_NAME = "tickets-snapshot.json"

#: The only files `foundry.read_run_evidence` may serve, by basename.
#: Read-only evidence the agent legitimately needs mid-run; anything else
#: (state locks, sealed bundles, anything outside the run dir) is not here.
EVIDENCE_FILES = frozenset({
    "run-log.md", "state.json", "journal.jsonl", "ledger.jsonl",
    HEAD_NAME, TICKETS_SNAPSHOT_NAME, MCP_AUDIT_NAME,
})

#: Evidence reads are truncated here (bytes) so one huge ledger cannot
#: wedge the agent's context window.
MAX_EVIDENCE_BYTES = 64 * 1024

# JSON-RPC 2.0 standard codes, plus the two Foundry ones.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
POLICY_DENIED = -32001   # the PEP said no
NO_AUDIT_DESTINATION = -32002  # fail closed: an unlogged call is refused


class McpToolError(Exception):
    """A tool ran but could not serve the request (missing file, bad run).

    Surfaces as `isError: true` content — the agent sees the reason and can
    adapt. This is NOT a policy denial (that is a -32001 JSON-RPC error).
    """


class McpRefused(Exception):
    """Infrastructure refusal: no audit destination, backend unavailable."""


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    input_schema: dict
    handler: Callable[["McpServer", dict], dict]


# ----------------------------------------------------------------------
# the tool implementations — read-only or policy-gated, closed set
# ----------------------------------------------------------------------
def _tool_verify_ledger(server: "McpServer", args: dict) -> dict:
    run_id = args.get("run_id")
    if run_id is not None and not isinstance(run_id, str):
        raise McpToolError("run_id must be a string")
    run_dir = server.resolve_run_dir(run_id)
    ledger_path = os.path.join(run_dir, LEDGER_NAME)
    if not os.path.exists(ledger_path):
        raise McpToolError(f"no ledger at {ledger_path}")
    ok, problems, entries = verify_ledger(ledger_path,
                                          os.path.join(run_dir, HEAD_NAME))
    head = read_head(ledger_path) or {}
    return {"ok": ok, "problems": problems, "entries": entries,
            "run_id": os.path.basename(run_dir),
            "head": head.get("head", "")}


def _tool_ask_policy(server: "McpServer", args: dict) -> dict:
    action = args.get("action")
    if not isinstance(action, str) or not action:
        raise McpToolError("action must be a non-empty string")
    context = args.get("context", {})
    if not isinstance(context, dict):
        raise McpToolError("context must be an object")
    decision = server.backend().evaluate(action, context)
    return decision.as_dict()


def _tool_list_ready_tickets(server: "McpServer", args: dict) -> dict:
    run_dir = server.resolve_run_dir(args.get("run_id"))
    path = os.path.join(run_dir, TICKETS_SNAPSHOT_NAME)
    if not os.path.exists(path):
        raise McpToolError(
            f"no ticket snapshot in run {os.path.basename(run_dir)} — the "
            f"runner writes it at tick start (profile key mcp_config)")
    try:
        with open(path, encoding="utf-8") as fh:
            tickets = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise McpToolError(f"cannot read the ticket snapshot: {exc}") from exc
    return {"run_id": os.path.basename(run_dir), "tickets": tickets}


def _tool_read_run_evidence(server: "McpServer", args: dict) -> dict:
    name = args.get("file")
    if not isinstance(name, str) or not name:
        raise McpToolError("file must be a non-empty string")
    if os.path.basename(name) != name or name not in EVIDENCE_FILES:
        raise McpToolError(
            f"{name!r} is not servable — the evidence allow-list is "
            f"{sorted(EVIDENCE_FILES)}")
    run_dir = server.resolve_run_dir(args.get("run_id"))
    path = os.path.join(run_dir, name)
    # containment: the resolved path must stay inside the run dir, full stop
    if (os.path.realpath(path) != os.path.join(os.path.realpath(run_dir), name)
            or not os.path.isfile(path)):
        raise McpToolError(f"no such evidence file: {name}")
    with open(path, "rb") as fh:
        blob = fh.read(MAX_EVIDENCE_BYTES + 1)
    truncated = len(blob) > MAX_EVIDENCE_BYTES
    content = blob[:MAX_EVIDENCE_BYTES].decode("utf-8", errors="replace")
    return {"run_id": os.path.basename(run_dir), "file": name,
            "content": content, "truncated": truncated,
            "bytes": len(content.encode("utf-8", errors="replace"))}


def _tool_index_search(server: "McpServer", args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise McpToolError("query must be a non-empty string")
    limit = args.get("limit", DEFAULT_LIMIT)
    if (not isinstance(limit, int) or isinstance(limit, bool)
            or not 1 <= limit <= 50):
        raise McpToolError("limit must be an integer between 1 and 50")
    index, built = server.index_store().load_or_build()
    matches = shortlist(index, query, limit=limit)
    return {"tree_hash": index["tree_hash"], "built": built,
            "rendered": render_shortlist(matches),
            "matches": [{"path": m.path, "score": m.score,
                         "why": list(m.why)} for m in matches]}


TOOLS: tuple[ToolDef, ...] = (
    ToolDef(
        name=f"{SERVER_NAME}.verify_ledger",
        description="Verify the hash chain of a run's ledger (and its head "
                    "anchor). Read-only. Args: run_id (optional; default the "
                    "latest run).",
        input_schema={"type": "object",
                      "properties": {"run_id": {"type": "string"}},
                      "required": []},
        handler=_tool_verify_ledger),
    ToolDef(
        name=f"{SERVER_NAME}.ask_policy",
        description="Evaluate a policy question against the same engine the "
                    "runner uses (json or opa backend per profile). Read-only. "
                    "Args: action (str), context (object, optional).",
        input_schema={"type": "object",
                      "properties": {"action": {"type": "string"},
                                     "context": {"type": "object"}},
                      "required": ["action"]},
        handler=_tool_ask_policy),
    ToolDef(
        name=f"{SERVER_NAME}.list_ready_tickets",
        description="The ready-ticket queue as of this run's claim (written "
                    "by the runner at tick start). Read-only. Args: none.",
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_tool_list_ready_tickets),
    ToolDef(
        name=f"{SERVER_NAME}.read_run_evidence",
        description="Read one allow-listed evidence file of a run (run log, "
                    "state, ledger, audit). Read-only, truncated at 64 KiB. "
                    "Args: file (required), run_id (optional).",
        input_schema={"type": "object",
                      "properties": {"file": {"type": "string",
                                              "enum": sorted(EVIDENCE_FILES)},
                                     "run_id": {"type": "string"}},
                      "required": ["file"]},
        handler=_tool_read_run_evidence),
    ToolDef(
        name=f"{SERVER_NAME}.index_search",
        description="Ranked shortlist of codebase files for a query (keyword "
                    "IDF + import adjacency — a shortlist ranker, not "
                    "semantic search; R-024). Materialises the shared cache "
                    "at factory/.index/ when the tree changed; read-only "
                    "w.r.t. source. Args: query (required), limit (1-50).",
        input_schema={"type": "object",
                      "properties": {"query": {"type": "string"},
                                     "limit": {"type": "integer",
                                               "minimum": 1, "maximum": 50}},
                      "required": ["query"]},
        handler=_tool_index_search),
)

TOOL_NAMES = frozenset(t.name for t in TOOLS)


# ----------------------------------------------------------------------
# the audit trail — journal-shaped, self-chained, single writer (the server)
# ----------------------------------------------------------------------
class AuditLog:
    """Append-only hash-chained JSONL of MCP calls (one event per call).

    Deliberately NOT the run ledger: the ledger's chain lives in the
    runner's memory and has exactly one writer. This file has exactly one
    writer too (this server process, per run dir), and `ingest_mcp_audit`
    folds it into the ledger at finish time. Torn lines are tolerated on
    read (`read_journal(strict=False)`) — the same discipline as journal.py.
    """

    def __init__(self, run_dir: str) -> None:
        self.run_dir = run_dir
        self.path = os.path.join(run_dir, MCP_AUDIT_NAME)
        self._seq = 0
        self._prev = GENESIS
        if os.path.exists(self.path):
            events = read_journal(self.path, strict=False)
            real = [e for e in events if isinstance(e, dict) and "hash" in e]
            if real:
                self._seq = int(real[-1].get("seq", -1)) + 1
                self._prev = str(real[-1]["hash"] or GENESIS)

    def append(self, **payload) -> dict:
        event = {"seq": self._seq, "ts": _now(), "kind": "mcp_call",
                 "run_id": os.path.basename(self.run_dir),
                 **payload, "prev_hash": self._prev}
        event["hash"] = event_hash(event)
        line = json.dumps(event, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._seq += 1
        self._prev = event["hash"]
        return event


def read_mcp_audit(run_dir: str) -> list[dict]:
    """The audit events of a run (tolerant of a torn tail)."""
    path = os.path.join(run_dir, MCP_AUDIT_NAME)
    if not os.path.exists(path):
        return []
    return [e for e in read_journal(path, strict=False)
            if isinstance(e, dict) and "hash" in e]


def ingest_mcp_audit(log) -> int:
    """Fold a run's MCP audit into its ledger (called by `_finish`).

    One ledger event per MCP call, single-writer (the runner), so the
    ledger chain stays intact and the audit is durably anchored to the
    head hash that gets mirrored onto the ticket. `log` is a RunLog.
    Returns the number of events ingested.
    """
    events = read_mcp_audit(log.dir)
    for event in events:
        log.ledger_event(
            "mcp_call", stage="agent", actor="mcp",
            outcome=event.get("decision"),
            tool=event.get("tool"),
            args_sha=event.get("args_sha"),
            backend=event.get("backend"),
            reasons=event.get("reasons") or [],
            matched=event.get("matched") or [],
            audit_hash=event.get("hash"))
    return len(events)


def write_ticket_snapshot(run_dir: str, tickets) -> str:
    """The ready-ticket queue as of claim time (called by `tick`).

    Metadata only — the claimed ticket's body already reaches the agent
    through the prompt; this is the queue context. Written by the runner
    (single writer) so the MCP server never needs forge credentials, which
    it does not have (the agent env is scrubbed).
    """
    snapshot = [{"number": t.number, "title": t.title,
                 "labels": list(t.labels), "state": t.state,
                 "claimed": i == 0}
                for i, t in enumerate(tickets)]
    os.makedirs(run_dir, exist_ok=True)
    path = os.path.join(run_dir, TICKETS_SNAPSHOT_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return path


# ----------------------------------------------------------------------
# the MCP config document (what `claude --mcp-config` consumes)
# ----------------------------------------------------------------------
def mcp_config_document(policy_dir: str, evidence_dir: str,
                        backend: str = "json", opa_binary: str = "opa",
                        python: str | None = None) -> dict:
    """The claude MCP config that spawns THIS server. Pure and testable."""
    return {"mcpServers": {SERVER_NAME: {
        "command": python or sys.executable,
        "args": ["-m", "factory.runner.mcp", "--stdio",
                 "--policy-dir", policy_dir,
                 "--evidence-dir", evidence_dir,
                 "--backend", backend,
                 "--opa-binary", opa_binary],
    }}}


def write_mcp_config(path: str, policy_dir: str, evidence_dir: str,
                     backend: str = "json", opa_binary: str = "opa",
                     python: str | None = None) -> str:
    """Write the config document atomically; returns the path."""
    doc = mcp_config_document(policy_dir, evidence_dir, backend, opa_binary,
                              python=python)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return path


# ----------------------------------------------------------------------
# the server
# ----------------------------------------------------------------------
class McpServer:
    """JSON-RPC dispatch for the MCP protocol subset we serve.

    `handle_message` is pure apart from the injected seams (policy backend,
    audit sink, run-dir resolution) — every behaviour in the test suite goes
    through it. `serve_stdio` is the thin line loop around it.
    """

    def __init__(self, policy_dir: str, evidence_dir: str | None = None,
                 run_dir: str | None = None, backend_name: str = "json",
                 opa_binary: str = "opa", audit_sink=None,
                 backend=None, on_stderr: Callable[[str], None] | None = None,
                 repo_root: str = "."):
        self.policy_dir = policy_dir
        self.evidence_dir = evidence_dir
        self.run_dir = run_dir
        self.backend_name = backend_name
        self.opa_binary = opa_binary
        #: R-024: the repo the governed index tools see. The server runs as
        #: a child of the agent CLI, i.e. in the worktree — "." is the repo.
        self.repo_root = repo_root
        self._index_store = None
        #: Injectable audit sink: callable(event dict). None = AuditLog on
        #: the resolved run dir. Tests pass a list appender.
        self.audit_sink = audit_sink
        self._backend = backend  # injectable; else built lazily from policy_dir
        self._on_stderr = on_stderr or (lambda msg: print(msg, file=sys.stderr))

    # -- seams -----------------------------------------------------------
    def backend(self):
        """The policy backend, built lazily (json/opa/shadow per profile)."""
        if self._backend is None:
            self._backend = build_policy_backend(
                self.policy_dir, backend=self.backend_name,
                opa_binary=self.opa_binary)
        return self._backend

    def index_store(self) -> IndexStore:
        """The governed codebase index (R-024), built lazily."""
        if self._index_store is None:
            self._index_store = IndexStore(self.repo_root)
        return self._index_store

    def resolve_run_dir(self, run_id: str | None = None) -> str:
        """The run dir this server audits into — explicit, or the latest.

        Resolution happens per call (the runner may start a new run between
        two calls of one server process). `run_id`, when given, must be a
        single path component inside the evidence dir.
        """
        if self.run_dir:
            if not os.path.isdir(self.run_dir):
                raise McpToolError(f"run dir does not exist: {self.run_dir}")
            return self.run_dir
        if run_id is not None:
            if not isinstance(run_id, str) or not run_id:
                raise McpToolError("run_id must be a non-empty string")
            if run_id != os.path.basename(run_id):
                raise McpToolError("run_id must be a single path component")
            candidate = os.path.join(self.evidence_dir or "", run_id)
            if not os.path.isdir(candidate):
                raise McpToolError(f"no such run: {run_id}")
            return candidate
        if not self.evidence_dir or not os.path.isdir(self.evidence_dir):
            raise McpRefused(
                "no audit destination — pass --run-dir or --evidence-dir; "
                "an unlogged tool call is refused (R-023)")
        runs = [os.path.join(self.evidence_dir, name)
                for name in os.listdir(self.evidence_dir)
                if os.path.isdir(os.path.join(self.evidence_dir, name))]
        if not runs:
            raise McpRefused(
                f"no run dirs under {self.evidence_dir} — nothing to audit "
                f"against; an unlogged tool call is refused (R-023)")
        # newest first; mtime, then name as the deterministic tiebreak
        runs.sort(key=lambda p: (os.path.getmtime(p), os.path.basename(p)))
        return runs[-1]

    # -- audit ------------------------------------------------------------
    def _audit(self, tool: str, args: dict, decision,
               extra: dict | None = None) -> dict:
        """Record one call — allowed or denied — into the run's audit chain.

        The destination is the SERVER's run dir (explicit --run-dir, else
        the latest run under --evidence-dir): the audit belongs to the run
        this server process was spawned for, not to whatever run_id a tool
        argument happened to name. Raises OSError/McpRefused when auditing
        is impossible; the caller refuses the call (fail closed — an
        unlogged tool call is not a tool call).
        """
        try:
            args_sha = hashlib.sha256(
                canonical_json(serialize_tool_args(args))).hexdigest()
        except (TypeError, ValueError):
            args_sha = "unserializable"
        event = {
            "tool": tool,
            # the digest IS the redaction: raw args never touch the audit
            "args_sha": args_sha,
            "args_keys": sorted(args.keys()) if isinstance(args, dict) else [],
            "decision": "allow" if decision.allowed else "deny",
            "backend": self.backend_name,
            "reasons": list(decision.reasons),
            "matched": list(decision.matched),
        }
        if extra:
            event.update(extra)
        if self.audit_sink is not None:
            self.audit_sink(event)
            return event
        AuditLog(self.run_dir or self.resolve_run_dir()).append(**event)
        return event

    def _audit_quietly(self, tool: str, args: dict, decision,
                       extra: dict | None = None) -> None:
        """Best-effort audit for paths that are already errors."""
        try:
            self._audit(tool, args, decision, extra=extra)
        except (OSError, McpToolError, McpRefused) as exc:
            self._on_stderr(f"mcp audit failed: {exc}")

    # -- JSON-R ------------------------------------------------------------
    def handle_message(self, msg) -> dict | None:
        """Dispatch one parsed JSON-RPC message; None = no response owed."""
        if not isinstance(msg, dict) or "method" not in msg:
            return _error(msg.get("id") if isinstance(msg, dict) else None,
                          INVALID_REQUEST, "not a JSON-RPC request")
        method = msg.get("method")
        msg_id = msg.get("id")
        notification = "id" not in msg
        if not isinstance(method, str):
            return _error(msg_id, INVALID_REQUEST, "method must be a string")
        try:
            if method == "initialize":
                result = self._initialize(msg.get("params"))
            elif method in ("notifications/initialized",
                            "notifications/cancelled"):
                return None  # notifications never get a response
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [
                    {"name": t.name, "description": t.description,
                     "inputSchema": t.input_schema} for t in TOOLS]}
            elif method == "tools/call":
                if notification:
                    return None  # a call with no id to answer is not a call
                return self._tool_call(msg)
            else:
                if notification:
                    return None
                return _error(msg_id, METHOD_NOT_FOUND,
                              f"unknown method: {method}")
        except McpRefused as exc:
            return _error(msg_id, NO_AUDIT_DESTINATION, str(exc))
        except Exception as exc:  # noqa: BLE001 — the server must not die
            return _error(msg_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        if notification:
            return None
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _initialize(self, params) -> dict:
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions":
                "Foundry's governed factory tools: read-only evidence, "
                "policy questions, the ready-ticket queue. Every call is "
                "policy-evaluated and audit-logged; mutating tools do not "
                "exist here (AG1: a human merges).",
        }

    def _tool_call(self, msg) -> dict | None:
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _error(msg_id, INVALID_PARAMS, "params must be an object")
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _error(msg_id, INVALID_PARAMS,
                          "params.name must be a non-empty string")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return _error(msg_id, INVALID_PARAMS,
                          "params.arguments must be an object")
        tool = next((t for t in TOOLS if t.name == name), None)
        if tool is None:
            # closed set: the tool does not exist, and that is the answer
            return _error(msg_id, INVALID_PARAMS,
                          f"unknown tool: {name!r} — the served set is "
                          f"{sorted(TOOL_NAMES)}")
        # R-023: the PEP runs BEFORE the tool. Denial = JSON-RPC error with
        # the reasons; either way the call is audited.
        try:
            decision = self.backend().evaluate(
                "tool_call", {"tool_name": name, "tool_args": arguments})
        except Exception as exc:  # noqa: BLE001 — no backend, no free pass
            self._audit_quietly(name, arguments, _DENY_ALL,
                                extra={"error": f"backend failed: {exc}"})
            return _error(msg_id, INTERNAL_ERROR,
                          f"policy backend failed closed: {exc}")
        for record in getattr(self._backend, "drain", lambda: [])():
            opa_view = record.get("opa_error") or (record.get("opa") or {}).get("effect")
            self._on_stderr(
                "policy-disagreement (mcp/%s): json=%s vs opa=%s"
                % (name, record["json"]["effect"], opa_view))
        try:
            self._audit(name, arguments, decision)
        except (OSError, McpToolError, McpRefused) as exc:
            return _error(msg_id, NO_AUDIT_DESTINATION,
                          f"audit destination unavailable — the call is "
                          f"refused (an unlogged tool call is not a tool "
                          f"call): {exc}")
        if not decision.allowed:
            return _error(msg_id, POLICY_DENIED,
                          "; ".join(decision.reasons)
                          or "no policy allows this tool call (deny by "
                             "default)",
                          data={"tool": name, "reasons": list(decision.reasons),
                                "matched": list(decision.matched),
                                "decision": decision.as_dict()})
        try:
            outcome = tool.handler(self, arguments)
        except McpToolError as exc:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text",
                                            "text": str(exc)}],
                               "isError": True}}
        except Exception as exc:  # noqa: BLE001 — tool faults are content
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text",
                                            "text": f"{type(exc).__name__}: "
                                                    f"{exc}"}],
                               "isError": True}}
        return {"jsonrpc": "2.0", "id": msg_id,
                "result": {"content": [{"type": "text",
                                        "text": json.dumps(outcome,
                                                           sort_keys=True,
                                                           ensure_ascii=False)}],
                           "isError": False}}


class _DenyAllDecision:
    """The shape `_audit` needs when the backend itself failed."""
    allowed = False
    reasons: tuple = ("policy backend unavailable — failed closed",)
    matched: tuple = ()

    def as_dict(self) -> dict:
        return {"effect": "deny", "reasons": list(self.reasons),
                "obligations": [], "matched": list(self.matched)}


_DENY_ALL = _DenyAllDecision()


def _error(msg_id, code: int, message: str, data=None) -> dict:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


# ----------------------------------------------------------------------
# stdio transport
# ----------------------------------------------------------------------
def serve_stdio(reader: TextIO, writer: TextIO, server: McpServer) -> int:
    """Newline-delimited JSON-RPC loop. Returns the process exit code."""
    for raw in reader:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            writer.write(json.dumps(_error(None, PARSE_ERROR,
                                           "parse error"),
                                    sort_keys=True,
                                    separators=(",", ":")) + "\n")
            writer.flush()
            continue
        response = server.handle_message(msg)
        if response is not None:
            writer.write(json.dumps(response, sort_keys=True,
                                    separators=(",", ":"),
                                    ensure_ascii=False) + "\n")
            writer.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m factory.runner.mcp",
        description="Foundry's governed MCP server (R-023): read-only, "
                    "policy-gated, audit-logged factory tools.")
    parser.add_argument("--stdio", action="store_true",
                        help="serve newline-delimited JSON-RPC on "
                             "stdin/stdout (what claude --mcp-config runs)")
    parser.add_argument("--policy-dir", default="factory/policy",
                        help="policy directory (default: factory/policy)")
    parser.add_argument("--evidence-dir", default=None,
                        help="evidence root; the latest run dir is the "
                             "audit destination unless --run-dir is given")
    parser.add_argument("--run-dir", default=None,
                        help="explicit run dir to audit into")
    parser.add_argument("--backend", choices=("json", "opa", "shadow"),
                        default="json",
                        help="policy backend (the profile's choice)")
    parser.add_argument("--opa-binary", default="opa",
                        help="the opa executable (backend=opa|shadow)")
    parser.add_argument("--repo-root", default=".",
                        help="repo root for foundry.index_search (default: "
                             "the server's cwd — the agent's worktree)")
    parser.add_argument("--write-config", metavar="PATH", default=None,
                        help="write a claude --mcp-config document to PATH "
                             "and exit (no server)")
    args = parser.parse_args(argv)

    if args.write_config:
        path = write_mcp_config(args.write_config,
                                policy_dir=os.path.abspath(args.policy_dir),
                                evidence_dir=os.path.abspath(
                                    args.evidence_dir or "evidence/runs"),
                                backend=args.backend,
                                opa_binary=args.opa_binary)
        print(f"wrote MCP config: {path}")
        return 0
    if not args.stdio:
        print("usage: python3 -m factory.runner.mcp --stdio "
              "[--policy-dir DIR] [--evidence-dir DIR | --run-dir DIR] "
              "[--backend json|opa|shadow] [--opa-binary BIN]\n"
              "   or: --write-config PATH (generate the claude MCP config)",
              file=sys.stderr)
        return 2
    server = McpServer(args.policy_dir, evidence_dir=args.evidence_dir,
                       run_dir=args.run_dir, backend_name=args.backend,
                       opa_binary=args.opa_binary, repo_root=args.repo_root)
    return serve_stdio(sys.stdin, sys.stdout, server)


if __name__ == "__main__":
    sys.exit(main())
