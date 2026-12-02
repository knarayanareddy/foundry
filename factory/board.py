"""The board — the last N runs, one row each, read from their evidence.

Three views of the same evidence exist for three different questions:

- `factory.kpi` aggregates everything (gate pass rate, fix-round histogram) —
  the trend line, with no per-run detail;
- `factory.runner.report` renders every run in full — the deep dive, one run at
  a time;
- **this** answers the question a buyer or an operator actually opens first:
  *what happened in the last ten runs, what did they cost, and is the evidence
  intact?* One row per run, nothing hidden, nothing estimated silently.

Every row comes from `factory.runner.replay`, so the board inherits its
guarantees: both hash chains are verified before a run is shown, costs are
labelled measured vs estimated, and a run whose evidence does not verify is
marked in the row rather than omitted — a board that quietly hides a broken
run is worse than no board.

Deterministic: same evidence directory in, same bytes out (no clock, no
network, no model). That makes it safe to diff between two commits — "what
changed in the factory this week?" becomes a text diff.

Stdlib only.

Usage:
    python3 -m factory.board                       # markdown, last 10 runs
    python3 -m factory.board --runs 25 --json      # machine-readable
    python3 -m factory.board --html --out evidence/final/runs.html
"""
from __future__ import annotations

import argparse
import glob
import html
import json
import os
import re
import sys

from .runner.replay import ABSENT, BROKEN, ReplayError, load, summary

ROWS = 10
EVIDENCE_DIR = "evidence/runs"


# ----------------------------------------------------------------------
# data
# ----------------------------------------------------------------------
def _fix_rounds(state: dict) -> int:
    """Highest `fix_round_N` the run reached (0 = no fix round was needed).

    Read from the recorded stage names rather than counted from prose: the
    number has to come from evidence, not from a regex over a log line.
    """
    highest = 0
    for stage in (state.get("stages") or {}):
        if not isinstance(stage, str) or not stage.startswith("fix_round_"):
            continue
        try:
            highest = max(highest, int(stage.rsplit("_", 1)[1]))
        except (IndexError, ValueError):
            continue
    return highest


#: The runner's own run ids embed their start time: `run-issue-7-20261201-231025`.
_ID_STAMP = re.compile(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})")


def _order_key(row: dict) -> str:
    """Newest first, as a comparable ISO string (never file mtime).

    `ended`/`started` come from the journal or ledger. Runs that predate the
    chain have neither, so the timestamp is read out of the run id instead —
    mixing raw ids with ISO stamps in one sort key would order `run-issue-9-…`
    above every journaled run, because `r` > `2`.
    """
    stamp = row.get("ended") or row.get("started")
    if stamp:
        return str(stamp)
    match = _ID_STAMP.search(str(row.get("run_id") or ""))
    if match:
        y, mo, d, hh, mm, ss = match.groups()
        return f"{y}-{mo}-{d}T{hh}:{mm}:{ss}"
    return str(row.get("run_id") or "")


def collect(evidence_dir: str = EVIDENCE_DIR, rows: int = ROWS) -> dict:
    """Load, verify and summarise up to `rows` most recent runs."""
    if rows < 1:
        raise ValueError("rows must be >= 1")
    run_ids = sorted(os.path.basename(p) for p in
                     glob.glob(os.path.join(evidence_dir, "*")) if os.path.isdir(p))
    entries: list[dict] = []
    skipped: list[str] = []
    for run_id in run_ids:
        try:
            ev = load(run_id, evidence_dir=evidence_dir)
        except ReplayError as exc:  # unreadable evidence is reported, not hidden
            skipped.append(f"{run_id}: {exc}")
            continue
        s = summary(ev)
        entries.append({
            "run_id": s["run_id"],
            "ticket": s["ticket"],
            "outcome": s["outcome"],
            "stages": s["stages"],
            "rounds": _fix_rounds(ev.state),
            "started": s["started"],
            "ended": s["ended"],
            "duration_seconds": s["duration_seconds"],
            "tokens": s["budget"]["spent_tokens"],
            "limit_tokens": s["budget"]["limit_tokens"],
            "cost_usd": s["budget"]["cost_usd"],
            "cost_usd_estimated": s["budget"]["cost_usd_estimated"],
            "budget_status": s["budget"]["status"],
            "journal": s["integrity"]["journal"],
            "ledger": s["integrity"]["ledger"],
            "ledger_entries": s["integrity"]["ledger_entries"],
            "ledger_head": s["integrity"]["ledger_head"],
            "denials": s["decisions"]["denials"],
            "attention": s["attention"],
        })
    entries.sort(key=_order_key, reverse=True)
    selected = entries[:rows]
    return {
        "rows": len(selected),
        "available": len(entries),
        "skipped": skipped,
        "totals": _totals(selected),
        "runs": selected,
    }


def _totals(rows: list[dict]) -> dict:
    tokens = sum(int(r["tokens"] or 0) for r in rows)
    cost = sum(float(r["cost_usd"] or 0.0) for r in rows)
    estimated = sum(float(r["cost_usd_estimated"] or 0.0) for r in rows)
    done = sum(1 for r in rows if r["outcome"] == "agent-done")
    decided = sum(1 for r in rows
                  if r["outcome"] in ("agent-done", "agent-needs-help", "agent-stuck"))
    return {
        "runs": len(rows),
        "done": done,
        "needs_help": sum(1 for r in rows if r["outcome"] == "agent-needs-help"),
        "stuck": sum(1 for r in rows if r["outcome"] == "agent-stuck"),
        "gate_pass_rate": round(done / decided, 3) if decided else None,
        "tokens": tokens,
        "cost_usd": round(cost, 4),
        "cost_usd_estimated": round(estimated, 4),
        "cost_per_done_run_usd": round(cost / done, 4) if done else None,
        "attention": sum(len(r["attention"]) for r in rows),
        "broken_evidence": sum(1 for r in rows
                               if BROKEN in (r["journal"], r["ledger"])),
        "without_chain": sum(1 for r in rows
                             if r["journal"] == ABSENT and r["ledger"] == ABSENT),
    }


# ----------------------------------------------------------------------
# rendering
# ----------------------------------------------------------------------
def _usd(value: float | None) -> str:
    return f"${value:.2f}" if value is not None else "—"


def _cost_cell(row: dict) -> str:
    cost = float(row["cost_usd"] or 0.0)
    estimated = float(row["cost_usd_estimated"] or 0.0)
    if not cost:
        return "—"
    return f"{_usd(cost)} ({_usd(estimated)} est.)" if estimated else _usd(cost)


def _integrity_cell(row: dict) -> str:
    journal = row["journal"]
    ledger = row["ledger"]
    if BROKEN in (journal, ledger):
        broken = [name for name, verdict in (("journal", journal), ("ledger", ledger))
                  if verdict == BROKEN]
        return f"BROKEN ({', '.join(broken)})"
    if journal == ABSENT and ledger == ABSENT:
        return "no chain"
    return "ok"


def _outcome_cell(row: dict) -> str:
    marker = " !" if row["attention"] else ""
    return f"{row['outcome']}{marker}"


def render_markdown(board: dict) -> str:
    t = board["totals"]
    lines = [
        f"# Runs — last {t['runs']} (of {board['available']} on disk)",
        "",
        f"- Done **{t['done']}** · needs-help **{t['needs_help']}** · stuck **{t['stuck']}** "
        f"· gate pass rate **{'%d%%' % round(t['gate_pass_rate'] * 100) if t['gate_pass_rate'] is not None else 'n/a'}**",
        f"- Cost **{_usd(t['cost_usd'])}** ({_usd(t['cost_usd_estimated'])} estimated from rates) "
        f"· per done run **{_usd(t['cost_per_done_run_usd'])}** · {t['tokens']:,} tokens",
        f"- Evidence: **{t['broken_evidence']}** broken · {t['without_chain']} without a chain "
        f"· {t['attention']} decision(s) flagged for a human",
        "",
        "| run | outcome | rounds | tokens | cost | integrity | ledger head |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in board["runs"]:
        tokens = f"{int(row['tokens']):,}" if row["tokens"] is not None else "—"
        head = (row["ledger_head"] or "")[:10] or "—"
        lines.append(
            f"| `{row['run_id']}` | {_outcome_cell(row)} | {row['rounds']} | {tokens} | "
            f"{_cost_cell(row)} | {_integrity_cell(row)} | `{head}` |")
    if board["skipped"]:
        lines += ["", "**Unreadable evidence (reported, not hidden):**"]
        lines += [f"- {item}" for item in board["skipped"]]
    if t["broken_evidence"]:
        lines += ["", "**A broken chain means the evidence was altered or torn — "
                      "replay that run before trusting it.**"]
    return "\n".join(lines) + "\n"


CSS = (
    "body{font-family:ui-sans-serif,system-ui,sans-serif;max-width:1000px;"
    "margin:2rem auto;padding:0 1rem;color:#1a1a2e;background:#fafafa;line-height:1.5}"
    "h1{font-size:1.4rem;border-bottom:2px solid #16c79a;padding-bottom:.4rem}"
    "table{border-collapse:collapse;width:100%;font-size:.86rem}"
    "th,td{border:1px solid #ddd;padding:.3rem .55rem;text-align:left}"
    "th{background:#eef7f3}"
    "td.num{text-align:right;font-variant-numeric:tabular-nums}"
    ".bad{color:#b00020;font-weight:600}.warn{color:#8a6100}"
    ".muted{color:#666}"
)


def render_html(board: dict) -> str:
    t = board["totals"]
    esc = html.escape

    def cell(value: object, cls: str = "") -> str:
        klass = f' class="{cls}"' if cls else ""
        return f"<td{klass}>{esc(str(value))}</td>"

    rows = []
    for row in board["runs"]:
        integrity = _integrity_cell(row)
        cls = "bad" if integrity.startswith("BROKEN") else ("muted" if integrity == "no chain" else "")
        tokens = f'{int(row["tokens"]):,}' if row["tokens"] is not None else "—"
        rows.append(
            "<tr>"
            + cell(row["run_id"])
            + cell(_outcome_cell(row), "warn" if row["attention"] else "")
            + f'<td class="num">{row["rounds"]}</td>'
            + f'<td class="num">{esc(tokens)}</td>'
            + f'<td class="num">{esc(_cost_cell(row))}</td>'
            + cell(integrity, cls)
            + cell((row["ledger_head"] or "")[:10] or "—")
            + "</tr>")
    body = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        "<title>Foundry — recent runs</title>",
        f"<style>{CSS}</style></head><body>",
        f"<h1>Recent runs — last {t['runs']} of {board['available']}</h1>",
        "<p>",
        f"Done <b>{t['done']}</b> · needs-help <b>{t['needs_help']}</b> · "
        f"stuck <b>{t['stuck']}</b> · gate pass rate "
        f"<b>{'%d%%' % round(t['gate_pass_rate'] * 100) if t['gate_pass_rate'] is not None else 'n/a'}</b><br>",
        f"Cost <b>{esc(_usd(t['cost_usd']))}</b> "
        f"({esc(_usd(t['cost_usd_estimated']))} estimated from rates) · "
        f"per done run <b>{esc(_usd(t['cost_per_done_run_usd']))}</b> · "
        f"{t['tokens']:,} tokens<br>",
        f"Evidence: <b>{t['broken_evidence']}</b> broken · "
        f"{t['without_chain']} without a chain · "
        f"{t['attention']} decision(s) flagged for a human",
        "</p>",
        "<table><thead><tr><th>run</th><th>outcome</th><th>rounds</th><th>tokens</th>"
        "<th>cost</th><th>integrity</th><th>ledger head</th></tr></thead><tbody>",
        *rows,
        "</tbody></table>",
    ]
    if t["broken_evidence"]:
        body.append("<p class='bad'>A broken chain means the evidence was altered or torn — "
                    "replay that run before trusting it.</p>")
    if board["skipped"]:
        body.append("<h2>Unreadable evidence</h2><ul>")
        body += [f"<li>{esc(item)}</li>" for item in board["skipped"]]
        body.append("</ul>")
    body.append("</body></html>")
    return "\n".join(body) + "\n"


def write(path: str, text: str) -> None:
    """Write a page, creating the directory. Never silently overwrites a repo file."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory.board", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", dest="evidence_dir", default=EVIDENCE_DIR)
    parser.add_argument("--runs", type=int, default=ROWS, help=f"how many rows (default {ROWS})")
    parser.add_argument("--json", action="store_true", help="machine-readable (stable keys)")
    parser.add_argument("--html", action="store_true", help="render an HTML page instead of markdown")
    parser.add_argument("--out", default=None, help="write to this path instead of stdout")
    args = parser.parse_args(argv)

    if args.runs < 1:
        print("board: --runs must be >= 1", file=sys.stderr)
        return 2
    try:
        board = collect(args.evidence_dir, args.runs)
    except OSError as exc:  # pragma: no cover - defensive
        print(f"board: cannot read {args.evidence_dir}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        text = json.dumps(board, indent=2, sort_keys=True)
    elif args.html:
        text = render_html(board)
    else:
        text = render_markdown(board)

    if args.out:
        write(args.out, text)
        print(f"board: wrote {args.out} ({board['rows']} run(s), "
              f"{board['totals']['broken_evidence']} broken chain(s))")
    else:
        sys.stdout.write(text)
    # A broken chain is a finding: CI and scripts can gate on it.
    return 1 if board["totals"]["broken_evidence"] else 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
