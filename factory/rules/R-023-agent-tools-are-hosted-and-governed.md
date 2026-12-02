# R-023 — The agent's tool surface is hosted, policy-gated per call, and structurally non-mutating
- **Source:** gap-closure plan 06 (gaps 2a and 6): the deny list (R-003)
  bounds the CLI's own tools but the agent still executes them; the
  OpenJCockpit centralized-tooling pattern (control service fronts every
  tool) plus the APM-fork per-call PEP is the answer. Observe-and-abort
  (G1d) stops a run AFTER a bad call; a hosted tool can refuse BEFORE it.
  Adopted 2026-12-02.
- **Rule:** governed tools live in an MCP server the agent is pointed at,
  never in the agent's own CLI. The served tool set is CLOSED and
  read-only-or-policy-gated — no push, no merge, no write tool EXISTS
  (AG1 structural, the same way `merge_pr -> frozenset()` is): absence,
  not denial, is the guarantee. Every `tools/call` is evaluated through
  the policy engine (`tool_call` action, any R-021 backend) BEFORE
  execution; a denial is a JSON-RPC error carrying the reasons. Every call
  — allowed or denied — is audit-logged (tool name, args SHA-256 digest —
  raw args never touch disk — decision, backend) into the run's
  hash-chained `mcp-audit.jsonl`, folded into the ledger at finish so the
  anchored head hash covers it. Fail closed in both directions: no policy
  backend → internal error, never a free pass; no audit destination → the
  call is refused (an unlogged tool call is not a tool call). The agent's
  own CLI tools stay deny-listed; MCP tools are additive.
- **Enforcement:** `factory/runner/mcp.py` (TOOLS closed set, AuditLog,
  McpServer.handle_message/serve_stdio, write_mcp_config,
  write_ticket_snapshot, ingest_mcp_audit, CLI `--stdio|--write-config`) +
  `agent.build_claude_command(--mcp-config)` + `runner.main()` wiring
  (`mcp_config` profile key; refusal when policy_dir is absent) +
  `runner._execute` observe-and-abort on the streaming path (G1d, the
  interim PEP) + `runner._finish` audit fold + `.gitignore`.
- **Adoption test:** `factory/runner/test/test_mcp.py` (47 tests: protocol
  handshake/notifications/parse errors; the closed set asserted exactly,
  and every served name checked against mutating-tool fragments — AG1
  structural; stdio pipe round-trips; gate allow/deny/backend-failure/
  shadow-drain-on-stderr; the four evidence tools incl. allow-list,
  traversal refusal, 64 KiB truncation, tamper detection; audit chain
  verify/resume/torn-tail/redaction/stable digests; config document + CLI;
  OPA-backend agreement, skip-guarded on `$FOUNDRY_OPA`; runner
  integration — snapshot at tick, audit folded before the finish event,
  chain intact) + `test_agent_routing.py` (`--mcp-config` reaches the
  command).
- **Status:** adopted
- **Review:** 2026-12-02
