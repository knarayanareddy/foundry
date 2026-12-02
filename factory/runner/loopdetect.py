"""Per-tool-call loop detection (R-017) — the OpenJCockpit+ "STUCK" rule, ported.

The sim's documented failure (G3): a developer agent looped on identical
`git.list_files`/`read_file` calls for 3600 s and burned 412k tokens; the only
guard was the timeout. The sim's fix: abort the tool loop after **3 identical
calls**, re-prompt, and cap the waste (9.4k of 120k tokens). Foundry's agent
boundary used to hide individual tool calls inside one subprocess — this module
plus `ClaudeAgent`'s opt-in streaming mode (`stream=True`, `--loop-detect`)
makes them visible again:

- `LoopDetector` counts calls by canonical key (`tool name` + sorted-argument
  JSON); the K-th identical call (default K=3) is STUCK. An optional total
  call cap catches slow-burn variety loops the identical rule cannot see.
- `tool_uses_from_event` / `guard_stream` parse the agent CLI's event stream
  **permissively**: unknown or malformed lines are ignored, so a CLI schema
  drift degrades loop detection to *not detecting* — never a false abort, and
  never a dead run. The budget meter (R-014), the stage timeout, and the
  fix-round stall detector keep guarding in that degraded mode; this is named
  in R-017 rather than papered over.
- On STUCK the runner-side contract is unchanged: the agent returns
  `committed=False` with the loop in `notes`, so the existing
  "agent did not commit" gate stops the run — nothing is pushed, and the
  reason lands in the run log, the ledger, and the ticket mirror.

Detection is only as good as the stream it sees: with `stream=False` (the
default — the `stream-json` event schema is not verifiable in an offline
build, so streaming is opt-in until a real run proves the shape) there are no
per-call events and this module stays idle. Stdlib only; pure and unit-
testable with injected line iterables.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

#: The sim's constant (openjcockpit-review-and-prototyping engine.ts): 3
#: identical tool calls -> STUCK.
DEFAULT_MAX_IDENTICAL = 3


@dataclass(frozen=True)
class LoopVerdict:
    stuck: bool
    reason: str = ""
    calls: int = 0
    repeated: tuple[str, int] | None = None  # (canonical call key, count)


class LoopDetector:
    """Counts tool calls; STUCK at `max_identical` identical calls.

    `observe()` is called once per tool_use event seen in the stream. The
    verdict is sticky in the sense that it reports the FIRST rule that fires
    (total cap or identical repetition) — a caller that stops on `stuck` never
    needs to disambiguate.
    """

    def __init__(self, max_identical: int = DEFAULT_MAX_IDENTICAL,
                 max_calls: int | None = None) -> None:
        if max_identical < 2:
            raise ValueError("max_identical must be >= 2 (a single call is not a loop)")
        if max_calls is not None and max_calls < 1:
            raise ValueError("max_calls must be >= 1 or None (unlimited)")
        self.max_identical = max_identical
        self.max_calls = max_calls
        self.counts: dict[str, int] = {}
        self.calls = 0
        self.history: list[str] = []

    # ------------------------------------------------------------------
    @staticmethod
    def call_key(name: str, arguments) -> str:
        """Canonical identity of a call: name + argument JSON, key-sorted.

        `default=str` keeps unserializable argument shapes (rare, but a
        detector that crashes on weird input is worse than one that hashes
        their repr) — the key only needs stability, not round-tripping.
        """
        try:
            payload = json.dumps(arguments, sort_keys=True, separators=(",", ":"),
                                 default=str, ensure_ascii=True)
        except (TypeError, ValueError):
            payload = repr(arguments)
        return f"{name}:{payload}"

    def observe(self, name: str, arguments=None) -> LoopVerdict:
        self.calls += 1
        key = self.call_key(name, arguments)
        self.history.append(key)
        self.counts[key] = self.counts.get(key, 0) + 1
        if self.max_calls is not None and self.calls >= self.max_calls:
            return LoopVerdict(
                True,
                f"tool-call cap reached ({self.max_calls} calls in this stage)",
                self.calls,
            )
        count = self.counts[key]
        if count >= self.max_identical:
            return LoopVerdict(
                True,
                f"STUCK: `{name}` called {count} times with identical arguments",
                self.calls,
                (key, count),
            )
        return LoopVerdict(False, "", self.calls)

    # ------------------------------------------------------------------
    def summary(self, top: int = 3) -> str:
        """A short human-readable repeat profile for run notes."""
        if not self.counts:
            return "no tool calls observed"
        ranked = sorted(self.counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
        parts = [f"{key.split(':', 1)[0]}×{count}" for key, count in ranked]
        return f"{self.calls} tool call(s); top repeats: " + ", ".join(parts)


def tool_uses_from_event(event) -> list[tuple[str, object]]:
    """Extract `(tool_name, arguments)` from one parsed stream event.

    Permissive by contract: the shapes seen in Claude Code-style stream output
    are `{"type": "assistant", "message": {"content": [{"type": "tool_use",
    "name": ..., "input": ...}]}}` plus a couple of top-level variants.
    Anything unrecognized yields `[]` — degradation, not an exception.
    """
    if not isinstance(event, dict):
        return []
    out: list[tuple[str, object]] = []
    content = None
    message = event.get("message")
    if isinstance(message, dict):
        content = message.get("content")
    if content is None:
        content = event.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                out.append((str(block.get("name") or "?"), block.get("input")))
    if not out and event.get("type") == "tool_use" and event.get("name"):
        out.append((str(event["name"]), event.get("input")))
    return out


def guard_stream(lines, detector: LoopDetector, on_call=None) -> tuple[bool, str, int]:
    """Consume raw stream lines; return `(stuck, reason, calls_seen)`.

    Malformed lines are skipped (a torn tail or a non-JSON heartbeat must not
    abort a run). Stops at the first STUCK verdict — the caller kills the
    process, which is the whole point: the sim burned 412k tokens because
    nothing stopped the loop before the timeout.

    `on_call(name, arguments) -> str | None` (plan G1d, R-016/R-023): when
    given, every observed tool call is asked before counting; a non-None
    return is the deny reason and aborts the run exactly like a loop STUCK.
    This is observe-and-abort — the agent CLI executes its own tools; the
    guard cannot pre-effect a call, only stop the run on the next event.
    """
    for raw in lines:
        if not isinstance(raw, str):
            continue
        raw = raw.strip()
        if not raw:
            continue
        try:
            event = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        for name, args in tool_uses_from_event(event):
            if on_call is not None:
                denied = on_call(name, args)
                if denied:
                    return True, f"tool policy denied: {denied} (call: {name})", detector.calls
            verdict = detector.observe(name, args)
            if verdict.stuck:
                return True, verdict.reason, detector.calls
    return False, "", detector.calls
