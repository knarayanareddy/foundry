"""Model routing as data (R-010 amendment; plan G1c).

Factory.ai routes per task across Claude/GPT/Gemini; Foundry's answer is the
house pattern — a closed JSON table, validated loud at load, resolved by a
pure function, and recorded in provenance so every run stays attributable
(R-010's `agent_version`/`prompt_sha` gain a `model`):

    factory/models/routes.json
      {"routes": [{"stage": "wisdom|build|fix_round",
                   "model": "<claude model id>",
                   "fallback": "<model id>" or absent}]}

`factory/models/rates.json` carries reported cost per 1k tokens per model so
`budget.py` can compute `cost_usd` instead of assuming zero when the agent
reports tokens but no cost (the R-014 reported-usage caveat is unchanged —
this only prices what the agent admits to spending).

Rules of the road:
- unknown stage key in the file → `RouteError` at load (closed vocabulary);
- lookup miss at runtime → None (the CLI's own default model) — routing
  widens choice, it never silently downgrades;
- fallback fires at most once per stage (the agent layer enforces this),
  then fails loud;
- no routes file configured → current single-model behaviour, unchanged.

Stdlib only. Pure functions; the agent decides what to do with a model id.
"""
from __future__ import annotations

import json

#: The stages the runner drives an agent through (agent.py's public methods).
STAGES = ("wisdom", "build", "fix_round")

ROUTE_KEYS = frozenset({"stage", "model", "fallback"})


class RouteError(ValueError):
    """Malformed routes/rates file — loud at load, never a silent default."""


def load_routes(path: str) -> "ModelRoutes":
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("routes"), list):
        raise RouteError(f"{path}: expected {{'routes': [...]}}")
    routes: dict[str, dict] = {}
    for entry in data["routes"]:
        if not isinstance(entry, dict):
            raise RouteError(f"{path}: route entry is not an object: {entry!r}")
        unknown = set(entry) - ROUTE_KEYS
        if unknown:
            raise RouteError(f"{path}: unknown route key(s) {sorted(unknown)} "
                             f"(valid: {sorted(ROUTE_KEYS)})")
        stage = entry.get("stage")
        model = entry.get("model")
        if stage not in STAGES:
            raise RouteError(f"{path}: stage {stage!r} not in {STAGES}")
        if not model or not isinstance(model, str):
            raise RouteError(f"{path}: route for {stage!r} needs a non-empty 'model'")
        if stage in routes:
            raise RouteError(f"{path}: duplicate route for stage {stage!r}")
        routes[stage] = dict(entry)
    return ModelRoutes(routes)


class ModelRoutes:
    def __init__(self, routes: dict[str, dict]) -> None:
        self.routes = routes

    def model_for(self, stage: str) -> str | None:
        """The primary model for `stage`; None when unrouted (CLI default)."""
        entry = self.routes.get(stage)
        return str(entry["model"]) if entry else None

    def fallback_for(self, stage: str) -> str | None:
        entry = self.routes.get(stage)
        if not entry:
            return None
        fallback = entry.get("fallback")
        return str(fallback) if fallback else None

    def as_dict(self) -> dict:
        return {"routes": {stage: dict(entry) for stage, entry in self.routes.items()}}


def load_rates(path: str) -> dict[str, float]:
    """`{model: usd_per_1k_tokens}`; malformed entries refuse loudly."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("rates"), dict):
        raise RouteError(f"{path}: expected {{'rates': {{model: usd_per_1k}}}}")
    out: dict[str, float] = {}
    for model, rate in data["rates"].items():
        try:
            value = float(rate)
        except (TypeError, ValueError) as exc:
            raise RouteError(f"{path}: rate for {model!r} is not a number: {rate!r}") from exc
        if value < 0:
            raise RouteError(f"{path}: rate for {model!r} must be >= 0")
        out[str(model)] = value
    return out


def cost_for(model: str | None, tokens: int, rates: dict[str, float]) -> float | None:
    """Reported-cost estimate for `tokens` on `model`; None when unpriced.

    None is the honest answer for an unpriced model — the caller degrades to
    the agent-reported cost (usually zero) and the ledger shows it, rather
    than inventing a number.
    """
    if not model or model not in rates or tokens <= 0:
        return None
    return round(tokens / 1000.0 * rates[model], 6)
