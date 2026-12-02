"""The fifteen screens.

Each function returns the body of one page; `app.py` wraps it in the shell. The
rule everywhere: a number is shown with its provenance, and a state that is
missing says so. No screen invents a "healthy" it cannot prove.
"""
from __future__ import annotations

import os
import time

from . import data, jobs, markdown, policyedit
from .components import (a, button, cell, doc, empty, esc, head, kv, metric,
                         num, panel, pre, raw, row, split_bar, strip, table, tag,
                         trace)


from .fmt import ago, chain_tag, count, money, outcome_tag, pct, secs


# ── 01 deck ────────────────────────────────────────────────────────────
def deck(root: str = ".") -> str:
    m = data.machine(root)
    t = m["totals"]
    ev = data.evals(root)
    chain = data.evidence(root)
    setup = data.setup(root)
    recent = data.recent_events(root, 8)
    job_list = jobs.recent(root, 5)
    totals = ev.get("totals") or {}
    ready = [p for p in setup["profiles"] if p.get("ok")]
    actions = (button("Simulate", "simulate", kind="primary", confirm="writes six new runs to evidence/runs/")
               + " " + button("Score evals", "evals") + " " + button("Review branch", "review"))

    body = [
        head("01", "Deck", "Everything below is read from evidence on every request. "
                           "Nothing here is a cached summary, and nothing is a promise.",
             action=actions),
        panel("", strip([
            metric("runs on disk", count(m["available"]), f"{len(m['skipped'])} unreadable", ""),
            metric("done", count(t["done"]), "agent-done", "ok"),
            metric("needs a human", count(t["needs_help"]), "agent-needs-help",
                   "warn" if t["needs_help"] else ""),
            metric("gate pass", pct(t["gate_pass_rate"]), "quality gate", ""),
            metric("measured spend", money(t["cost_usd"]),
                   f"{money(t['cost_usd_estimated'])} estimated", ""),
            metric("per done run", money(t["cost_per_done_run_usd"]), "agent-done only", ""),
            metric("tokens", count(t["tokens"]), "charged, reported", ""),
            metric("chains", f"{chain['verified']}/{len(chain['chains'])}",
                   "verified" if not chain["broken"] else f"{len(chain['broken'])} broken",
                   "ok" if not chain["broken"] else "bad"),
        ]), flush=True),
        '<div class="grid g-21" style="margin-top:14px">',
    ]

    run_rows = []
    for r in m["board"]["runs"][:9]:
        run_rows.append(row(
            raw(a(f"/runs/{r['run_id']}", r["run_id"]), "mono"),
            raw(outcome_tag(r["outcome"])),
            num(count(r["tokens"])),
            num(money(r["cost_usd"])),
            raw(chain_tag(r["journal"] if r["journal"] == "broken" else r["ledger"])),
            cell(ago(r["ended"]), "dim nowrap"),
        ))
    body.append(panel("Recent runs", table(
        [("run", ""), ("outcome", ""), ("tokens", "num"), ("cost", "num"),
         ("chain", ""), ("ended", "")], run_rows,
        empty="no runs — press Simulate, or `make simulate`"), flush=True,
        meta=f"{m['available']} on disk", idx="01.1"))

    flow = split_bar([
        ("done", t["done"], "#2f6a66"),
        ("needs help", t["needs_help"], "#8a5c22"),
        ("stuck", t["stuck"], "#6b2a25"),
        ("other", max(0, m["available"] - t["done"] - t["needs_help"] - t["stuck"]), "#343a40"),
    ])
    cases = ev.get("cases") or []
    case_rows = [row(cell(c["case"], "mono"),
                     raw(tag("pass", "ok") if c["pass_at_k"] else tag("fail", "bad")),
                     num(count((c.get("attempts") or [{}])[0].get("metrics", {}).get("tokens"))),
                     num(money((c.get("attempts") or [{}])[0].get("metrics", {}).get("cost_usd"))))
                 for c in cases[:6]]
    body.append(panel("Eval health", (
        strip([metric("pass@1", pct(totals.get("pass_at_1")), "mean per attempt", ""),
               metric("solved", f"{totals.get('solved', 0)}/{totals.get('cases', 0)}",
                      "cases", "ok" if totals.get("solved") == totals.get("cases") else "warn")])
        + (f'<div class="body">{"".join(case_rows) and table([("case",""),("result",""),("tokens","num"),("cost","num")], case_rows)}</div>'
           if cases else empty("no cases found", "evals/cases/"))
        + f'<div class="foot">{"baseline drift: " + esc("; ".join(ev["drift"])) if ev.get("drift") else "no baseline drift"}'
          f' · <a href="/evals">all cases</a></div>'), idx="01.2"))
    body.append("</div>")

    body.append('<div class="grid g3" style="margin-top:14px">')
    body.append(panel("Readiness", (
        f'<div class="body">' + "".join(
            f'<div class="row" style="justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--rule)">'
            f'<span class="muted">{esc(label)}</span>'
            f'<span>{tag(state, kind)}</span></div>'
            for label, state, kind in (
                ("profiles ready", f"{len(ready)}/{len(setup['profiles'])}",
                 "ok" if ready and len(ready) == len(setup["profiles"]) else "warn"),
                ("gh on PATH", "yes" if setup["gh"] else "no", "ok" if setup["gh"] else "bad"),
                ("forge token", "set" if setup["forge_token"] else "missing",
                 "ok" if setup["forge_token"] else "warn"),
                ("agent cli", next((c["name"] for c in setup["cli_agents"] if c["path"]), "none"), 
                 "ok" if any(c["path"] for c in setup["cli_agents"]) else "warn"),
                ("quality gate file", "present" if setup["gate_file"] else "missing",
                 "ok" if setup["gate_file"] else "bad"),
            )) + '</div>'
        + f'<div class="foot"><a href="/setup">setup →</a> · preflight is a job</div>'), idx="01.3"))
    body.append(panel("Pipeline", (
        f'<div class="body">{flow}<div class="legend" style="margin-top:10px">'
        f'<span>gate pass <b class="{"" if t["gate_pass_rate"] is None else "value-ok"}">{pct(t["gate_pass_rate"])}</b></span>'
        f'<span>{len(m["board"]["skipped"])} unreadable run dir(s)</span></div></div>'
        f'<div class="foot">{esc("; ".join(m["board"]["skipped"][:2]) or "every run directory is readable")}</div>'),
        idx="01.4"))
    body.append(panel("Job activity", (
        table([("job", ""), ("when", ""), ("exit", "num")],
              [row(raw(a(f"/jobs/{j['id']}", j.get("name", "?")), "mono"),
                   cell(ago(time.strftime('%Y-%m-%dT%H:%M:%S+00:00',
                                          time.gmtime(j.get("ended") or j.get("started") or 0))), "dim"),
                   cell(str(j.get("rc")) if j.get("rc") is not None else "—"))
               for j in job_list],
              empty="nothing run from this UI yet")
        + '<div class="foot"><a href="/jobs">job log →</a></div>'), idx="01.5"))
    body.append("</div>")

    body.append('<div class="grid g2" style="margin-top:14px">')
    body.append(panel("Latest ledger lines", (
        '<div class="body">' + ("".join(
            f'<div class="row" style="gap:10px;padding:3px 0;font-size:11px">'
            f'<span class="dim nowrap">{esc((e["ts"] or "")[11:19])}</span>'
            f'<span class="nowrap">{esc(e["kind"])}{"·" + esc(e["stage"]) if e["stage"] else ""}</span>'
            f'<span class="muted nowrap">{esc(e["run_id"])}</span>'
            f'<span class="dim">{esc(e["outcome"])}</span></div>'
            for e in recent) or empty("no ledger entries yet")) + '</div>'), idx="01.6"))
    body.append(panel("What this UI will not do", (
        '<div class="body muted" style="font-size:11.5px;line-height:1.7">'
        "It will not merge, push, or close a ticket. It will not delete evidence. "
        "It will not edit policy in one click — those go through stage → diff → apply, "
        "with a backup and an audit line. And it will not run anything that is not a named "
        "job in the registry; there is no shell behind any button."
        f'<div style="margin-top:10px"><a href="/jobs">see the registry →</a></div>'
        "</div>"), idx="01.7"))
    body.append("</div>")
    return "".join(body)


# ── 02 runs ────────────────────────────────────────────────────────────
def runs(root: str = ".", query: str = "") -> str:
    board = data.runs(root)
    rows = []
    q = query.lower().strip()
    for r in board["runs"]:
        haystack = f"{r['run_id']} {r['ticket']} {r['outcome']}".lower()
        if q and q not in haystack:
            continue
        rows.append(row(
            raw(a(f"/runs/{r['run_id']}", r["run_id"]), "mono"),
            cell(str(r["ticket"]) if r["ticket"] is not None else "—"),
            raw(outcome_tag(r["outcome"])),
            num(r["rounds"]),
            num(count(r["tokens"])),
            num(money(r["cost_usd"])),
            raw(chain_tag(r["ledger"])),
            cell(ago(r["started"]), "dim nowrap"),
        ))
    t = board["totals"]
    filter_form = (
        '<form method="get" action="/runs" class="row" style="margin:0">'
        f'<input type="search" name="q" value="{esc(query)}" placeholder="filter by run id, ticket or outcome" class="grow">'
        '<button class="btn" type="submit">Filter</button></form>')
    body = [
        head("02", "Runs", f"{board['available']} run directories, {len(board['skipped'])} unreadable. "
                           "Each row is verified before it is shown; a row that fails verification says so.",
             action=button("Simulate", "simulate", kind="primary")),
        panel("", f'<div class="body">{filter_form}</div>' + table(
            [("run", ""), ("ticket", ""), ("outcome", ""), ("rounds", "num"),
             ("tokens", "num"), ("cost", "num"), ("chain", ""), ("started", "")],
            rows, empty="no runs match"), flush=True,
            foot=f"done {t['done']} · needs help {t['needs_help']} · stuck {t['stuck']} · "
                 f"{money(t['cost_usd'])} measured · {count(t['tokens'])} tokens"),
    ]
    return "".join(body)


def run_detail(root: str, run_id: str) -> str | None:
    detail = data.run_detail(root, run_id)
    if detail is None:
        return None
    s = detail["summary"]
    budget = s["budget"]
    integrity = s["integrity"]
    ledger_ok = detail["ledger_ok"]
    body = [head("02", run_id, f"ticket #{s['ticket']} · {s['outcome']}",
                 action=(button("Verify chain", "", kind="")
                         + " " + a(f"/evidence/runs/{run_id}/ledger.jsonl", "raw ledger"))),
            panel("", strip([
                metric("tokens", count(budget["spent_tokens"]),
                       f"limit {count(budget['limit_tokens'])}" if budget.get("limit_tokens") else "no limit"),
                metric("cost", money(budget["cost_usd"]),
                       "estimated" if budget.get("cost_usd_estimated") else "measured"),
                metric("fix rounds", str(len([st for st in detail['steps'] if 'fix_round' in str(st.get('stage') or '')])) ),
                metric("stages", count(len(s["stages"])), s["budget"].get("status", "")),
                metric("duration", secs(s["duration_seconds"]), "wall clock"),
                metric("journal", integrity["journal"], f"{integrity['journal_events']} events",
                       "ok" if integrity["journal"] == "ok" else "bad"),
                metric("ledger", integrity["ledger"], f"{integrity['ledger_entries']} entries",
                       "ok" if ledger_ok else "bad"),
            ]), flush=True)]
    if detail["ledger_problems"] or detail["journal_problems"]:
        body.append(panel("Integrity problems", pre(
            "\n".join(detail["journal_problems"] + detail["ledger_problems"]), max_height="160px"),
            idx="02.1"))
    body.append('<div class="grid g-21" style="margin-top:14px">')
    body.append(panel("Decision trace", f'<div class="body">{trace(detail["trace"])}</div>'
                     if detail["trace"] else empty("journal is empty or absent"), idx="02.2",
                     meta=f"{len(detail['trace'])} events"))
    body.append('<div class="grid" style="gap:14px">')
    budget_pairs = [
        ("spent", count(budget["spent_tokens"])),
        ("limit", count(budget["limit_tokens"]) if budget.get("limit_tokens") else "unlimited"),
        ("cost", money(budget["cost_usd"])),
        ("estimated", money(budget["cost_usd_estimated"])),
        ("status", esc(budget.get("status", "—"))),
    ]
    body.append(panel("Budget", f'<div class="body">{kv(budget_pairs)}</div>', idx="02.3"))
    body.append(panel("Artifacts", table(
        [("file", ""), ("bytes", "num")],
        [row(raw(a(f"/evidence/runs/{run_id}/{art['name']}", art["name"]), "mono"), num(count(art["bytes"])))
         for art in detail["artifacts"]], empty="nothing on disk"), idx="02.4", flush=True))
    body.append(panel("Ledger tail", pre(
        "\n".join(f"{e.get('seq', '?'):>3}  {e.get('kind', '?'):<10} {e.get('outcome', '')}"
                  for e in detail["ledger_entries"]) or "no ledger entries", max_height="220px"),
        idx="02.5"))
    body.append("</div></div>")
    return "".join(body)


# ── 03 tickets ─────────────────────────────────────────────────────────
def tickets(root: str = ".") -> str:
    items = data.tickets(root)
    rows = [row(cell(f"#{t['ticket']}" if t["ticket"] != "—" else "—", "mono"),
                raw(a(f"/runs/{t['last']}", t["last"]), "mono dim"),
                raw(outcome_tag(t["outcome"])),
                num(t["runs"]), num(count(t["tokens"])), num(money(t["cost"])),
                cell(ago(t["last_started"]), "dim nowrap"))
            for t in items]
    body = [
        head("03", "Tickets",
             "Tickets observed in evidence. The live queue lives in the forge — this screen will "
             "not pretend to know a ticket it has never seen a run for."),
        panel("Observed tickets", table(
            [("ticket", ""), ("latest run", ""), ("outcome", ""), ("runs", "num"),
             ("tokens", "num"), ("cost", "num"), ("last activity", "")],
            rows, empty="no tickets have runs yet"), flush=True,
            foot="one row per ticket number found in evidence/runs/*/state.json"),
        '<div class="grid g2" style="margin-top:14px">',
        panel("Why this is not the queue", (
            '<div class="body muted" style="line-height:1.7;font-size:11.5px">'
            "A queue screen that reads a cached list is how a factory lies about its backlog. "
            "The authoritative queue is the forge's issue labels (<code>agent-ready</code>, "
            "<code>agent-running</code>, <code>agent-needs-help</code>), which only exists when "
            "a live token is present. With no token, this screen shows what the runs prove and "
            "nothing else."
            "</div>"), idx="03.1"),
        panel("Reconcile with the forge", _preflight_block(root), idx="03.2"),
        "</div>",
    ]
    return "".join(body)


def _preflight_block(root: str) -> str:
    profiles = data.setup(root)["profiles"]
    rows = []
    for profile in profiles:
        problems = profile.get("problems") or []
        state = tag("ready", "ok") if profile.get("ok") else tag(f"{len(problems)} problem(s)", "warn")
        rows.append(
            f'<div class="row" style="justify-content:space-between;padding:5px 0;'
            f'border-bottom:1px solid var(--rule)">'
            f'<span class="mono">{esc(profile.get("name", "?"))}</span>'
            f'<span>{state}</span>'
            f'<button class="btn sm" data-job="preflight" '
            f'data-param-profile="{esc(profile.get("name", ""))}">preflight</button></div>')
    return ('<div class="body"><p class="muted" style="font-size:11.5px;margin-top:0">'
            "Preflight answers whether a tick would work right now, under a given profile — "
            "the difference between an environment problem and a factory problem.</p>"
            + "".join(rows) + "</div>")


# ── 04 quality gate ────────────────────────────────────────────────────
def gates(root: str = ".") -> str:
    g = data.gate(root)
    policy = g["policy"]
    body = [
        head("04", "Quality gate",
             "The contract an agent's work is judged by. The markdown is the source of truth; "
             "the machine-readable policy mirrors it, and a disagreement is a bug in the mirror."),
        panel("", strip([
            metric("blocks 'done'", " ".join(g["must_fix"]), "fix or dispute", "warn"),
            metric("flagged", " ".join(g["flag"]), "reported, not blocking", ""),
            metric("clears a finding", " / ".join(g["clearing"]), "needs-info does not", ""),
            metric("max fix rounds", str(policy.max_fix_rounds), "then escalate", ""),
        ]), flush=True),
        '<div class="grid g2" style="margin-top:14px">',
        panel("quality-gate.md", doc(markdown.render(g["quality_gate"])) if g["quality_gate"]
              else empty("missing", "factory/gates/quality-gate.md"), idx="04.1",
              meta=g["gate_file_sha"], action=button("Doctor", "doctor", kind="sm")),
        panel("ticket-standard.md", doc(markdown.render(g["ticket_standard"])) if g["ticket_standard"]
              else empty("missing", "factory/gates/ticket-standard.md"), idx="04.2"),
        "</div>",
        panel("Checks command", f'<div class="body">{pre(policy.checks_command, max_height="80px")}'
              f'<div class="hint">The gate runs this against the agent branch before it can call work done.</div></div>',
              idx="04.3"),
    ]
    return "".join(body)


# ── 05 policy ──────────────────────────────────────────────────────────
def policy(root: str = ".", selected: str = "") -> str:
    files = data.policies(root)
    names = [f["name"] for f in files]
    chosen = selected if selected in names else (names[0] if names else "")
    rows = []
    for f in files:
        rows.append(row(
            raw(a(f"/policy?file={f['name']}", f["name"]), "mono"),
            num(count(f["rules"])),
            num(count(f["bytes"])),
            cell(f["sha"], "dim mono"),
            cell(esc(f["description"][:96] + ("…" if len(f["description"]) > 96 else "")), "muted"),
        ))
    audit = [e for e in policyedit.audit(root, 200) if str(e.get("event", "")).startswith("policy.")]
    backups = policyedit.backups(root)
    current = next((f for f in files if f["name"] == chosen), None)

    editor = ""
    if current:
        editor = panel(f"Edit {current['name']}", (
            f'<div class="body">'
            f'<label class="field"><span>proposed file</span>'
            f'<textarea id="policy-text" spellcheck="false">{esc(current["raw"])}</textarea></label>'
            f'<div class="hint">Validated before it can be staged. Staging writes nothing; '
            f'apply writes a backup first and appends an audit line. Two steps, on purpose.</div>'
            f'<div class="row" style="margin-top:10px">'
            f'<button class="btn primary" id="policy-stage" data-policy="{esc(current["name"])}">Validate &amp; stage</button>'
            f'<span id="policy-state" class="muted"></span></div>'
            f'<div id="policy-diff" style="margin-top:12px"></div>'
            f'</div>'), idx="05.2", meta=f"sha {current['sha']}")
    body = [
        head("05", "Policy",
             "What an agent may do: admission, budget, paths, stages, tools. Read them here, "
             "change them through stage → diff → apply, and every change is backed up and audited."),
        panel("Policy files", table(
            [("file", ""), ("rules", "num"), ("bytes", "num"), ("sha", ""), ("description", "")],
            rows, empty="no policy files"), flush=True,
            foot="deny by default: a stage, path or tool that is not listed is refused"),
        '<div class="grid g-12" style="margin-top:14px">',
        '<div class="grid" style="gap:14px">',
        panel("Audit trail", table(
            [("when", ""), ("event", ""), ("file", "")],
            [row(cell(esc((e.get("ts") or "")[5:19]), "dim nowrap"),
                 raw(tag(str(e.get("event", "")).split(".")[-1],
                          "ok" if e.get("event") == "policy.apply" else "warn")),
                 cell(e.get("file", "—"), "mono")) for e in audit[:10]],
            empty="no policy changes from this UI"), idx="05.3", flush=True),
        panel("Backups", table(
            [("file", ""), ("bytes", "num"), ("", "num")],
            [row(cell(b["name"], "mono dim"), num(count(b["bytes"])),
                 raw(f'<button class="btn sm" data-revert="{esc(b["name"])}">revert</button>'))
             for b in backups[:6]], empty="nothing to restore"), idx="05.4", flush=True),
        "</div>", editor, "</div>",
    ]
    return "".join(body)
