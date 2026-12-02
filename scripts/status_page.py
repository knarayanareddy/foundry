"""Generate the self-contained factory pages.

Inputs (all optional, degrading gracefully):
- evidence/runs/*/state.json + run-log.md  (via factory.kpi)
- evidence/monitoring/*.json               (latest synthetic check)

Outputs (both inline CSS only — no external resources, preview-safe):
- evidence/final/status.html — the KPI page (runs table, monitoring);
- evidence/report.html       — the G3b evidence report: per-run journal
  timelines, ledger chain visualization with verify status, budget gauges,
  dispositions, loop/scan chips, fan-out sweep results (plan-06 G3b; the
  renderer lives in factory.runner.report so `status --serve` shares it).
"""
from __future__ import annotations

import argparse
import json
import glob
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from factory.kpi import collect  # noqa: E402
from factory.runner.report import render_report  # noqa: E402

OUT_DIR = "evidence/final"
OUT_PATH = os.path.join(OUT_DIR, "status.html")
REPORT_PATH = "evidence/report.html"
RUNS_DIR = "evidence/runs"
MONITOR_DIR = "evidence/monitoring"

CSS = """
body{font-family:ui-sans-serif,system-ui,sans-serif;max-width:880px;margin:2rem auto;
padding:0 1rem;color:#1a1a2e;background:#fafafa;line-height:1.5}
h1{font-size:1.5rem;border-bottom:2px solid #16c79a;padding-bottom:.4rem}
h2{font-size:1.1rem;margin-top:1.6rem}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{border:1px solid #ddd;padding:.35rem .6rem;text-align:left}
th{background:#eef7f3}
.ok{color:#0a7d4f;font-weight:600}.bad{color:#b3261e;font-weight:600}
.card{background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:.8rem 1rem;
margin:.6rem 0}
code{background:#f0f0f0;padding:.1rem .3rem;border-radius:4px;font-size:.85em}
footer{margin-top:2rem;font-size:.8rem;color:#777;border-top:1px solid #ddd;padding-top:.6rem}
"""


def _html_escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _kpi_table(k: dict) -> str:
    rows = "".join(
        f"<tr><td><code>{_html_escape(r['run_id'])}</code></td>"
        f"<td>{_html_escape(r['outcome'])}</td>"
        f"<td>{', '.join(map(str, r['fix_rounds'])) or '—'}</td>"
        f"<td>{r['max_findings_seen']}</td></tr>"
        for r in k["runs"])
    return (
        "<table><tr><th>run</th><th>outcome</th><th>fix rounds</th>"
        f"<th>max findings</th></tr>{rows}</table>")


def _latest_monitor(monitor_dir: str = MONITOR_DIR) -> dict | None:
    paths = sorted(glob.glob(os.path.join(monitor_dir, "*.json")))
    if not paths:
        return None
    try:
        with open(paths[-1], encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _monitor_card(m: dict | None) -> str:
    if not m:
        return '<div class="card">No synthetic-monitor records yet.</div>'
    cls = "ok" if m.get("ok") else "bad"
    checks = " · ".join(
        f"{'✓' if c['ok'] else '✗'} {_html_escape(c['name'])}" for c in m.get("checks", []))
    return (
        f'<div class="card"><span class="{cls}">{m.get("passed", "?")}/'
        f'{m.get("total", "?")} checks passed</span> — mode '
        f'<code>{_html_escape(str(m.get("mode", "?")))}</code> at '
        f'<code>{_html_escape(str(m.get("checked_at", "?")))}</code><br>'
        f'<small>{checks}</small></div>')


def build(runs_dir: str = RUNS_DIR, monitor_dir: str = MONITOR_DIR) -> str:
    k = collect(runs_dir)
    mon = _latest_monitor(monitor_dir)
    t = k["telemetry"]
    pass_rate = (f"{k['gate_pass_rate'] * 100:.0f}%"
                 if k["gate_pass_rate"] is not None else "n/a")
    help_rate = (f"{k['human_intervention_rate'] * 100:.0f}%"
                 if k["human_intervention_rate"] is not None else "n/a")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Foundry status</title><style>{CSS}</style></head>
<body>
<h1>🏭 Foundry status</h1>
<p>Generated <code>{now}</code> — self-contained (inline CSS only), from
<code>evidence/runs/</code> and <code>evidence/monitoring/</code>.</p>

<h2>Factory runs</h2>
<div class="card">
<strong>{k['total_runs']}</strong> run(s) ·
gate pass rate <strong>{pass_rate}</strong> ·
human-intervention rate <strong>{help_rate}</strong> ·
findings <strong>{k['findings_total']}</strong> ·
telemetry <strong>{t['input_tokens']} in / {t['output_tokens']} out tokens,
${t['cost_usd']}</strong>
</div>
{_kpi_table(k)}

<h2>Synthetic monitoring (Pulse)</h2>
{_monitor_card(mon)}

<h2>What this page is</h2>
<div class="card">
<p>The factory observes itself: run outcomes come from <code>state.json</code>
artifacts (never guessed — unreadable evidence counts as absent), and monitor
records are real HTTP checks against Pulse. A human merges every PR; the page
reports, it never acts. See <code>docs/factory/learning.md</code> for the
weekly loop that consumes this data.</p>
</div>

<footer>Foundry — personal software factory. Regenerate with
<code>make status-page</code>.</footer>
</body></html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="status_page",
        description="Render the KPI status page AND the G3b evidence report "
                    "(both self-contained). Defaults write evidence/final/"
                    "status.html and evidence/report.html.")
    parser.add_argument("--runs-dir", default=RUNS_DIR)
    parser.add_argument("--monitor-dir", default=MONITOR_DIR)
    parser.add_argument("--status-out", default=OUT_PATH)
    parser.add_argument("--report-out", default=REPORT_PATH)
    args = parser.parse_args(argv)

    os.makedirs(os.path.dirname(os.path.abspath(args.status_out)), exist_ok=True)
    html = build(args.runs_dir, args.monitor_dir)
    with open(args.status_out, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"wrote {args.status_out} ({len(html)} bytes)")

    report_dir = os.path.dirname(os.path.abspath(args.report_out))
    if report_dir:
        os.makedirs(report_dir, exist_ok=True)
    report = render_report(args.runs_dir)
    with open(args.report_out, "w", encoding="utf-8") as fh:
        fh.write(report)
    print(f"wrote {args.report_out} ({len(report)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
