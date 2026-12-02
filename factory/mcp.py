"""Foundry as an MCP server: the tool seam this console's rules already imply.

`python3 -m factory.mcp` speaks the Model Context Protocol over stdio — newline
delimited JSON-RPC 2.0 — so an assistant on the operator's desktop (Jarvis,
Claude Desktop, GG Coder, anything that reads `mcp.json`) can ask what the factory
is doing and start the jobs the console is allowed to start.

Two rules shaped this file:

1. **A tool is not a shell.** The only writing tool is `foundry_job_start`, and it
   takes a *name from `web/jobs.py`* with the same validated parameters the
   browser passes. There is no path, no command, no argv, no way to reach a
   process the registry does not already name. Policy edits are absent on purpose:
   they are a two-step stage → diff → apply because a human is supposed to see
   the diff first.
2. **Nothing here is invented.** Every read tool calls the same `web/data.py`
   function the screens call, so an answer given to an assistant and the number on
   the screen cannot disagree — both are read from evidence on the request.

Failure is loud, never silent: a bad tool name, a parameter outside the whitelist,
an unknown run, a malformed message, and the caller gets an error with the reason.

    python3 -m factory.mcp                 # serve on stdio
    python3 -m factory.mcp --list-tools    # the tool table, as markdown
    python3 -m factory.mcp --call foundry_board
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback

from .web import data, jobs, policyedit

SERVER_NAME = "foundry"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2024-11-05"
RUN_LIMIT = 25
LOG_TAIL = 4000
_ID = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


# ── projections ────────────────────────────────────────────────────────
# Tools return what an operator would read on the screen, not the raw internal
# dicts: no host paths (the console hides them too), no policy objects, no
# unbounded lists.
def _run_row(r: dict) -> dict:
    return {
        "run_id": r["run_id"], "ticket": r["ticket"], "outcome": r["outcome"],
        "rounds": r.get("rounds"), "tokens": r.get("tokens"),
        "cost_usd": r.get("cost_usd"), "journal": r.get("journal"),
        "ledger": r.get("ledger"), "started": r.get("started"),
    }


def board(root: str) -> dict:
    machine = data.machine(root)
    t = machine["totals"]
    rows = machine["board"]["runs"]
    chained = sum(1 for r in rows if r["journal"] == "ok" and r["ledger"] == "ok")
    out = {
        "runs": t["runs"], "done": t["done"], "needs_help": t["needs_help"],
        "stuck": t["stuck"], "gate_pass_rate": t["gate_pass_rate"],
        "spend_usd": t["cost_usd"], "spend_estimated_usd": t["cost_usd_estimated"],
        "tokens": t["tokens"], "broken_evidence": t["broken_evidence"],
        "no_chain": t["without_chain"], "chains_verified": chained,
        "chains_total": len(rows), "unreadable_run_dirs": len(machine["skipped"]),
    }
    # The same grouping the overview draws, so "why is a third of the board
    # stuck" is one call rather than one call per run.
    roll = data.stop_reasons(root)
    out["stop_reasons"] = {
        "total": roll["total"],
        "groups": [{"cause": g["key"], "label": g["label"], "runs": g["count"],
                    "tickets": g["tickets"], "next": g["action"]}
                   for g in roll["groups"]],
    }
    evals_view = data.evals(root)
    if evals_view.get("error"):
        out["evals"] = {"error": evals_view["error"]}
    else:
        tot = evals_view.get("totals") or {}
        out["evals"] = {"solved": tot.get("solved", 0), "cases": tot.get("cases", 0),
                        "drift": evals_view.get("drift") or []}
    return out


def runs(root: str, tab: str = "all", q: str = "", limit: int = RUN_LIMIT) -> dict:
    board_view = data.runs(root)
    rows = board_view["runs"]

    def keep(r: dict) -> bool:
        if tab == "done" and r["outcome"] != "agent-done":
            return False
        if tab == "help" and r["outcome"] != "agent-needs-help":
            return False
        if tab == "nochain" and r["ledger"] == "ok":
            return False
        if q:
            hay = f"{r['run_id']} {r['ticket']} {r['outcome']}".lower()
            if q.lower() not in hay:
                return False
        return True

    matched = [r for r in rows if keep(r)]
    return {"tab": tab, "query": q, "matched": len(matched), "available": board_view["available"],
            "returned": min(len(matched), max(1, min(limit, 100))),
            "runs": [_run_row(r) for r in matched[:max(1, min(limit, 100))]]}


def run(root: str, run_id: str) -> dict:
    detail = data.run_detail(root, run_id)
    if detail is None:
        raise ValueError(f"no such run: {run_id!r}")
    s = detail["summary"]
    return {
        "run_id": run_id, "ticket": s.get("ticket"), "outcome": s.get("outcome"),
        "integrity": s.get("integrity"), "budget": s.get("budget"),
        "stages": s.get("stages", []),
        "steps": [{"seq": st.get("seq"), "kind": st.get("kind"), "stage": st.get("stage"),
                   "what": (st.get("what") or "")[:200], "attention": st.get("attention")}
                  for st in (detail.get("steps") or [])[:40]],
        "ledger_ok": detail.get("ledger_ok"),
        "counts": {"trace": len(detail.get("trace") or []),
                   "artifacts": len(detail.get("artifacts") or []),
                   "ledger_entries": len(detail.get("ledger_entries") or [])},
    }


def gate(root: str) -> dict:
    view = data.gate(root)
    t = data.machine(root)["totals"]
    return {"must_fix": view["must_fix"], "flag": view["flag"],
            "clearing": view["clearing"], "dispositions": view["dispositions"],
            "gate_file_present": view["gate_file_present"],
            "gate_file_sha": view["gate_file_sha"],
            "gate_pass_rate": t["gate_pass_rate"],
            "runs": t["runs"], "done": t["done"]}


def policy(root: str, file: str = "") -> dict:
    if file:
        if not _ID.match(file):
            raise ValueError("a policy file is one of the known names, nothing else")
        text = policyedit.read(root, file)
        return {"file": file, "bytes": len(text), "text": text[:20000]}
    # the same fixed list the editor offers; a name outside it is never read
    files = []
    for name in policyedit.ALLOWED:
        try:
            text = policyedit.read(root, name)
        except Exception:  # noqa: BLE001 - a missing policy file is a fact, not a crash
            continue
        files.append({"file": name, "bytes": len(text)})
    return {"files": files}


def evidence(root: str) -> dict:
    view = data.evidence(root)
    broken = view["broken"]
    return {"verified": view["verified"], "total": len(view["chains"]),
            "broken": [{"run_id": c["run_id"], "problems": c["problems"][:3]}
                       for c in broken[:20]],
            "broken_count": len(broken),
            "sealed": len(view["sealed"]), "live": len(view["live"]),
            "decisions": len(view["decisions"])}


def job_list(root: str) -> dict:
    return {
        "registry": [{"name": s.name, "label": s.label, "why": s.why,
                      "parameter": s.param or None, "mutating": s.mutating}
                     for s in jobs.SPECS],
        "recent": [{"id": m.get("id"), "name": m.get("name"), "status": m.get("status"),
                    "rc": m.get("rc"), "duration": m.get("duration")}
                   for m in jobs.recent(root, limit=10)],
    }


def job_start(root: str, name: str, params: dict | None = None) -> dict:
    allowed = {"profile": {p.get("name", "") for p in data.setup(root)["profiles"]}}
    spec, argv = jobs.resolve(name, params or {}, allowed)   # refuses before anything runs
    job = jobs.start(name, root, params or {}, allowed)
    return {"id": job.id, "name": job.name, "status": job.status,
            "argv": argv, "mutating": spec.mutating,
            "note": "audited in evidence/ui/audit.jsonl; its log is evidence/ui/jobs/"
                    f"{job.id}/log.txt"}


def job_status(root: str, job_id: str) -> dict:
    if not _ID.match(job_id):
        raise ValueError("not a job id")
    meta = jobs.get(root, job_id)
    if meta is None:
        raise ValueError(f"no such job: {job_id!r}")
    log = meta.get("log_text") or ""
    return {"id": meta.get("id"), "name": meta.get("name"), "status": meta.get("status"),
            "rc": meta.get("rc"), "duration": meta.get("duration"),
            "log_tail": log[-LOG_TAIL:]}


# ── the tool table ─────────────────────────────────────────────────────
def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [],
            "additionalProperties": False}


TOOLS: tuple[dict, ...] = (
    {"name": "foundry_board",
     "description": "The session row as data: runs, done, needs help, gate pass rate, "
                    "measured spend, tokens, chain verification and eval results. Read "
                    "from evidence on this call, so it matches the console exactly.",
     "inputSchema": _obj({}), "run": lambda root, a: board(root)},
    {"name": "foundry_runs",
     "description": "The run list, optionally narrowed the way the Runs screen narrows "
                    "it: tab (all, done, help, nochain) and a text query over run id, "
                    "ticket and outcome.",
     "inputSchema": _obj({"tab": {"type": "string", "enum": ["all", "done", "help", "nochain"]},
                          "q": {"type": "string"},
                          "limit": {"type": "integer", "minimum": 1, "maximum": 100}}),
     "run": lambda root, a: runs(root, a.get("tab", "all"), a.get("q", ""),
                                 int(a.get("limit", RUN_LIMIT)))},
    {"name": "foundry_run",
     "description": "One run in full enough to answer 'why did this stop': outcome, both "
                    "hash chains, budget, and the stage list.",
     "inputSchema": _obj({"run_id": {"type": "string"}}, ["run_id"]),
     "run": lambda root, a: run(root, str(a.get("run_id") or ""))},
    {"name": "foundry_gate",
     "description": "The quality gate: severities that must be fixed or may be flagged, "
                    "the dispositions that clear a finding, and the pass rate over runs "
                    "that reached a gate.",
     "inputSchema": _obj({}), "run": lambda root, a: gate(root)},
    {"name": "foundry_policy",
     "description": "The policy files the console can edit, or the text of one of them. "
                    "Read-only: edits are a reviewed two-step in the console and are not "
                    "exposed here.",
     "inputSchema": _obj({"file": {"type": "string"}}),
     "run": lambda root, a: policy(root, str(a.get("file") or ""))},
    {"name": "foundry_evidence",
     "description": "Chain verification across every run on disk: how many ledgers "
                    "verify, which do not and why, plus sealed exports and decisions.",
     "inputSchema": _obj({}), "run": lambda root, a: evidence(root)},
    {"name": "foundry_jobs",
     "description": "The job registry — every write this factory can perform, with what "
                    "each one does and whether it mutates — plus the most recent runs.",
     "inputSchema": _obj({}), "run": lambda root, a: job_list(root)},
    {"name": "foundry_job_start",
     "description": "Start one named job from the registry. The name must be in the "
                    "registry and any parameter must pass the same whitelist the console "
                    "uses; anything else is refused. Audited like a click. Mutating jobs "
                    "write evidence — say what will be written before you call one.",
     "inputSchema": _obj({"name": {"type": "string"},
                          "params": {"type": "object", "additionalProperties": True}},
                         ["name"]),
     "run": lambda root, a: job_start(root, str(a.get("name") or ""),
                                      a.get("params") if isinstance(a.get("params"), dict)
                                      else {})},
    {"name": "foundry_job",
     "description": "The status of one job, with the tail of its log.",
     "inputSchema": _obj({"id": {"type": "string"}}, ["id"]),
     "run": lambda root, a: job_status(root, str(a.get("id") or ""))},
)
TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}


# ── JSON-RPC 2.0 over stdio ────────────────────────────────────────────
def _result(msg_id, result) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _text(payload) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload, indent=2, default=str)}],
            "isError": False}


def handle(message: dict, root: str) -> dict | None:
    """One message in, one message out — or None for a notification."""
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}
    if msg_id is None:                       # notification: initialized, cancelled, …
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _result(msg_id, {
            "protocolVersion": asked if asked in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Foundry: evidence-first software factory. Read tools report what "
                            "the console shows; foundry_job_start runs one named, audited job.",
        })
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [{k: t[k] for k in ("name", "description",
                                                             "inputSchema")}
                                          for t in TOOLS]})
    if method == "tools/call":
        name = str(params.get("name") or "")
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            return _result(msg_id, {"content": [{"type": "text",
                                                 "text": f"no such tool: {name!r}"}],
                                    "isError": True})
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _result(msg_id, {"content": [{"type": "text", "text": "arguments must be "
                                                                        "an object"}],
                                    "isError": True})
        try:
            return _result(msg_id, _text(tool["run"](root, args)))
        except Exception as exc:  # noqa: BLE001 - a tool failing is data, not a crash
            why = str(exc) or exc.__class__.__name__
            return _result(msg_id, {"content": [{"type": "text", "text": f"{name}: {why}"}],
                                    "isError": True})
    return _error(msg_id, -32601, f"method not found: {method}")


def serve(root: str, stdin=None, stdout=None) -> int:
    """Read newline-delimited JSON, answer, repeat. Never writes anything else to
    stdout: one stray print and the client's parser is broken."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            stdout.write(json.dumps(_error(None, -32700, f"parse error: {exc}")) + "\n")
            stdout.flush()
            continue
        try:
            reply = handle(message, root)
        except Exception:  # noqa: BLE001 - a bug here must not kill the session
            traceback.print_exc(file=sys.stderr)
            reply = _error(message.get("id"), -32603, "internal error")
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
    return 0


def tool_table() -> str:
    """The same table as markdown, so the docs cannot drift from the code."""
    lines = ["| Tool | What it answers | Writes |", "|---|---|---|"]
    for tool in TOOLS:
        writes = "yes — audited job" if tool["name"] == "foundry_job_start" else "no"
        first = tool["description"].split(". ")[0].rstrip(".")
        lines.append(f"| `{tool['name']}` | {first} | {writes} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = os.environ.get("FOUNDRY_ROOT", ".")
    if "--root" in argv:
        i = argv.index("--root")
        if i + 1 < len(argv):
            root = argv[i + 1]
            del argv[i:i + 2]
    root = os.path.abspath(root)
    if "--list-tools" in argv:
        print(tool_table())
        return 0
    if "--call" in argv:
        i = argv.index("--call")
        name = argv[i + 1] if i + 1 < len(argv) else ""
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            print(f"no such tool: {name!r}", file=sys.stderr)
            return 2
        rest = argv[i + 2:]
        args = json.loads(rest[0]) if rest else {}
        try:
            print(json.dumps(tool["run"](root, args), indent=2, default=str))
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: {exc}", file=sys.stderr)
            return 1
    return serve(root)


if __name__ == "__main__":
    raise SystemExit(main())
