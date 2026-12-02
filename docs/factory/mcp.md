# Foundry as an MCP server

`python3 -m factory.mcp` is Foundry spoken as the Model Context Protocol: an
assistant on the operator's desktop — Jarvis, Claude Desktop, GG Coder, anything
that reads an `mcp.json` — can ask what the factory is doing and start the jobs
this console is allowed to start. The reasoning behind it is in `jarvis.md`
beside this page.

```json
{
  "mcpServers": {
    "foundry": {
      "command": "python3",
      "args": ["-m", "factory.mcp"],
      "cwd": "/path/to/foundry"
    }
  }
}
```

No dependency, no listener, no network: newline-delimited JSON-RPC 2.0 over stdio.
`FOUNDRY_ROOT` (or `--root`) says which checkout to read; it defaults to the
working directory.

## The tools

| Tool | What it answers | Writes |
|---|---|---|
| `foundry_board` | The session row as data: runs, done, needs help, gate pass rate, measured spend, tokens, chain verification and eval results — plus the stopped runs grouped by cause, with each group's next step | no |
| `foundry_runs` | The run list, optionally narrowed the way the Runs screen narrows it: tab (all, done, help, nochain) and a text query over run id, ticket and outcome | no |
| `foundry_run` | One run in full enough to answer 'why did this stop': outcome, both hash chains, budget, and the stage list | no |
| `foundry_gate` | The quality gate: severities that must be fixed or may be flagged, the dispositions that clear a finding, and the pass rate over runs that reached a gate | no |
| `foundry_policy` | The policy files the console can edit, or the text of one of them | no |
| `foundry_evidence` | Chain verification across every run on disk: how many ledgers verify, which do not and why, plus sealed exports and decisions | no |
| `foundry_jobs` | The job registry — every write this factory can perform, with what each one does and whether it mutates — plus the most recent runs | no |
| `foundry_job_start` | Start one named job from the registry | yes — audited job |
| `foundry_job` | The status of one job, with the tail of its log | no |

Two rules decided every row of that table:

- **A tool is not a shell.** The only tool that changes anything is
  `foundry_job_start`, and its `name` must be a job in the registry in `jobs.py` — the same
  registry the console's buttons come from — with any parameter passing the same
  whitelist the browser passes. There is no argument that becomes a command, a
  path or an argv. A refused call creates no job directory, and the tests check
  that.
- **Nothing is invented.** Every read tool calls the same `data.py` function its
  screen calls, so an answer to an assistant and the number on the screen cannot
  disagree. Where the console hides a host path, the tool hides it too: a JSON
  payload is not the place to publish a filesystem.

Policy edits are deliberately absent. They are a two-step stage → diff → apply
because a human is supposed to see the diff first, and a tool call has no human in
it.

## What a session looks like

```
→ initialize                     {"protocolVersion": "2025-06-18", …}
← {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": …}

→ tools/call  foundry_board
← {"runs": 54, "done": 20, "needs_help": 34, "gate_pass_rate": 0.37,
   "chains_verified": 48, "chains_total": 54, "spend_usd": 0.954,
   "evals": {"solved": 10, "cases": 10, "drift": []},
   "stop_reasons": {"total": 34, "groups": [
     {"cause": "criteria", "label": "No acceptance criteria", "runs": 13,
      "tickets": [8], "next": "Add a `## Acceptance criteria` section to ticket #8, …"},
     …]}}

→ tools/call  foundry_job_start {"name": "kpi"}
← {"id": "20261202-224501-kpi-9f2a", "status": "running", "mutating": false,
   "note": "audited in evidence/ui/audit.jsonl; …"}

→ tools/call  foundry_job {"id": "20261202-224501-kpi-9f2a"}
← {"status": "ok", "rc": 0, "duration": 0.07, "log_tail": "… [exit 0 · ok · 0.07s]"}
```

## Verifying it without a model

```bash
python3 -m factory.mcp --list-tools                  # the table above, from the code
python3 -m factory.mcp --call foundry_board          # one tool, printed
python3 -m factory.mcp --call foundry_job_start '{"name": "evals"}'
python3 -m unittest factory.test.test_mcp -q         # 21 tests, real process, real pipes
```

The tests spawn `python3 -m factory.mcp` as a child and drive it over stdio,
because the failures that matter — a stray print on stdout, a missing newline, a
handshake that never answers — only exist for a process. They check the handshake
and the fallback protocol version, that a notification gets no reply and does not
eat the next call, that exactly one tool can write, every read tool against the
`data.py` function its screen uses, that no tool publishes a host path, and every
refusal: invented job name, parameter outside the whitelist, extra parameter,
unknown run, traversing job id, unknown tool. One test starts a real job and
follows it to its exit, then reads the audit trail to find both its `job.start`
and its `job.finish` line.

## Limits worth knowing

- **stdio only, for now.** Jarvis treats a stdio server as "a command", so it asks
  for *Allow File Edits & Commands* before connecting. An HTTP transport
  (`POST /mcp`) would avoid that prompt at the cost of a listener; it is Phase 2
  in `jarvis.md`.
- **No authentication.** The server is a local process reading a checkout; it has
  no more authority than the person who started it.
- **The log tail is capped at 4KB** and run lists at 100 rows, so a chatty model
  cannot pull a whole evidence tree through a socket.
