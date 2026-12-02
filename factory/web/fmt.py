"""Number and state formatting — one place, so two screens cannot disagree."""
from __future__ import annotations

import os

from . import data
from .components import esc, tag


def money(value) -> str:
    if not isinstance(value, (int, float)):
        return "-"
    return f"${value:,.2f}" if abs(value) >= 0.10 else f"${value:.4f}"


def count(value) -> str:
    return f"{value:,}" if isinstance(value, int) else "-"


def pct(value, digits: int = 0) -> str:
    return "-" if value is None else f"{value * 100:.{digits}f}%"


def secs(value) -> str:
    if not isinstance(value, (int, float)):
        return "-"
    if value < 90:
        return f"{value:.1f}s"
    if value < 5400:
        return f"{value / 60:.1f}m"
    return f"{value / 3600:.1f}h"


def ago(ts: str | None) -> str:
    return data._ago(ts)


def outcome_tag(outcome: str) -> str:
    kind = ("ok" if outcome == "agent-done" else
            "warn" if "needs-help" in (outcome or "") else
            "bad" if "stuck" in (outcome or "") else "plain")
    return tag(outcome or "unknown", kind)


def chain_tag(verdict: str) -> str:
    return (tag("verified", "ok") if verdict == "ok" else
            tag("no chain", "plain") if verdict == "absent" else
            tag(verdict.upper(), "bad"))


def pips(machine: dict, evals_view: dict | None = None) -> str:
    t = machine["totals"]
    broken = t.get("broken_evidence") or 0
    chain = ("bad", f"{broken} broken") if broken else ("ok", "chains verified")
    help_pip = ("warn", f"{t['needs_help']} need help") if t["needs_help"] else ("ok", "none waiting")
    eval_pip = ""
    if evals_view and not evals_view.get("error"):
        tot = evals_view.get("totals") or {}
        bad = (tot.get("cases") or 0) - (tot.get("solved") or 0)
        eval_pip = (f'<span class="pip {"bad" if bad else "ok"}"><em></em>'
                    f'evals {tot.get("solved", 0)}/{tot.get("cases", 0)}</span>')
    return (f'<span class="pip {chain[0]}"><em></em>{esc(chain[1])}</span>'
            f'<span class="pip {help_pip[0]}"><em></em>{esc(help_pip[1])}</span>'
            f'{eval_pip}')


def build_stamp(root: str) -> str:
    head_path = os.path.join(root, ".git", "HEAD")
    try:
        with open(head_path, encoding="utf-8") as fh:
            ref = fh.read().strip()
    except OSError:
        return "no git metadata"
    if ref.startswith("ref: "):
        try:
            with open(os.path.join(root, ".git", ref[5:]), encoding="utf-8") as fh:
                ref = fh.read().strip()
        except OSError:
            return "detached"
    return f"<b>{esc(ref[:8])}</b><br>{esc(os.path.basename(root))}"


