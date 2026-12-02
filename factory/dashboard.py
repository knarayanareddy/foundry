"""Dashboard v1 — one page that answers "is the factory working".

The evidence on disk is already complete and hash-verified; what was missing is
a surface a person can *look at* without reading a runbook. This module is the
view, not a second source of truth: every number is computed from the same
artifacts `factory.board`, `factory.runner.replay` and `factory.evals` read, so
the page cannot drift from the CLI it sits beside.

Routes (served by `factory.runner.status`, read-only, GET/HEAD only):

- `/`                 the dashboard: spend, throughput, integrity, eval health
- `/runs`             every run, one row each (the board, unbounded)
- `/runs/<run_id>`    one run: facts, verified trace, raw evidence links
- `/evals`            the frozen case set, scored now, with baseline drift
- `/report`           the older full evidence report (kept, still useful)
- `/api/board.json`, `/api/evals.json`, `/api/run/<run_id>.json`

Design rules that come from the rest of this repo:

- **Nothing is hidden.** A run whose chains do not verify is shown as broken,
  in red, in its own row — not dropped from the average. Same for a case that
  errors.
- **Nothing is invented.** Costs are labelled measured vs estimated exactly as
  the board does; a metric that is absent renders as `—`, never as `0`.
- **Deterministic.** Same evidence in, same bytes out (no clock in the body, no
  network, no model). Two commits can be diffed with `curl | diff`.
- **Escaped.** Every value goes through `html.escape`; run ids are matched
  against the run list before being read, so a path from a URL never reaches
  the filesystem unvalidated.

Stdlib only.
"""
from __future__ import annotations

import html
import os

from .board import CSS as _BOARD_CSS
from .board import _integrity_cell, _usd, collect as collect_board
from .evals.case import CaseError, load_cases
from .evals.cli import DEFAULT_BASELINE, DEFAULT_CASES, _drift, score_group
from .evals.score import aggregate_attempts
from .runner.replay import (OK, ReplayError, list_runs, load,
                            render as render_trace, summary)

ROWS_HOME = 10

CSS = _BOARD_CSS + (
    "nav a{margin-right:.9rem;font-size:.86rem}"
    "a{color:#0b6e4f}"
    ".cards{display:flex;flex-wrap:wrap;gap:.6rem;margin:1rem 0}"
    ".card{flex:1 1 160px;border:1px solid #ddd;border-left:3px solid #16c79a;"
    "padding:.55rem .7rem;background:#fff}"
    ".card .k{font-size:.72rem;color:#666;text-transform:uppercase;letter-spacing:.04em}"
    ".card .v{font-size:1.15rem;font-variant-numeric:tabular-nums}"
    "pre{background:#fff;border:1px solid #ddd;padding:.7rem;overflow:auto;"
    "font-size:.8rem;line-height:1.35}"
    "h2{font-size:1.05rem;margin-top:1.6rem}"
    ".ok{color:#0b6e4f}.bad{color:#b00020;font-weight:600}"
)


def _esc(value: object) -> str:
    return html.escape(str(value))


def _page(title: str, body: list[str], generated_at: str | None = None) -> str:
    stamp = f'<p class="muted">{_esc(generated_at)} · live view, nothing cached</p>' if generated_at else ""
    return "\n".join([
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>Foundry — {_esc(title)}</title>",
        f"<style>{CSS}</style></head><body>",
        '<nav><a href="/">dashboard</a><a href="/runs">runs</a>'
        '<a href="/evals">evals</a><a href="/report">full report</a>'
        '<a href="/api/board.json">json</a></nav>',
        f"<h1>{_esc(title)}</h1>",
        stamp,
        *body,
        "</body></html>",
    ])


# ----------------------------------------------------------------------
# data
# ----------------------------------------------------------------------
def eval_view(cases_dir: str = DEFAULT_CASES,
              baseline: str | None = DEFAULT_BASELINE) -> dict:
    """Score the frozen cases now. Read-only, deterministic, no model calls."""
    try:
        cases = load_cases(cases_dir)
    except CaseError as exc:
        return {"error": str(exc), "cases": [], "totals": {}}
    groups = [score_group(case, None) for case in cases]
    totals = aggregate_attempts(groups)
    drift: list[str] = []
    if baseline:
        try:
            from .evals.cli import _load_baseline
            drift = _drift(_load_baseline(baseline), groups)
        except Exception:  # noqa: BLE001 - a missing baseline is not an error here
            drift = []
    return {"error": "", "cases": [g.as_dict() for g in groups],
            "totals": totals, "drift": drift}


def board_view(evidence_dir: str = "evidence", rows: int | None = None) -> dict:
    """`collect_board` takes the *runs* directory, despite its parameter name."""
    runs_dir = os.path.join(evidence_dir, "runs")
    available = len(list_runs(runs_dir))
    return collect_board(runs_dir, rows=rows or max(1, available))


def run_view(evidence_dir: str, run_id: str) -> dict | None:
    """Facts + trace for one run, or None when the id is not a run on disk.

    The id is compared against the real run list *before* any path is built:
    a URL segment never becomes a path component on its own.
    """
    runs_dir = os.path.join(evidence_dir, "runs")
    if run_id not in {os.path.basename(r["run_id"]) for r in list_runs(runs_dir)}:
        return None
    try:
        ev = load(run_id, evidence_dir=runs_dir)
    except ReplayError:
        return None
    return {"run_id": run_id, "summary": summary(ev), "trace": render_trace(ev)}


# ----------------------------------------------------------------------
# renderers
# ----------------------------------------------------------------------
def _card(label: str, value: str, cls: str = "") -> str:
    klass = f' class="v {cls}"' if cls else ' class="v"'
    return (f'<div class="card"><div class="k">{_esc(label)}</div>'
            f"<div{klass}>{value}</div></div>")


def _integrity(board: dict) -> tuple[str, str]:
    broken = board["totals"]["broken_evidence"]
    without = board["totals"]["without_chain"]
    if broken:
        return f"{broken} broken", "bad"
    if without:
        return f"{without} without a chain", "warn"
    return "all chains verified", "ok"


def render_home(board: dict, evals: dict, generated_at: str | None = None) -> str:
    t = board["totals"]
    integrity, integrity_cls = _integrity(board)
    et = evals.get("totals") or {}
    cases_total = len(evals.get("cases") or [])
    cases_ok = sum(1 for c in evals.get("cases") or [] if c["pass_at_k"])
    gate = t["gate_pass_rate"]
    cards = [
        _card("runs on the board", f"{board['rows']} of {board['available']}"),
        _card("done", str(t["done"])),
        _card("needs help", str(t["needs_help"]), "warn" if t["needs_help"] else ""),
        _card("gate pass rate", "n/a" if gate is None else f"{round(gate * 100)}%"),
        _card("measured spend", _esc(_usd(t["cost_usd"]))),
        _card("per done run", _esc(_usd(t["cost_per_done_run_usd"]))),
        _card("tokens charged", f"{t['tokens']:,}"),
        _card("evidence", _esc(integrity), integrity_cls),
        _card("evals", f"{cases_ok}/{cases_total} cases" if cases_total else "—",
              "" if cases_ok == cases_total else "warn"),
    ]
    body = [f'<div class="cards">{"".join(cards)}</div>']

    if evals.get("error"):
        body.append(f'<p class="bad">evals: {_esc(evals["error"])}</p>')
    elif evals.get("drift"):
        body.append('<p class="warn">eval baseline drift: '
                    + _esc("; ".join(evals["drift"])) + "</p>")

    body.append("<h2>Recent runs</h2>")
    body.append(_runs_table(board, link_prefix="/runs/", limit=ROWS_HOME))
    body.append('<p class="muted">'
                + _esc(f"{board['available']} run(s) on disk"
                       + (f", {len(board['skipped'])} unreadable: " + "; ".join(board["skipped"])
                          if board["skipped"] else ""))
                + "</p>")

    if cases_total:
        body.append("<h2>Eval cases</h2>")
        body.append(_evals_table(evals))
    return _page("Foundry — factory dashboard", body, generated_at)


def _runs_table(board: dict, link_prefix: str = "", limit: int | None = None) -> str:
    rows = board["runs"][:limit] if limit else board["runs"]
    if not rows:
        return '<p class="muted">No runs yet — <code>make simulate</code>.</p>'
    out = ['<table><tr><th>run</th><th>outcome</th><th>rounds</th><th>tokens</th>'
           "<th>cost</th><th>evidence</th></tr>"]
    for row in rows:
        verdict = _integrity_cell(row)
        if verdict.startswith("BROKEN"):
            chain = f'<span class="bad">{_esc(verdict)}</span>'
        elif verdict == "no chain":
            chain = '<span class="muted">no chain</span>'
        else:
            chain = '<span class="ok">verified</span>'
        outcome = _esc(row["outcome"]) + (" ⚑" if row["attention"] else "")
        cost = _usd(row["cost_usd"]) if row["cost_usd"] is not None else "—"
        if row["cost_usd_estimated"] and not row["cost_usd"]:
            cost = f"~{_usd(row['cost_usd_estimated'])}"
        run_cell = (f'<a href="{_esc(link_prefix + row["run_id"])}">{_esc(row["run_id"])}</a>'
                    if link_prefix else _esc(row["run_id"]))
        tokens = f"{row['tokens']:,}" if isinstance(row["tokens"], int) else "—"
        out.append(
            f"<tr><td>{run_cell}</td><td>{outcome}</td>"
            f'<td class="num">{row["rounds"]}</td>'
            f'<td class="num">{tokens}</td>'
            f'<td class="num">{_esc(cost)}</td><td>{chain}</td></tr>')
    out.append("</table>")
    return "".join(out)


def _evals_table(evals: dict) -> str:
    out = ['<table><tr><th>case</th><th>result</th><th>tokens</th><th>cost</th>'
           "<th>fix rounds</th></tr>"]
    for case in evals["cases"]:
        attempts = case.get("attempts") or [{}]
        first = attempts[0]
        metrics = first.get("metrics") or {}
        failed = [c["name"] for c in first.get("checks") or [] if c["status"] == "fail"]
        tokens = metrics.get("tokens")
        rounds = metrics.get("fix_rounds")
        if case["pass_at_k"] and not failed:
            result = '<span class="ok">pass</span>'
        elif case["pass_at_k"]:
            result = ('<span class="warn">pass at a later attempt</span>')
        else:
            result = f'<span class="bad">fail: {_esc(", ".join(failed) or first.get("error") or "no attempts")}</span>'
        out.append(
            f'<tr><td>{_esc(case["case"])}</td><td>{result}</td>'
            f'<td class="num">{f"{tokens:,}" if isinstance(tokens, int) else "—"}</td>'
            f'<td class="num">{_esc(_usd(metrics.get("cost_usd")))}</td>'
            f'<td class="num">{rounds if isinstance(rounds, int) else "—"}</td></tr>')
    t = evals.get("totals") or {}
    out.append(
        "<tr><th>total</th><th>"
        + _esc(f"pass@1 {t.get('pass_at_1', 0):.0%} · pass@k {t.get('pass_at_k', 0):.0%}")
        + "</th><th class=\"num\">"
        + _esc(f"{t.get('tokens', 0):,}")
        + "</th><th class=\"num\">"
        + _esc(_usd(t.get("cost_usd")))
        + "</th><th></th></tr>")
    out.append("</table>")
    return "".join(out)


def render_runs(board: dict, generated_at: str | None = None) -> str:
    body = [f'<p class="muted">{board["rows"]} shown of {board["available"]} on disk.</p>',
            _runs_table(board, link_prefix="/runs/")]
    return _page("Runs", body, generated_at)


def render_run(view: dict, generated_at: str | None = None) -> str:
    s = view["summary"]
    run_dir = s["run_id"]
    integrity = s["integrity"]
    journal_ok = integrity["journal"] == OK
    ledger_ok = integrity["ledger"] == OK
    cards = [
        _card("outcome", _esc(s["outcome"])),
        _card("ticket", _esc(s["ticket"] or "—")),
        _card("stages", str(len(s["stages"]))),
        _card("tokens", f"{s['budget']['spent_tokens']:,}"),
        _card("cost", _esc(_usd(s["budget"]["cost_usd"]))
              + (' <span class="muted">est.</span>' if s["budget"].get("cost_usd_estimated") else "")),
        _card("journal", "verified" if journal_ok else _esc(integrity["journal"]),
              "ok" if journal_ok else "bad"),
        _card("ledger", "verified" if ledger_ok else _esc(integrity["ledger"]),
              "ok" if ledger_ok else "bad"),
        _card("decisions flagged", str(s["decisions"]["denials"])),
    ]
    body = [f'<div class="cards">{"".join(cards)}</div>',
            '<p class="muted">raw: '
            f'<a href="/evidence/runs/{_esc(run_dir)}/journal.jsonl">journal.jsonl</a> · '
            f'<a href="/evidence/runs/{_esc(run_dir)}/ledger.jsonl">ledger.jsonl</a> · '
            f'<a href="/evidence/runs/{_esc(run_dir)}/run.log">run.log</a> · '
            f'<a href="/api/run/{_esc(run_dir)}.json">json</a></p>',
            "<h2>Trace</h2>",
            f"<pre>{_esc(view['trace'])}</pre>"]
    return _page(f"Run {run_dir}", body, generated_at)


def render_evals(evals: dict, generated_at: str | None = None) -> str:
    if evals.get("error"):
        return _page("Evals", [f'<p class="bad">{_esc(evals["error"])}</p>'], generated_at)
    t = evals["totals"]
    body = ['<div class="cards">',
            _card("cases", str(len(evals["cases"]))),
            _card("pass@1", f"{t.get('pass_at_1', 0):.0%}"),
            _card("pass@k", f"{t.get('pass_at_k', 0):.0%}"),
            _card("solved", f"{t.get('solved', '—')}/{t.get('cases', '—')}"),
            _card("tokens", f"{t.get('tokens', 0):,}"),
            _card("cost", _esc(_usd(t.get("cost_usd")))),
            "</div>"]
    if evals.get("drift"):
        body.append('<p class="warn">baseline drift: ' + _esc("; ".join(evals["drift"])) + "</p>")
    else:
        body.append('<p class="ok">no baseline drift</p>')
    body.append(_evals_table(evals))
    body.append('<p class="muted">Scored live from the frozen case files — the same code '
                '<code>make eval</code> runs. Wall-clock is reported, never scored: these '
                "runs are simulated, and scoring a 0.1 s duration would be theatre.</p>")
    return _page("Eval cases", body, generated_at)
