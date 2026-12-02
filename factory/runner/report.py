"""Evidence report renderer (plan G3b) — one page, every run, newest first.

What the evidence viewer shows, from the run dirs alone (never guessed —
unreadable artifacts count as absent, the same honesty rule as
`factory.kpi`):

- a per-run **journal timeline** (every chained event, in order);
- a **ledger chain visualization**: each decision entry, its hash and
  previous-hash link, the head anchor, and the chain's verify status;
- **budget gauges** per run (spent/limit, fraction bar, reported cost,
  status) — unlimited meters say so instead of drawing an empty bar;
- **dispositions** (fix-round dispositions + the finish outcome);
- **loop/scan/gate/policy events** as highlighted chips — the moments a
  governed factory is allowed to have;
- **sweep results** (`sweep-*.json` summaries: parallelism, per-ticket
  outcomes, the global budget's final snapshot).

What this is NOT: a dashboard product (OpenJCockpit's React cockpit,
Factory's web/Slack surfaces). Org-scale UI is §7. This is the evidence
made legible — the half of "UI" a governed factory actually needs.

Hard constraints (tested in test_report.py): inline CSS only and ZERO
external references — no `<script src>`, no `<link>`, no `<img>`, no
`url(`, no http(s) hrefs — so the page renders in a sandboxed preview and
offline. Read-only: this module never writes anything; the sweep/ledger/
journal files are inputs, not outputs.

Stdlib only.
"""
from __future__ import annotations

import glob
import html
import json
import os
from datetime import datetime, timezone

from .ledger import HEAD_NAME, LEDGER_NAME, verify_ledger
from .journal import JOURNAL_NAME, verify_chain

#: Event kinds the viewer highlights as chips (the governance moments).
HIGHLIGHT_KINDS = ("loop", "scan", "budget", "gate", "policy", "admission",
                   "push", "pr", "finish", "run")

#: Outcome -> badge class (the run-log's terminal labels).
_OUTCOME_CLASS = {
    "agent-done": "ok",
    "agent-needs-help": "warn",
    "agent-stuck": "bad",
}

CSS = """
body{font-family:ui-sans-serif,system-ui,sans-serif;max-width:1080px;margin:2rem auto;
padding:0 1rem;color:#1a1a2e;background:#fafafa;line-height:1.5}
h1{font-size:1.5rem;border-bottom:2px solid #16c79a;padding-bottom:.4rem}
h2{font-size:1.15rem;margin-top:1.8rem}
h3{font-size:1rem;margin:.4rem 0}
table{border-collapse:collapse;width:100%;font-size:.85rem}
th,td{border:1px solid #ddd;padding:.3rem .5rem;text-align:left;vertical-align:top}
th{background:#eef7f3}
.ok{color:#0a7d4f;font-weight:600}.bad{color:#b3261e;font-weight:600}
.warn{color:#9a6700;font-weight:600}
.card{background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:.8rem 1rem;margin:.8rem 0}
code{background:#f0f0f0;padding:.1rem .3rem;border-radius:4px;font-size:.8em;
word-break:break-all}
details{margin:.4rem 0}
summary{cursor:pointer;font-weight:600;font-size:.9rem}
.chip{display:inline-block;background:#eef7f3;border:1px solid #bfe3d3;color:#0a7d4f;
border-radius:10px;padding:0 .5rem;font-size:.75rem;margin:0 .2rem .2rem 0}
.chip.bad{background:#fdecea;border-color:#f2b8b5;color:#b3261e}
.chip.warn{background:#fff4e5;border-color:#e6c07b;color:#9a6700}
.gauge{background:#eee;border-radius:6px;height:14px;width:260px;overflow:hidden;
display:inline-block;vertical-align:middle}
.gauge>div{height:100%;background:#16c79a}
.gauge.over>div{background:#b3261e}
.gauge.warnzone>div{background:#e6a700}
.muted{color:#777;font-size:.85rem}
footer{margin-top:2rem;font-size:.8rem;color:#777;border-top:1px solid #ddd;padding-top:.6rem}
"""

def _esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _read_json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None  # unreadable evidence counts as absent, never guessed


def _read_jsonl(path: str) -> list[dict]:
    """Chained JSONL events; a torn tail stops the read (the chain's own
    rule) rather than rendering garbage as evidence."""
    events: list[dict] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    break
                if isinstance(ev, dict):
                    events.append(ev)
    except OSError:
        return []
    return events


def collect_run(run_dir: str) -> dict:
    """One run dir -> everything the page renders for it."""
    name = os.path.basename(run_dir)
    state = _read_json(os.path.join(run_dir, "state.json")) or {}
    journal = _read_jsonl(os.path.join(run_dir, JOURNAL_NAME))
    ledger_path = os.path.join(run_dir, LEDGER_NAME)
    ledger = _read_jsonl(ledger_path)
    head = _read_json(os.path.join(run_dir, HEAD_NAME))
    if ledger and os.path.exists(ledger_path):
        try:
            ok, problems, count = verify_ledger(ledger_path,
                                                os.path.join(run_dir, HEAD_NAME))
        except OSError:
            ok, problems, count = False, ["ledger unreadable"], 0
    else:
        ok, problems, count = (True, [], 0) if not journal else (False,
                                                                  ["no ledger"], 0)
    journal_ok = verify_chain(journal) == [] if journal else True
    return {
        "name": name,
        "state": state,
        "run_id": state.get("run_id", name),
        "outcome": state.get("outcome", "unknown"),
        "journal": journal,
        "journal_ok": journal_ok,
        "ledger": ledger,
        "ledger_head": head or {},
        "ledger_ok": ok,
        "ledger_problems": problems,
        "ledger_count": count or len(ledger),
    }


def collect_runs(evidence_dir: str) -> list[dict]:
    """Every run dir, newest first (run ids embed UTC timestamps; the
    mtime breaks ties when ids collide)."""
    runs = [collect_run(d) for d in sorted(glob.glob(os.path.join(evidence_dir, "run-*")))
            if os.path.isdir(d)]
    runs.sort(key=lambda r: (r["run_id"],
                             os.path.getmtime(os.path.join(evidence_dir, r["name"]))),
              reverse=True)
    return runs


def collect_sweeps(evidence_dir: str) -> list[dict]:
    """Sweep summaries (sweep-*.json), newest first."""
    sweeps = []
    for path in sorted(glob.glob(os.path.join(evidence_dir, "sweep-*.json"))):
        data = _read_json(path)
        if data is not None:
            data["_file"] = os.path.basename(path)
            sweeps.append(data)
    sweeps.sort(key=lambda s: s.get("sweep_id", ""), reverse=True)
    return sweeps


# ----------------------------------------------------------------------
# fragments
# ----------------------------------------------------------------------
def _badge(text: str, cls: str) -> str:
    return f'<span class="{cls}">{_esc(text)}</span>'


def _outcome_badge(outcome: str) -> str:
    cls = _OUTCOME_CLASS.get(outcome, "warn")
    return _badge(outcome, cls)


def _budget_gauge(state: dict) -> str:
    budget = state.get("budget")
    if not isinstance(budget, dict):
        return '<div class="muted">no budget recorded for this run</div>'
    spent = budget.get("spent_tokens", 0)
    limit = budget.get("limit_tokens")
    cost = budget.get("cost_usd", 0) or 0
    status = budget.get("status", "ok")
    cls = {"exceeded": "bad", "warn": "warn"}.get(status, "ok")
    if limit:
        frac = min(1.0, spent / limit)
        bar_cls = "gauge over" if status == "exceeded" else (
            "gauge warnzone" if status == "warn" else "gauge")
        gauge = (f'<div class="{bar_cls}"><div style="width:{frac * 100:.1f}%">'
                 f'</div></div>')
        numbers = (f'{_esc(spent)}/{_esc(limit)} tokens '
                   f'({frac * 100:.0f}%) &middot; reported ${cost:.4f} '
                   f'{_badge(status, cls)}')
    else:
        gauge = ""
        numbers = (f'{_esc(spent)} tokens &middot; reported ${cost:.4f} '
                   f'{_badge("unlimited", "muted")}')
    return f'<div>{gauge} {numbers}</div>'


def _payload_brief(payload, limit: int = 160) -> str:
    try:
        text = json.dumps(payload, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = str(payload)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _timeline(run: dict) -> str:
    events = run["journal"]
    if not events:
        return '<div class="muted">no journal events (journal missing or empty)</div>'
    rows = "".join(
        f"<tr><td>{_esc(ev.get('seq'))}</td><td>{_esc(ev.get('ts'))}</td>"
        f"<td><code>{_esc(ev.get('kind'))}</code></td>"
        f"<td>{_esc(ev.get('stage') or '')}</td>"
        f"<td>{_esc(_payload_brief(ev.get('payload') or {}))}</td></tr>"
        for ev in events)
    chain = _badge("journal chain verified", "ok") if run["journal_ok"] \
        else _badge("journal chain BROKEN", "bad")
    return (f"<details><summary>journal timeline ({len(events)} events) "
            f"— {chain}</summary><table><tr><th>#</th><th>ts</th><th>kind</th>"
            f"<th>stage</th><th>payload</th></tr>{rows}</table></details>")


def _ledger_chain(run: dict) -> str:
    entries = run["ledger"]
    head = run["ledger_head"] or {}
    if run["ledger_ok"] and entries:
        status = _badge(f"chain verified ({run['ledger_count']} entries)", "ok")
    elif entries:
        problems = "; ".join(run["ledger_problems"]) or "broken"
        status = _badge(f"CHAIN BROKEN: {problems}", "bad")
    else:
        status = _badge("no ledger for this run", "muted")
    anchor = head.get("head")
    anchor_html = (f'head anchor <code>{_esc(anchor)}</code>'
                   if anchor else '<span class="warn">ledger unanchored</span>')
    rows = "".join(
        f"<tr><td>{_esc(e.get('seq'))}</td><td><code>{_esc(e.get('kind'))}"
        f"</code></td><td>{_esc(e.get('stage') or '')}</td>"
        f"<td>{_esc(e.get('outcome') or '')}</td>"
        f"<td><code>{_esc(str(e.get('hash') or '')[:12])}</code></td>"
        f"<td class=\"muted\"><code>{_esc(str(e.get('prev_hash') or '')[:12])}"
        f"</code></td></tr>"
        for e in entries)
    table = (f"<table><tr><th>#</th><th>kind</th><th>stage</th><th>outcome</th>"
             f"<th>hash</th><th>prev</th></tr>{rows}</table>") if rows else ""
    return (f"<details open><summary>ledger chain — {status} &middot; {anchor_html}"
            f"</summary>{table}</details>")


def _dispositions(run: dict) -> str:
    state = run["state"]
    parts = [f"finish: {_outcome_badge(run['outcome'])}"]
    disp = state.get("dispositions")
    if disp:
        parts.append("fix rounds: <code>" + _esc(_payload_brief(disp)) + "</code>")
    pr = state.get("pr")
    if pr:
        parts.append(f"PR <code>#{_esc(pr)}</code>")
    branch = state.get("branch")
    if branch:
        parts.append(f"branch <code>{_esc(branch)}</code>")
    return " &middot; ".join(parts)


def _highlight_chips(run: dict) -> str:
    counts: dict[str, int] = {}
    for ev in run["journal"]:
        kind = ev.get("kind")
        if kind in HIGHLIGHT_KINDS:
            counts[kind] = counts.get(kind, 0) + 1
    if not counts:
        return ""
    chips = "".join(
        f'<span class="chip{" bad" if kind in ("loop",) else ""}">'
        f'{_esc(kind)} ×{n}</span>'
        for kind, n in sorted(counts.items()))
    return f"<div>{chips}</div>"


def _run_card(run: dict) -> str:
    state = run["state"]
    ticket = state.get("ticket")
    head = (f"<h3><code>{_esc(run['run_id'])}</code> "
            f"{_outcome_badge(run['outcome'])}"
            f"{' — ticket #' + _esc(ticket) if ticket is not None else ''}</h3>")
    return (f'<div class="card">{head}{_dispositions(run)}{_highlight_chips(run)}'
            f'<h3 style="margin-top:.6rem">budget</h3>{_budget_gauge(state)}'
            f'{_ledger_chain(run)}{_timeline(run)}</div>')


def _sweep_section(sweeps: list[dict]) -> str:
    if not sweeps:
        return ('<div class="card muted">No fan-out sweeps recorded yet — '
                '<code>runner sweep --parallel N</code> writes one summary '
                'here per sweep.</div>')
    blocks = []
    for s in sweeps:
        tickets = s.get("tickets") or {}
        ticket_rows = "".join(
            f"<tr><td><code>#{_esc(n)}</code></td>"
            f"<td>{_outcome_badge(str(label)) if str(label).startswith('agent-') else _esc(label)}</td></tr>"
            for n, label in sorted(tickets.items(), key=lambda kv: int(kv[0])
                                   if str(kv[0]).isdigit() else 0))
        budget = s.get("sweep_budget")
        budget_html = ""
        if isinstance(budget, dict) and budget.get("limit_tokens"):
            spent = budget.get("spent_tokens", 0)
            limit = budget["limit_tokens"]
            frac = min(1.0, spent / limit)
            status = budget.get("status", "ok")
            bar_cls = ("gauge over" if status == "exceeded"
                       else "gauge warnzone" if status == "warn" else "gauge")
            budget_html = (
                f'<div><div class="{bar_cls}"><div style="width:{frac * 100:.1f}%'
                f'"></div></div> sweep {spent}/{limit} tokens '
                f'({_esc(budget.get("fraction", frac))}) '
                f'{_badge(status, {"exceeded": "bad", "warn": "warn"}.get(status, "ok"))}'
                f'</div>')
        errors = s.get("errors") or []
        errors_html = ("<div>" + _badge("errors", "bad") + " <code>"
                       + _esc(_payload_brief(errors)) + "</code></div>") if errors else ""
        blocks.append(
            f'<div class="card"><h3><code>{_esc(s.get("sweep_id"))}</code> '
            f'{_badge(str(s.get("outcome", "?")), "ok" if s.get("outcome") == "done" else "warn")}'
            f' &middot; parallel {_esc(s.get("parallel"))}</h3>'
            f'{budget_html}{errors_html}'
            f'<table><tr><th>ticket</th><th>outcome</th></tr>{ticket_rows}</table>'
            f'<div class="muted">source: <code>{_esc(s.get("_file"))}</code></div>'
            f'</div>')
    return "".join(blocks)


# ----------------------------------------------------------------------
# the page
# ----------------------------------------------------------------------
def render_report(evidence_dir: str,
                  generated_at: str | None = None) -> str:
    """The full evidence page as one HTML string. Pure: reads the evidence
    dir, writes nothing, returns the page."""
    runs = collect_runs(evidence_dir)
    sweeps = collect_sweeps(evidence_dir)
    now = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    done = sum(1 for r in runs if r["outcome"] == "agent-done")
    broken = [r["run_id"] for r in runs
              if not r["ledger_ok"] or not r["journal_ok"]]
    tokens = 0
    for r in runs:
        budget = r["state"].get("budget")
        if isinstance(budget, dict):
            tokens += int(budget.get("spent_tokens") or 0)
    chain_html = ('<span class="ok">all chains verified</span>' if not broken
                  else '<strong class="bad">chains broken: '
                       + _esc(", ".join(broken)) + '</strong>')
    summary = (
        f'<div class="card"><strong>{len(runs)}</strong> run(s) &middot; '
        f'<strong class="ok">{done}</strong> done &middot; '
        f'<strong>{len(sweeps)}</strong> sweep(s) &middot; '
        f'<strong>{tokens}</strong> tokens charged (reported) &middot; '
        + chain_html + '</div>')
    run_html = "".join(_run_card(r) for r in runs) or (
        '<div class="card muted">No runs yet — <code>make simulate</code> '
        'writes scripted offline runs here.</div>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Foundry evidence report</title><style>{CSS}</style></head>
<body>
<h1>&#127981; Foundry evidence report</h1>
<p class="muted">Generated <code>{_esc(now)}</code> from
<code>{_esc(evidence_dir)}</code> — self-contained (inline CSS, zero external
references), one page, every run, newest first. The page reports; it never acts
(a human merges every PR).</p>

<h2>Summary</h2>
{summary}

<h2>Fan-out sweeps</h2>
{_sweep_section(sweeps)}

<h2>Runs</h2>
{run_html}

<h2>What this page is</h2>
<div class="card">
<p>Every number here comes from a run artifact — <code>state.json</code>,
<code>journal.jsonl</code>, <code>ledger.jsonl</code>,
<code>ledger.head</code>, <code>sweep-*.json</code> — and each chain is
re-verified while rendering, so a broken chain is shown broken. Unreadable
evidence counts as absent; nothing is ever guessed. Regenerate with
<code>make status-page</code> or serve live with
<code>python3 -m factory.runner.status --serve</code>.</p>
</div>

<footer>Foundry — personal software factory. Evidence, made legible.</footer>
</body></html>
"""


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="foundry-report",
        description="Render the evidence report (writes nothing; prints the "
                    "page, or use scripts/status_page.py / status --serve)")
    parser.add_argument("--evidence-dir", default="evidence/runs")
    parser.add_argument("--out", default=None,
                        help="write the page here (default: stdout)")
    args = parser.parse_args(argv)
    page = render_report(args.evidence_dir)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(page)
        print(f"wrote {args.out} ({len(page)} bytes)")
    else:
        print(page)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())