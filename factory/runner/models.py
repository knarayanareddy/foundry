"""Model routing as data (R-010 amendment; plan G1c).

Factory.ai routes per task across Claude/GPT/Gemini; Foundry's answer is the
house pattern — a closed JSON table, validated loud at load, resolved by a
pure function, and recorded in provenance so every run stays attributable
(R-010's `agent_version`/`prompt_sha` gain a `model`):

    factory/models/routes.json
      {"routes": [{"stage": "wisdom|build|fix_round",
                   "model": "<claude model id>",
                   "fallback": "<model id>" or absent}]}

`factory/models/rates.json` carries list cost per 1k tokens per model so
`budget.py` can compute `cost_usd` instead of assuming zero when the agent
reports tokens but no cost (the R-014 reported-usage caveat is unchanged —
this only prices what the agent admits to spending). A rate is either a flat
number (blended) or `{"input": x, "output": y}` when the provider prices the
two sides differently; a split rate is always more honest than a blend.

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


#: Keys allowed in a split (`input`/`output`) rate entry.
RATE_KEYS = frozenset({"input", "output"})


def _rate_value(path: str, model: str, side: str, raw) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise RouteError(f"{path}: {side} rate for {model!r} is not a number: {raw!r}") from exc
    if value < 0:
        raise RouteError(f"{path}: {side} rate for {model!r} must be >= 0")
    return value


def load_rates(path: str) -> dict[str, float | dict[str, float]]:
    """`{model: usd_per_1k}` or `{model: {"input": x, "output": y}}`.

    Malformed entries refuse loudly — a typo'd rate must not silently price
    every run at zero, which is the failure mode a lenient loader hides.
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("rates"), dict):
        raise RouteError(f"{path}: expected {{'rates': {{model: usd_per_1k}}}}")
    out: dict[str, float | dict[str, float]] = {}
    for model, rate in data["rates"].items():
        if isinstance(rate, dict):
            unknown = set(rate) - RATE_KEYS
            if unknown:
                raise RouteError(f"{path}: unknown key(s) {sorted(unknown)} in the rate for "
                                 f"{model!r} (valid: {sorted(RATE_KEYS)})")
            if not rate:
                raise RouteError(f"{path}: rate for {model!r} is an empty object")
            out[str(model)] = {side: _rate_value(path, model, side, value)
                               for side, value in rate.items()}
        else:
            out[str(model)] = _rate_value(path, model, "flat", rate)
    return out


def rate_for(model: str | None, rates: dict[str, float | dict]) -> float | dict | None:
    """The rate entry for `model`: exact id first, then the longest prefix.

    Exact-match-only tables silently unprice every pinned run — the agent CLI
    is invoked with a dated id (`claude-sonnet-4-5-20250929`) while the rate
    table names the family (`claude-sonnet-4-5`). Prefixes must fall on a
    segment boundary (`-` or `.`), so `claude-sonnet-4` cannot swallow
    `claude-sonnet-4-5-pro`, and the *longest* matching prefix wins.
    """
    if not model or not rates:
        return None
    if model in rates:
        return rates[model]
    candidates = [key for key in rates
                  if model.startswith(key) and len(model) > len(key)
                  and model[len(key)] in "-."]
    if not candidates:
        return None
    return rates[max(candidates, key=len)]


def _entry_cost(entry: float | dict, input_tokens: int, output_tokens: int) -> float:
    if isinstance(entry, dict):
        return (input_tokens / 1000.0 * float(entry.get("input", 0.0))
                + output_tokens / 1000.0 * float(entry.get("output", 0.0)))
    return (input_tokens + output_tokens) / 1000.0 * float(entry)


#: Where a charge's cost came from. `estimated` is derived from a rate table,
#: never reported by the agent — the evidence says which, so a priced run is
#: never mistaken for a measured one.
COST_REPORTED = "reported"
COST_ESTIMATED = "estimated"
COST_UNPRICED = "unpriced"


def price_usage(usage: dict | None, rates: dict | None,
                model: str | None = None) -> tuple[float | None, str]:
    """`(cost_usd, source)` for one reported-usage dict.

    Order of authority: a cost the agent reported wins (`reported`); otherwise
    a rate-table estimate (`estimated`); otherwise `(None, "unpriced")` — the
    honest answer for a model nobody has priced, and the caller records it
    rather than inventing a number.
    """
    usage = usage or {}
    try:
        reported = float(usage.get("cost_usd") or 0.0)
    except (TypeError, ValueError):
        reported = 0.0
    if reported > 0:
        return round(reported, 6), COST_REPORTED
    entry = rate_for(model or usage.get("model"), rates or {})
    if entry is None:
        return None, COST_UNPRICED
    try:
        tin = max(0, int(usage.get("input_tokens") or 0))
        tout = max(0, int(usage.get("output_tokens") or 0))
    except (TypeError, ValueError):
        return None, COST_UNPRICED
    if tin + tout <= 0:
        return None, COST_UNPRICED
    return round(_entry_cost(entry, tin, tout), 6), COST_ESTIMATED


def cost_for(model: str | None, tokens: int, rates: dict[str, float | dict]) -> float | None:
    """Flat-token estimate for `tokens` on `model`; None when unpriced.

    Kept for callers that only have a token count. Uses the same exact-then-
    prefix lookup as `price_usage`, so a dated model id prices correctly, and
    a split rate is charged as if every token were input (the conservative
    side) — `price_usage` is what the runner uses, because it knows both sides.
    """
    if not model or tokens <= 0:
        return None
    entry = rate_for(model, rates)
    if entry is None:
        return None
    return round(_entry_cost(entry, tokens, 0), 6)
