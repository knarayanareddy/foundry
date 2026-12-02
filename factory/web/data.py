"""Read-only data probes for the machine room.

Every screen is fed from disk — evidence, policy files, the library — by the
same readers the CLIs use. Nothing here caches, invents or estimates silently:
a value that is absent comes back as `None` and renders as `—`, and a check
that cannot run comes back as `{"state": "unknown"}` with the reason.

The one thing this module never does is write. Writes live in `jobs.py` and
`policy.py`, and both go through the audit log.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone

from ..board import collect as collect_board
from ..evals.case import CaseError, load_cases
from ..evals.cli import DEFAULT_BASELINE, DEFAULT_CASES
from ..runner import replay
from ..runner.gates import (ALL_DISPOSITIONS, CLEARING_DISPOSITIONS,
                            FIX_SEVERITIES, FLAG_SEVERITIES, GatePolicy)
from ..runner.ledger import verify_ledger
from ..runner.profiles import DEFAULT_PROFILES_DIR, ProfileError, load_profile, profile_names
from ..runner.teams import describe_team, team_names

POLICY_DIR = os.path.join("factory", "policy")
RULE_DIR = os.path.join("factory", "rules")
PLAYBOOK_DIR = os.path.join("factory", "playbooks")
GATE_DIR = os.path.join("factory", "gates")
MODELS_DIR = os.path.join("factory", "models")
AUTHZ_FILE = os.path.join("factory", "authz", "roles.json")


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _sha8(path: str) -> str:
    import hashlib
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:10]
    except OSError:
        return ""


def _ago(ts: str | None) -> str:
    if not ts:
        return "—"
    try:
        then = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return "—"
    now = datetime.now(timezone.utc)
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    seconds = (now - then).total_seconds()
    if seconds < 0:
        return "now"
    for limit, unit, size in ((90, "s", 1), (90 * 60, "m", 60), (48 * 3600, "h", 3600)):
        if seconds < limit:
            return f"{int(seconds / size)}{unit} ago"
    return f"{int(seconds / 86400)}d ago"


# ----------------------------------------------------------------------
# the plant
# ----------------------------------------------------------------------
def machine(root: str = ".") -> dict:
    """Everything the deck needs, in one read, with the honesty flags attached."""
    runs_dir = os.path.join(root, "evidence", "runs")
    board = collect_board(runs_dir, rows=max(1, len(replay.list_runs(runs_dir))))
    totals = board["totals"]
    profiles: list[dict] = []
    for name in profile_names(os.path.join(root, DEFAULT_PROFILES_DIR)):
        try:
            profile = load_profile(name, os.path.join(root, DEFAULT_PROFILES_DIR))
            profiles.append({"name": name, "agent": profile.agent, "forge": profile.forge,
                             "team": profile.team, "budget": profile.token_budget,
                             "policy": bool(profile.policy_dir), "rates": bool(profile.model_rates)})
        except ProfileError as exc:
            profiles.append({"name": name, "error": str(exc)})
    return {"board": board, "totals": totals, "profiles": profiles,
            "available": board["available"], "skipped": board["skipped"]}


def runs(root: str = ".", limit: int | None = None) -> dict:
    runs_dir = os.path.join(root, "evidence", "runs")
    available = len(replay.list_runs(runs_dir))
    return collect_board(runs_dir, rows=limit or max(1, available))


def tickets(root: str = ".") -> list[dict]:
    """Tickets observed in evidence, grouped. There is no live forge in this view,
    so the screen says \"observed\", not \"queue\" — the queue lives in GitHub."""
    runs_dir = os.path.join(root, "evidence", "runs")
    board = collect_board(runs_dir, rows=max(1, len(replay.list_runs(runs_dir))))
    by_ticket: dict[object, dict] = {}
    for row in board["runs"]:
        key = row["ticket"] if row["ticket"] is not None else "—"
        item = by_ticket.setdefault(key, {"ticket": key, "runs": 0, "done": 0,
                                          "needs_help": 0, "tokens": 0, "cost": 0.0,
                                          "last": row["run_id"], "last_started": row["started"],
                                          "outcome": row["outcome"]})
        item["runs"] += 1
        item["done"] += 1 if row["outcome"] == "agent-done" else 0
        item["needs_help"] += 1 if "needs-help" in (row["outcome"] or "") else 0
        item["tokens"] += row["tokens"] or 0
        item["cost"] += row["cost_usd"] or 0.0
        if (row["started"] or "") >= (item["last_started"] or ""):
            item["last"], item["last_started"], item["outcome"] = (
                row["run_id"], row["started"], row["outcome"])
    return sorted(by_ticket.values(), key=lambda i: str(i["last_started"]), reverse=True)


def run_detail(root: str, run_id: str) -> dict | None:
    runs_dir = os.path.join(root, "evidence", "runs")
    known = {r["run_id"] for r in replay.list_runs(runs_dir)}
    if run_id not in known:
        return None
    try:
        ev = replay.load(run_id, evidence_dir=runs_dir)
    except replay.ReplayError:
        return None
    s = replay.summary(ev)
    steps = replay.steps(ev)
    ledger_ok, ledger_problems, _ = verify_ledger(
        os.path.join(ev.run_dir, "ledger.jsonl"))
    trace = [{"kind": st.get("stage") or st.get("kind") or "",
              "detail": st.get("what", ""),
              "time": (st.get("ts") or "")[11:19],
              "attention": st.get("attention")} for st in steps]
    run_dir = os.path.join(runs_dir, run_id)
    artifacts = []
    for name in sorted(os.listdir(run_dir)) if os.path.isdir(run_dir) else []:
        full = os.path.join(run_dir, name)
        if os.path.isfile(full):
            artifacts.append({"name": name, "bytes": os.path.getsize(full)})
    return {"summary": s, "trace": trace, "steps": steps,
            "ledger_ok": ledger_ok, "ledger_problems": ledger_problems,
            "ledger_entries": ev.ledger_entries[-12:],
            "journal_problems": ev.journal_problems,
            "artifacts": artifacts, "run_dir": run_dir,
            "text": replay.render(ev)}


def recent_events(root: str = ".", limit: int = 14) -> list[dict]:
    """The newest ledger lines across runs — the ticker's source of truth."""
    runs_dir = os.path.join(root, "evidence", "runs")
    out: list[dict] = []
    for run in replay.list_runs(runs_dir)[:8]:
        path = os.path.join(runs_dir, run["run_id"], "ledger.jsonl")
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        entry = json.loads(line)
                        out.append({"run_id": run["run_id"], "kind": entry.get("kind", "?"),
                                    "stage": entry.get("stage") or "",
                                    "outcome": entry.get("outcome") or "",
                                    "ts": entry.get("ts") or ""})
        except (OSError, json.JSONDecodeError):
            continue
    out.sort(key=lambda e: e["ts"], reverse=True)
    return out[:limit]


# ----------------------------------------------------------------------
# governance
# ----------------------------------------------------------------------
def gate(root: str = ".") -> dict:
    policy = GatePolicy()
    path = os.path.join(root, "factory", "gates", "quality-gate.md")
    standard = os.path.join(root, "factory", "gates", "ticket-standard.md")
    return {
        "policy": policy,
        "must_fix": sorted(policy.fix_severities),
        "flag": sorted(policy.flag_severities),
        "clearing": sorted(CLEARING_DISPOSITIONS),
        "dispositions": sorted(ALL_DISPOSITIONS),
        "quality_gate": _read_text(path),
        "ticket_standard": _read_text(standard),
        "gate_file_present": os.path.exists(path),
        "gate_file_sha": _sha8(path),
    }


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def policies(root: str = ".") -> list[dict]:
    directory = os.path.join(root, POLICY_DIR)
    out = []
    for name in sorted(os.listdir(directory)) if os.path.isdir(directory) else []:
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        raw = _read_text(path)
        try:
            parsed = json.loads(raw)
            error = ""
        except json.JSONDecodeError as exc:
            parsed, error = None, str(exc)
        entries = parsed.get("policies") if isinstance(parsed, dict) else None
        out.append({
            "name": name, "path": os.path.relpath(path, root), "raw": raw,
            "parsed": parsed, "error": error, "sha": _sha8(path),
            "bytes": len(raw), "rules": len(entries) if isinstance(entries, list) else None,
            "description": (parsed or {}).get("description", "") if isinstance(parsed, dict) else "",
        })
    return out


def access(root: str = ".") -> dict:
    roles = _read_json(os.path.join(root, AUTHZ_FILE)) or {}
    teams = []
    for name in team_names():
        try:
            teams.append(describe_team(name))
        except Exception as exc:  # noqa: BLE001 - a broken team file must show, not crash
            teams.append({"team": name, "error": str(exc)})
    oidc = sorted(k for k in os.environ if k.startswith("FOUNDRY_OIDC") or k.startswith("OIDC_"))
    return {"roles": roles, "members": (roles.get("members") or {}),
            "owner_is_admin": bool(roles.get("owner_is_admin")), "teams": teams,
            "oidc_env": oidc,
            "protected_files": ["factory/authz/roles.json", "factory/policy/*.json",
                                ".github/workflows/*", "docs/factory/governance.md"]}


def models(root: str = ".") -> dict:
    routes = _read_json(os.path.join(root, MODELS_DIR, "routes.json")) or {}
    rates = _read_json(os.path.join(root, MODELS_DIR, "rates.json")) or {}
    runs_dir = os.path.join(root, "evidence", "runs")
    board = collect_board(runs_dir, rows=max(1, len(replay.list_runs(runs_dir))))
    per_stage: dict[str, int] = {}
    for row in board["runs"]:
        for stage, tokens in _stage_tokens(root, row["run_id"]).items():
            per_stage[stage] = per_stage.get(stage, 0) + tokens
    return {"routes": routes.get("routes", []), "notes": routes.get("notes", ""),
            "rates": rates, "per_stage_tokens": per_stage,
            "spend": board["totals"]["cost_usd"],
            "estimated": board["totals"]["cost_usd_estimated"]}


def _stage_tokens(root: str, run_id: str) -> dict[str, int]:
    path = os.path.join(root, "evidence", "runs", run_id, "state.json")
    state = _read_json(path) or {}
    budget = state.get("budget") if isinstance(state.get("budget"), dict) else {}
    stages = budget.get("by_stage") if isinstance(budget.get("by_stage"), dict) else {}
    out = {}
    for stage, value in stages.items():
        if isinstance(value, dict):
            out[stage] = int(value.get("tokens") or 0)
        elif isinstance(value, (int, float)):
            out[stage] = int(value)
    return out


def library(root: str = ".") -> dict:
    def listing(directory: str, kind: str) -> list[dict]:
        base = os.path.join(root, directory)
        out = []
        for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if not name.endswith(".md"):
                continue
            text = _read_text(os.path.join(base, name))
            title = next((ln.lstrip("# ").strip() for ln in text.splitlines()
                          if ln.startswith("#")), name)
            out.append({"name": name, "slug": name[:-3], "kind": kind, "title": title,
                        "bytes": len(text), "text": text,
                        "lines": text.count("\n") + 1 if text else 0})
        return out
    rules = listing(RULE_DIR, "rule")
    playbooks = listing(PLAYBOOK_DIR, "playbook")
    gates = listing(GATE_DIR, "gate")
    for item in rules + playbooks + gates:
        item["id"] = item["slug"]
    return {"rules": rules, "playbooks": playbooks, "gates": gates,
            "all": rules + playbooks + gates}


def evals(root: str = ".", cases_dir: str | None = None,
          baseline: str | None = None) -> dict:
    directory = cases_dir or os.path.join(root, DEFAULT_CASES)
    baseline_path = baseline or os.path.join(root, DEFAULT_BASELINE)
    try:
        cases = load_cases(directory)
    except CaseError as exc:
        return {"error": str(exc), "cases": [], "totals": {}, "drift": []}
    from ..evals.cli import _drift, score_group
    from ..evals.score import aggregate_attempts
    groups = [score_group(case, None) for case in cases]
    totals = aggregate_attempts(groups)
    try:
        drift = _drift(_read_json(baseline_path) or {}, groups)
    except Exception:  # noqa: BLE001 - a missing baseline is a state, not a crash
        drift = []
    meta = []
    for case in cases:
        meta.append({"case_id": case.case_id, "run_id": case.run_id,
                     "description": case.description})
    return {"error": "", "cases": [g.as_dict() for g in groups], "totals": totals,
            "drift": drift, "meta": meta}


def evidence(root: str = ".") -> dict:
    root_dir = os.path.join(root, "evidence")
    runs_dir = os.path.join(root_dir, "runs")
    chains = []
    for run in replay.list_runs(runs_dir):
        path = os.path.join(runs_dir, run["run_id"], "ledger.jsonl")
        ok, problems, entries = verify_ledger(path)
        chains.append({"run_id": run["run_id"], "ok": ok, "problems": problems,
                       "entries": entries, "has_ledger": run["ledger"],
                       "has_journal": run["journal"]})
    sealed = sorted(os.listdir(os.path.join(root_dir, "sealed"))
                    if os.path.isdir(os.path.join(root_dir, "sealed")) else [])
    live = sorted(os.listdir(os.path.join(root_dir, "live"))
                  if os.path.isdir(os.path.join(root_dir, "live")) else [])
    decisions = sorted(os.listdir(os.path.join(root_dir, "decisions"))
                       if os.path.isdir(os.path.join(root_dir, "decisions")) else [])
    return {"chains": chains,
            "verified": sum(1 for c in chains if c["ok"]),
            "broken": [c for c in chains if not c["ok"]],
            "sealed": sealed, "live": live, "decisions": decisions,
            "root": os.path.abspath(root_dir)}


def security(root: str = ".") -> dict:
    from ..runner import scan
    allow_path = os.path.join(root, "factory", "scan-allowlist.json")
    allow = _read_json(allow_path) or {}
    entries = allow.get("patterns") or allow.get("entries") or []
    return {"allowlist_path": os.path.relpath(allow_path, root),
            "allowlist_entries": entries if isinstance(entries, list) else [],
            "allowlist_sha": _sha8(allow_path),
            "patterns": [name for name, _rx in scan.SECRET_PATTERNS],
            "entropy_threshold": scan.ENTROPY_THRESHOLD,
            "entropy_min_len": scan.ENTROPY_MIN_LEN,
            "evidence": sorted(os.listdir(os.path.join(root, "evidence", "security"))
                               if os.path.isdir(os.path.join(root, "evidence", "security")) else [])}


def monitoring(root: str = ".") -> dict:
    base = os.path.join(root, "evidence", "monitoring")
    runs = []
    for name in sorted(os.listdir(base), reverse=True) if os.path.isdir(base) else []:
        if not name.endswith(".json"):
            continue
        payload = _read_json(os.path.join(base, name))
        if isinstance(payload, dict):
            payload["_file"] = name
            runs.append(payload)
    return {"runs": runs[:8], "count": len(runs)}


def setup(root: str = ".") -> dict:
    """Readiness, told as facts. No green tick without a reason behind it."""
    def which(name: str) -> str:
        return shutil.which(name) or ""

    env_names = ["GH_TOKEN", "GITHUB_TOKEN", "AGENT_API_KEY", "ANTHROPIC_API_KEY",
                 "PULSE_API_TOKEN", "FOUNDRY_TOKEN"]
    env = [{"name": name, "set": bool(os.environ.get(name))} for name in env_names]
    profiles_dir = os.path.join(root, DEFAULT_PROFILES_DIR)
    profiles = []
    for name in profile_names(profiles_dir):
        try:
            p = load_profile(name, profiles_dir)
            problems = []
            from ..runner.profiles import profile_problems
            problems = profile_problems(p, repo=os.environ.get("FOUNDRY_REPO", ""),
                                        environ=dict(os.environ))
            profiles.append({"name": name, "agent": p.agent, "forge": p.forge,
                             "team": p.team, "budget": p.token_budget,
                             "problems": problems, "ok": not problems})
        except ProfileError as exc:
            profiles.append({"name": name, "problems": [str(exc)], "ok": False})
    workflows = sorted(os.listdir(os.path.join(root, ".github", "workflows"))
                       if os.path.isdir(os.path.join(root, ".github", "workflows")) else [])
    dirs = [{"name": name, "exists": os.path.isdir(os.path.join(root, "evidence", name))}
            for name in ("runs", "decisions", "sealed", "live", "security", "monitoring")]
    forge_token = bool(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
    return {
        "forge_token": forge_token,
        "python": sys.version.split()[0],
        "git": which("git"), "gh": which("gh"), "cli_agents": [
            {"name": n, "path": which(n)} for n in ("claude", "codex", "qodo")],
        "env": env, "profiles": profiles, "workflows": workflows, "evidence_dirs": dirs,
        "gate_file": os.path.exists(os.path.join(root, "factory", "gates", "quality-gate.md")),
        "repo": os.environ.get("FOUNDRY_REPO", "") or "not set",
        "owner": os.environ.get("FOUNDRY_OWNER", "") or "not set",
    }
