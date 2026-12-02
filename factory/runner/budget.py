"""Per-run token budget meter (G3) — spend is measured, capped, and recorded.

The OpenJCockpit+ simulation's budget fix (G3) exists because the real
factory's documented failure mode is an agent that loops: 412k tokens burned
against a 3600 s timeout, with no cost meter and no loop detection — the only
guard was the timeout itself. Foundry's agent boundary is per-stage (one
`implement` call is one subprocess), so this meter works at that granularity:

- every `AgentResult.usage` (the R10-lite telemetry contract: `input_tokens`,
  `output_tokens`, optional `cost_usd`) is charged to the run's budget;
- the runner takes a `checkpoint()` BEFORE each agent stage: `exceeded` stops
  the run (`agent-needs-help`, "budget exhausted"), `warn` logs and continues;
- the final snapshot lands in `state.json` and the ledger, so "what did this
  run cost?" is answerable from the artifact alone;
- every charge says where its money came from: `reported` (the agent stated a
  cost), `estimated` (a rate table priced the tokens — see `models.py`) or
  `unpriced` (no rate for that model). A priced run is never presented as a
  measured one, and an unpriced one is visible rather than silently free.

Honest limits, named rather than papered over (R-014):

- **Reported usage only.** An agent that under-reports its tokens is
  under-counted; the meter charges what the contract carries. The ledger
  records the charge, so a sudden drop in reported usage across runs is
  itself visible.
- **No per-tool-call loop detection.** The sim aborts a loop after 3 identical
  tool calls because the sim sees every call. Foundry would have to stream the
  agent's stdout to see them — future work (roadmap R11). What Foundry has
  instead: the per-stage ceiling (a looping agent still burns budget and dies
  at it), the fix-round stall detector (`gates.is_stall`), and the head-moved
  checks.
- **Default is unlimited.** `limit_tokens=None` keeps every existing run
  working; profiles (`deploy/profiles/`) set the ceiling (120k, the sim's
  `BUDGET` constant) where cost matters.

Stdlib only. Pure accounting; no I/O — the runner decides where snapshots go.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from .models import COST_ESTIMATED, COST_REPORTED, COST_UNPRICED

#: Statuses a checkpoint can return.
OK = "ok"
WARN = "warn"
EXCEEDED = "exceeded"

#: The simulation's BUDGET constant (openjcockpit-review-and-prototyping,
#: engine.ts): 120k tokens per run. Profiles adopt it; the runner default is
#: unlimited until a profile or config says otherwise.
SIM_BUDGET_TOKENS = 120_000


@dataclass
class BudgetSnapshot:
    """One point-in-time view of the meter (what state.json/ledger record)."""
    spent_tokens: int = 0
    limit_tokens: int | None = None
    fraction: float | None = None  # spent/limit; None when unlimited
    status: str = OK
    cost_usd: float = 0.0
    cost_usd_estimated: float = 0.0
    charges: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "spent_tokens": self.spent_tokens,
            "limit_tokens": self.limit_tokens,
            "fraction": round(self.fraction, 4) if self.fraction is not None else None,
            "status": self.status,
            "cost_usd": round(self.cost_usd, 6),
            "cost_usd_estimated": round(self.cost_usd_estimated, 6),
            "charges": list(self.charges),
        }


class Budget:
    """Token/cost accounting for one run.

    `charge()` adds a stage's reported usage; `checkpoint()` answers "may this
    stage start?" without spending anything. Usage dicts missing keys degrade
    to zero — a stage that reports no telemetry is invisible to the meter,
    never a crash (the run-log says so; the ledger records what was reported).
    """

    def __init__(self, limit_tokens: int | None = None,
                 warn_fraction: float = 0.8) -> None:
        if limit_tokens is not None and limit_tokens <= 0:
            raise ValueError("limit_tokens must be positive or None (None = unlimited)")
        if not (0 < warn_fraction <= 1):
            raise ValueError("warn_fraction must be in (0, 1]")
        self.limit = limit_tokens
        self.warn_fraction = warn_fraction
        self.spent = 0
        self.cost_usd = 0.0
        self.cost_usd_estimated = 0.0
        self.charges: list[dict] = []
        # R-025 (plan G3a): a sweep fans several runs out at once, and every
        # run charges ITS ceiling plus the shared one — `charge` is a
        # read-modify-write, so it is atomic. Single-run behaviour is
        # unchanged (the lock is uncontended); the race test in test_budget
        # proves concurrent charges sum exactly.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    @staticmethod
    def _usage_tokens(usage: dict | None) -> int:
        if not usage:
            return 0
        try:
            return max(0, int(usage.get("input_tokens") or 0)) + \
                   max(0, int(usage.get("output_tokens") or 0))
        except (TypeError, ValueError):
            return 0  # garbage telemetry charges zero, loudly visible in the log

    @staticmethod
    def _usage_cost(usage: dict | None) -> float:
        if not usage:
            return 0.0
        try:
            return max(0.0, float(usage.get("cost_usd") or 0.0))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _cost_source(usage: dict | None, cost: float) -> str:
        source = (usage or {}).get("cost_source")
        if source in (COST_REPORTED, COST_ESTIMATED, COST_UNPRICED):
            return str(source)
        return COST_REPORTED if cost > 0 else COST_UNPRICED

    def charge(self, usage: dict | None, stage: str) -> BudgetSnapshot:
        """Record one stage's reported usage; returns the new snapshot."""
        tokens = self._usage_tokens(usage)
        cost = self._usage_cost(usage)
        source = self._cost_source(usage, cost)
        with self._lock:
            self.spent += tokens
            self.cost_usd += cost
            if source == COST_ESTIMATED:
                self.cost_usd_estimated += cost
            self.charges.append({"stage": stage, "tokens": tokens,
                                 "cost_usd": cost, "cost_source": source})
            return self.snapshot()

    def checkpoint(self, stage: str) -> tuple[str, BudgetSnapshot]:
        """May `stage` start? Returns `(status, snapshot)`; spends nothing.

        `exceeded` means the ceiling is already spent — the runner must stop,
        not spend more. `warn` means the warn fraction is reached — log and
        continue. Unlimited budgets are always `ok`.
        """
        return self.status(), self.snapshot()

    def status(self) -> str:
        with self._lock:
            return self._status()

    def _status(self) -> str:
        if self.limit is None:
            return OK
        if self.spent > self.limit:
            return EXCEEDED
        if self.spent >= self.warn_fraction * self.limit:
            return WARN
        return OK

    def snapshot(self) -> BudgetSnapshot:
        with self._lock:
            fraction = (self.spent / self.limit) if self.limit else None
            return BudgetSnapshot(
                spent_tokens=self.spent,
                limit_tokens=self.limit,
                fraction=fraction,
                status=self._status(),
                cost_usd=self.cost_usd,
                cost_usd_estimated=self.cost_usd_estimated,
                charges=list(self.charges),
            )

    # ------------------------------------------------------------------
    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        limit = self.limit if self.limit is not None else "∞"
        return f"<Budget {self.spent}/{limit} tokens, {self.status()}>"
