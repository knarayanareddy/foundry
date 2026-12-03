# Factory run run-issue-12-20261203-114727

- `2026-12-03T11:47:27+00:00` **claim**: run run-issue-12-20261203-114727 claimed ticket #12
- `2026-12-03T11:47:27+00:00` **investigate**: 2 tool calls observed through the policy guard: 2 allowed, 1 refused. Stopped on: tool policy denied: tool calls are observable; the denies below are defence in depth (R-016/R-023); the agent must not push — the runner pushes (R-004 deny list; policy layer is the second line) (call: Bash) (scripted stream: this run has no live agent)
- `2026-12-03T11:47:27+00:00` **investigate**: 4 JSON-RPC messages to the governed server, 4 answered; audit chain in mcp-audit.jsonl (scripted client: this run has no agent CLI)
- `2026-12-03T11:47:28+00:00` **telemetry**: {"cost_usd": 0.018, "duration_sec": 42.0, "input_tokens": 1200, "model": "simulated", "output_tokens": 340}
- `2026-12-03T11:47:28+00:00` **provenance**: wisdom: agent=stub prompt_sha=2b8ca068688772ab
- `2026-12-03T11:47:28+00:00` **investigate**: open questions: 0
- `2026-12-03T11:47:28+00:00` **budget**: EXCEEDED before build: 1540/1000 tokens
- `2026-12-03T11:47:28+00:00` **finish**: agent-needs-help: budget exhausted before `build`: 1540 tokens charged against a limit of 1000 (reported cost $0.0180). Stopping — nothing further is spent. Raise the profile's token budget or investigate why this run consumed 1540 tokens.
