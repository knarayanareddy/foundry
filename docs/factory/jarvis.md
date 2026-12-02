# Jarvis, and what integrating it would mean

**Question:** could [EricTechPro/jarvis](https://github.com/EricTechPro/jarvis) be
integrated as a feature across this build?

**Short answer:** yes — as a **tool seam, not a UI**. Jarvis is a desktop agent
that consumes MCP servers; this console is the only place writes are allowed to
happen. Publish Foundry as an MCP server, and Jarvis becomes a voice-and-chat
front end to the same `jobs` registry and the same evidence. What it cannot be is
a window inside the console: it is a Tauri desktop app, and it is AGPL-3.0.

---

## 1. What it actually is

| | |
|---|---|
| Shape | Tauri 2 desktop app (Rust shell) + a Node 22 sidecar that runs the agent |
| Platforms | macOS, Windows, Linux (beta, X11) |
| Interaction | hold ⌃+⌥ and talk; it answers aloud, and can point, draw and click on screen |
| Models | Gemini Live, Claude, ChatGPT, local models |
| Memory | a "second brain" of local notes |
| Extensibility | **MCP servers** — remote (`https://…`) or local (`command` + `args`) |
| Licence | **AGPL-3.0-only** |
| Size | 122 MB checkout; sidecar pulls the Claude Agent SDK, `@google/genai`, `gg-*` |

The relevant detail is `showcase/tauri/sidecar/mcp.mjs`: connections live in
`~/Jarvis/Data/mcp.json` in the Claude-compatible `{ "mcpServers": {…} }` shape,
support stdio and HTTP/SSE transports, keep keys in a secret store, screen tool
descriptions (`McpToolGuard`), and route every call through `safety.mjs`
(`checkMcpServer`, `checkMcpCall`). A server that runs on the machine needs
**"Allow File Edits & Commands"** switched on; a remote HTTPS server does not.

So Jarvis is a *client* of tool servers. That is the seam.

---

## 2. Three possible shapes

| Shape | What it means | Verdict |
|---|---|---|
| **A. Foundry speaks MCP; Jarvis is a client** | a new `mcp.py` in `factory/`, stdio JSON-RPC, exposing the board, runs, gates, policy and the **named jobs** | **Recommended.** ~250 lines, stdlib only, testable without a browser, no AGPL entanglement |
| **B. Jarvis points at the console** | a page of "where things are" it can read so it can point, draw and click on screen | Cheap (a docs artifact). Do it *after* A, as a skill note |
| **C. Embed the orb in the console** | a Jarvis window inside our HTML | **No.** Desktop-only, Rust/Tauri, AGPL, and it needs a model API key in the page |

Shape A also gets us something the console cannot do on its own: the same tools
work from **any** MCP client (Claude Desktop, GG Coder, Codex), not just Jarvis.

---

## 3. Shape A, concretely

`python3 -m factory.mcp` speaks JSON-RPC 2.0 over stdio (newline-delimited, as the
MCP stdio transport specifies): `initialize`, `tools/list`, `tools/call`, and
`notifications/initialized`. No dependency, no network listener, no shell.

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

### The tools, and why each one is safe

| Tool | Returns | Writes? |
|---|---|---|
| `foundry_board` | runs, done, needs help, gate pass, spend, tokens, evals — the session row as data | no |
| `foundry_runs` | the run list, filtered by tab and query | no |
| `foundry_run` | one run: outcome, stages, both chains, budget | no |
| `foundry_gate` | gate policy, must-fix and flag severities, pass rate | no |
| `foundry_policy` | the policy files, and one file's contents | no |
| `foundry_evidence` | chain verification, sealed exports, decisions | no |
| `foundry_jobs` | the registry, plus recent runs and their exits | no |
| `foundry_job_start` | starts a **named job from the registry** with whitelisted params, returns its id | yes — audited |
| `foundry_job` | status and log tail of one job | no |

The write surface is the point. `foundry_job_start` takes a `name` that must exist
in `factory/web/jobs.py` and parameters that must pass the same whitelist the
console enforces — so the assistant cannot name a command, cannot pass a path, and
cannot reach `sh -c`. Every call lands in `evidence/ui/audit.jsonl` exactly as a
click does, with `actor` naming the caller. **Policy edits stay out**: they are a
two-step stage → diff → apply that exists precisely so a human sees the diff
first, and handing that to a model would delete the safeguard.

### What it buys, in the operator's words

- "What is blocking the gate this morning?" → `foundry_gate` + `foundry_runs`,
  answered with the same numbers the screen shows, because it reads the same
  evidence.
- "Why did run 12 stop for a human?" → `foundry_run`, grounded in the ledger
  rather than in a summary.
- "Simulate three runs and tell me what changed." → `foundry_job_start`, then the
  job log; the console shows the same job running if it is open.
- "Point me at the evidence for ticket 9." → shape B: it can point at the screen.

---

## 4. What it costs, and what to be careful about

| Risk | Detail | Mitigation |
|---|---|---|
| **AGPL-3.0** | Jarvis is AGPL. Consuming an MCP server is a protocol boundary, not a derivative work, and our MCP server stays our code. But *bundling* Jarvis with Foundry, or shipping a modified Jarvis, triggers AGPL obligations for the combination | keep it a separate install the operator brings; never vendor its code; note it in the deployment doc |
| **Model telemetry** | Jarvis sends screen content, notes and prompts to Gemini/Claude/OpenAI unless run with a local model | state it plainly: for a console whose value is that nothing leaves the host, this is a procurement decision, not a technical one |
| **Desktop only** | no browser or server-side Jarvis | shape A is a *tool* seam; the console stays the product |
| **Local command permission** | a stdio server is "a command", so Jarvis asks for "Allow File Edits & Commands" | alternatively expose the same tools over `POST /mcp` (HTTP transport), which avoids that prompt but needs a listener — loopback only, behind the same `X-Foundry-Ui` guard |
| **Prompt injection** | a model that can call tools can be steered by text it reads | the registry whitelist and the audit trail are the containment: worst case is a *named* job with *valid* params, recorded, reversible, visible on the Jobs screen |

---

## 5. Plan, if you want it

**Phase 1 (recommended, ~half a day):** `mcp.py` in `factory/` — stdio JSON-RPC, the six
read tools and the two job tools; a test that spawns the process, performs the
handshake, lists tools, calls each read tool and starts one job against a temp
root (stdio tests are just pipes, so this is genuinely end-to-end); a `mcp.md` page beside this one with the `mcp.json` snippet; a section in `ui.md`.

**Phase 2 (~half a day, optional):** the same tool set over `POST /mcp` (HTTP
transport) so it needs no local-command permission, mounted behind the existing
same-origin guard and bound to loopback.

**Phase 3 (an hour, optional):** a `jarvis-skill.md` beside this page — a short,
factual description of this console (destinations, what each screen answers, the
job names and what they do) that a person can add to Jarvis' second brain so it
points at the right control instead of guessing.

**Not planned:** embedding the orb, or giving the assistant write access to policy
or evidence.

---

## 6. One thing worth saying plainly

The console already has the properties that make an assistant useful: a small,
named, whitelisted write surface; every number traceable to evidence on the
request that rendered it; and an audit line per action. Jarvis does not need to be
trusted — it needs to be *constrained*, and this console is unusually good at
that. That is why shape A is worth doing and shape C is not.
