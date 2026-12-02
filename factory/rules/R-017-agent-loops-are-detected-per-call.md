# R-017 — Agent tool loops are detected per call, not at timeout
- **Source:** the OpenJCockpit+ sim (openjcockpit-review-and-prototyping,
  engine.ts): the "before" failure mode was a developer agent looping on
  identical tool calls to a 3600 s timeout, burning 412k tokens; the sim's fix
  was STUCK at 3 identical calls with waste capped at 9.4k of 120k. Ported
  2026-12-02.
- **Rule:** the agent's tool calls are visible to the factory while they
  happen. In streaming mode (`--loop-detect`, opt-in) each tool_use event in
  the agent's event stream is counted; the K-th identical call (default K=3,
  the sim's constant) or the total per-stage cap is STUCK: the process is
  killed, the run returns `committed=False` with the loop in `notes`, and the
  existing "agent did not commit" gate stops the ticket — nothing is pushed,
  and the reason lands in the run log, the ledger, and the ticket mirror. The
  budget meter (R-014) still records what was spent before the kill.
  Detection degrades honestly: the stream parser is permissive (unknown or
  malformed events are ignored, never fatal), so a CLI schema drift means the
  loop is *not detected* — budget, timeout, and the fix-round stall detector
  keep guarding. Streaming is opt-in until a real run proves the event schema;
  with `stream=False` (the default) there are no per-call events and this
  rule is idle, not bypassed.
- **Enforcement:** `factory/runner/loopdetect.py` (LoopDetector,
  tool_uses_from_event, guard_stream) + `factory/runner/agent.py`
  (ClaudeAgent stream mode, `_run_stream`, `_kill`) + `runner.py`
  (`--loop-detect`, `--loop-max-identical`, `--loop-max-calls`; not-committed
  and uncommitted-fix ledger events).
- **Adoption test:** `factory/runner/test/test_loopdetect.py` (detector
  thresholds; argument-key-order stability; total cap; unserializable
  arguments; permissive parsing of garbage/heartbeats/unknown shapes;
  streaming abort kills the process and returns committed=False; clean stream
  reads the result contract; nonzero exit reported; credential scrubbing on
  the streamed path; invalid loop config fails at construction).
- **Status:** adopted
- **Review:** 2026-12-02
