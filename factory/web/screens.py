"""The fifteen screens.

Each function returns the body of one page; `app.py` wraps it in the shell. The
rule everywhere: a number is shown with its provenance, and a state that is
missing says so. No screen invents a "healthy" it cannot prove.
"""
from __future__ import annotations

import json
import os
import re
import time

from . import data, jobs, markdown, policyedit
from .components import (a, button, cell, doc, empty, esc, head, kv, kvlist,
                         main_cell, metric, num, panel, pre, raw, row,
                         segmented, split_bar, strip, table, tabs, tag, toolbar,
                         trace, vsep)


from .fmt import ago, chain_tag, count, money, outcome_tag, pct, secs


# ── 01 deck ────────────────────────────────────────────────────────────
def broken_ledgers(chain: dict) -> list[dict]:
    """Chains that exist and do not verify. A run with no ledger at all is a
    legacy fixture, not a broken chain, and the two are never added together."""
    return [c for c in chain["broken"] if c.get("has_ledger")]


def _chain_kind(chain: dict) -> str:
    if broken_ledgers(chain):
        return "bad"
    return "ok" if chain["verified"] == len(chain["chains"]) else "warn"


def _chain_note(chain: dict) -> str:
    broken = broken_ledgers(chain)
    absent = len(chain["chains"]) - chain["verified"] - len(broken)
    parts = []
    if broken:
        parts.append(f"{len(broken)} broken")
    if absent:
        parts.append(f"{absent} without a chain")
    return " · ".join(parts) or "all verified"



def _fix_link(fix: dict | None) -> str:
    """The one button a "to unblock" line earns: where the person does it.

    A reason whose next step happens somewhere the console cannot drive has no
    link at all, and that is the point — a button that lands on a page which
    cannot help is worse than a sentence.
    """
    if not fix or not fix.get("href"):
        return ""
    return " " + a(str(fix["href"]), f'{fix.get("label", "Open")} \u2192', cls="fixlink")


def deck(root: str = ".") -> str:
    """The overview. One stat bar across the top, then an asymmetric workbench:
    the wide column is what just happened, the narrow column is whether the
    factory is able to work at all. Equal cards in a grid read as a template;
    a workbench reads as a tool."""
    m = data.machine(root)
    t = m["totals"]
    ev = data.evals(root)
    chain = data.evidence(root)
    setup = data.setup(root)
    recent = data.recent_events(root, 8)
    job_list = jobs.recent(root, 5)
    totals = ev.get("totals") or {}
    ready = [p for p in setup["profiles"] if p.get("ok")]
    actions = (button("Simulate", "simulate", kind="primary",
                      confirm="writes six new runs to evidence/runs/")
               + button("Score evals", "evals")
               + button("Review branch", "review"))

    body = [
        head("Overview",
             "Everything below is read from evidence on every request. Nothing here is a "
             "cached summary, and nothing is a promise.",
             crumb="Observe / Overview", action=actions),
        strip([
            metric("runs on disk", count(m["available"]), f"{len(m['skipped'])} unreadable"),
            metric("done", count(t["done"]), "agent-done", "ok"),
            metric("needs a human", count(t["needs_help"]), "agent-needs-help",
                   "warn" if t["needs_help"] else ""),
            metric("gate pass", pct(t["gate_pass_rate"]), "quality gate"),
            metric("measured spend", money(t["cost_usd"]),
                   f"{money(t['cost_usd_estimated'])} estimated"),
            metric("per done run", money(t["cost_per_done_run_usd"]), "agent-done only"),
            metric("tokens", count(t["tokens"]), "charged, reported"),
            metric("chains", f"{chain['verified']}/{len(chain['chains'])}",
                   _chain_note(chain), _chain_kind(chain)),
        ]),
    ]

    # Why the stuck half is stuck, grouped by cause. The counts are rows, the
    # cause is the run's own stop line read through `data.stop_reason`, and the
    # next step sits beside the rule that recognised it. A line no rule matches
    # is shown as unclassified rather than filed under a neighbour.
    roll = data.stop_reasons(root)
    if roll["total"]:
        why_rows = []
        for g in roll["groups"]:
            newest: dict[object, str] = {}
            for run in g["runs"]:
                if run["ticket"] is not None:
                    newest.setdefault(run["ticket"], run["run_id"])
            chips = " · ".join(a(f"/runs/{newest[t]}", f"#{t}")
                               for t in g["tickets"][:6])
            rest = len(g["tickets"]) - 6
            if rest > 0:
                chips += f' <span class="dim">+{rest} more</span>'
            why_rows.append(row(
                main_cell(g["label"], g["note"]),
                num(count(g["count"])),
                raw(chips or '<span class="dim">no ticket</span>'),
                raw(markdown.inline(g["action"]) + _fix_link(g.get("fix"))),
            ))
        body.append(panel("Why runs need a person", table(
            [("cause", ""), ("runs", "num"), ("tickets", ""), ("to unblock", "")],
            why_rows, scroll=True),
            flush=True,
            meta=f"{roll['total']} of {m['available']} runs",
            foot="the cause is the run's own stop line; a line that matches no rule is "
                 "reported unclassified, never folded into a neighbour. "
                 '<a href="/runs?tab=help">every run that needs a person →</a>'))

    body.append('<div class="grid g-21 mt16">')

    run_rows = []
    for r in m["board"]["runs"][:9]:
        run_rows.append(row(
            main_cell(r["run_id"], f"ticket #{r['ticket']}" if r["ticket"] is not None else "no ticket",
                      href=f"/runs/{r['run_id']}"),
            raw(outcome_tag(r["outcome"])),
            num(count(r["tokens"])),
            num(money(r["cost_usd"])),
            raw(chain_tag(r["journal"] if r["journal"] == "broken" else r["ledger"])),
            cell(ago(r["ended"]), "dim nowrap"),
        ))
    body.append(panel("Recent runs", table(
        [("run", ""), ("outcome", ""), ("tokens", "num"), ("cost", "num"),
         ("chain", ""), ("ended", "")], run_rows,
        empty="no runs yet. Press Simulate, or run `make simulate`."), flush=True,
        meta=f"newest {min(9, len(run_rows))} of {m['available']}",
        foot=f'<a href="/runs">all runs →</a>{vsep()}gate pass {pct(t["gate_pass_rate"])}'
             f'{vsep()}{count(t["tokens"])} tokens measured'))

    # narrow column: can the factory work at all?
    body.append('<div class="grid stack">')
    readiness = [
        ("profiles ready", f"{len(ready)}/{len(setup['profiles'])}",
         "ok" if ready and len(ready) == len(setup["profiles"]) else "warn"),
        ("gh on PATH", "yes" if setup["gh"] else "no", "ok" if setup["gh"] else "bad"),
        ("forge token", "set" if setup["forge_token"] else "missing",
         "ok" if setup["forge_token"] else "warn"),
        ("agent cli", next((c["name"] for c in setup["cli_agents"] if c["path"]), "none"),
         "ok" if any(c["path"] for c in setup["cli_agents"]) else "warn"),
        ("quality gate", "present" if setup["gate_file"] else "missing",
         "ok" if setup["gate_file"] else "bad"),
    ]
    body.append(panel("Readiness", kvlist(
        [(label, tag(value, kind)) for label, value, kind in readiness]),
        foot='<a href="/setup">setup →</a> · preflight is a job'))

    flow = split_bar([
        ("done", t["done"], "done"),
        ("needs help", t["needs_help"], "help"),
        ("stuck", t["stuck"], "stuck"),
        ("other", max(0, m["available"] - t["done"] - t["needs_help"] - t["stuck"]), "other"),
    ])
    body.append(panel("Where the runs are", (
        f'<div class="body">{flow}</div>'
        f'<div class="foot">{esc("; ".join(m["board"]["skipped"][:2]) or "every run directory is readable")}</div>')))

    body.append(panel("Job activity", table(
        [("job", ""), ("when", ""), ("exit", "num")],
        [row(raw(a(f"/jobs/{j['id']}", j.get("name", "?")), "mono"),
             cell(ago(time.strftime('%Y-%m-%dT%H:%M:%S+00:00',
                                    time.gmtime(j.get("ended") or j.get("started") or 0))), "dim"),
             cell(str(j.get("rc")) if j.get("rc") is not None else "-"))
         for j in job_list], empty="nothing run from this UI yet"), flush=True,
        foot='<a href="/jobs">job log →</a>'))
    body.append("</div></div>")

    cases = ev.get("cases") or []
    case_rows = [row(main_cell(c["case"], "", href="/evals"),
                     raw(tag("pass", "ok") if c["pass_at_k"] else tag("fail", "bad")),
                     num(count((c.get("attempts") or [{}])[0].get("metrics", {}).get("tokens"))),
                     num(money((c.get("attempts") or [{}])[0].get("metrics", {}).get("cost_usd"))))
                 for c in cases[:7]]
    drift = ev.get("drift") or []
    body.append('<div class="grid g-21 mt16">')
    body.append(panel("Eval health", table(
        [("case", ""), ("result", ""), ("tokens", "num"), ("cost", "num")], case_rows,
        empty="no cases found in evals/cases/"), flush=True,
        meta=f'pass@1 {pct(totals.get("pass_at_1"))} · '
             f'{totals.get("solved", 0)}/{totals.get("cases", 0)} solved',
        foot=("baseline drift: " + esc("; ".join(drift))) if drift else
             'no baseline drift · <a href="/evals">all cases →</a>'))

    body.append(panel("Latest ledger lines", table(
        [("time", ""), ("kind", ""), ("run", ""), ("outcome", "")],
        [row(cell(esc((e["ts"] or "")[11:19]), "dim nowrap mono"),
             cell(esc(e["kind"]) + ("·" + esc(e["stage"]) if e["stage"] else ""), "nowrap"),
             cell(esc(e["run_id"]), "muted mono nowrap"),
             cell(esc(e["outcome"]), "dim"))
         for e in recent], empty="no ledger entries yet"), flush=True,
        foot='<a href="/evidence">every chain →</a>'))
    body.append("</div>")

    body.append(panel("What this console will not do",
        '<p>It will not merge, push, or close a ticket. It will not delete evidence. '
        'It will not edit policy in one click: those go through stage, diff, apply, with a '
        'backup and an audit line. And it will not run anything that is not a named job in '
        'the registry, because there is no shell behind any button.</p>'
        '<p><a href="/jobs">See the registry →</a></p>',
        foot="the write model is the security model"))
    return "".join(body)


# ── 02 runs ────────────────────────────────────────────────────────────
def runs(root: str = ".", query: str = "", tab: str = "all") -> str:
    """The run list. A tab row narrows the set (the pattern Databricks uses for
    Jobs | Runs and PagerDuty for Mine | My Teams | All); the search box refines
    whatever is left. Tabs change the view, the box narrows it."""
    board = data.runs(root)
    t = board["totals"]
    q = query.lower().strip()
    # The default view has to *say* it is the default: a tab row where none is
    # marked is the exact "which one am I in?" the design is meant to answer.
    tab = tab if tab in ("all", "done", "help", "nochain") else "all"

    def matches_tab(r: dict) -> bool:
        if tab == "done":
            return r["outcome"] == "agent-done"
        if tab == "help":
            return r["outcome"] == "agent-needs-help"
        if tab == "nochain":
            return r["ledger"] != "ok"
        return True

    counts = {
        "all": board["available"],
        "done": t["done"],
        "help": t["needs_help"],
        "nochain": sum(1 for r in board["runs"] if r["ledger"] != "ok"),
    }
    tabbar = tabs([
        (f'All runs <span class="badge">{counts["all"]}</span>',
         "/runs?tab=all", "all"),
        (f'Agent-done <span class="badge">{counts["done"]}</span>',
         "/runs?tab=done", "done"),
        (f'Needs a human <span class="badge">{counts["help"]}</span>',
         "/runs?tab=help", "help"),
        (f'No chain <span class="badge">{counts["nochain"]}</span>',
         "/runs?tab=nochain", "nochain"),
    ], tab)

    rows = []
    for r in board["runs"]:
        if not matches_tab(r):
            continue
        haystack = f"{r['run_id']} {r['ticket']} {r['outcome']}".lower()
        if q and q not in haystack:
            continue
        sub = f"ticket #{r['ticket']}" if r["ticket"] is not None else "no ticket"
        if "needs-help" in (r["outcome"] or ""):
            # the same reading the overview groups by, so a row and a bar agree
            read = data.stop_reason(data.stop_lines(root, r), ticket=r["ticket"],
                                    budget_status=r["budget_status"] or "",
                                    outcome=r["outcome"] or "")
            sub += f" · {read['label']}"
        rows.append(row(
            main_cell(r["run_id"], sub, href=f"/runs/{r['run_id']}"),
            raw(outcome_tag(r["outcome"])),
            num(r["rounds"]),
            num(count(r["tokens"])),
            num(money(r["cost_usd"])),
            raw(chain_tag(r["ledger"])),
            cell(ago(r["started"]), "dim nowrap"),
            key=r["run_id"],
        ))

    search = (
        '<form method="get" action="/runs" class="row grow">'
        f'<input type="hidden" name="tab" value="{esc(tab)}">'
        f'<input type="search" name="q" value="{esc(query)}" class="grow" '
        'placeholder="Filter by run id, ticket or outcome…">'
        '<button class="btn" type="submit">Filter</button>'
        + (f'<a class="btn ghost" href="/runs?tab={esc(tab)}">Clear</a>' if query else "")
        + "</form>")

    body = [
        head("Runs",
             f"{board['available']} run directories, {len(board['skipped'])} unreadable. Each row is "
             "verified before it is shown; a row that fails verification says so.",
             crumb="Observe / Runs",
             action=button("Simulate", "simulate", kind="primary"),
             tabbar=tabbar),
        strip([
            metric("runs", count(t["runs"]), "verified on this request"),
            metric("agent-done", count(t["done"]), "reached a gate", "ok"),
            metric("needs help", count(t["needs_help"]), "stopped for a human", "warn"),
            metric("gate pass", pct(t["gate_pass_rate"]), "of runs that reached a gate"),
        ]),
        panel("", toolbar(search,
                          f'<span class="meta">{len(rows)} of {counts[tab] if tab in counts else len(rows)}</span>')
              + table(
            [("run", ""), ("outcome", ""), ("rounds", "num"), ("tokens", "num"),
             ("cost", "num"), ("chain", ""), ("started", "")],
            rows, empty="no runs match this view", scroll=True, select="runs"), flush=True,
            foot=f"{len(rows)} shown{vsep()}{money(t['cost_usd'])} measured"
             f"{vsep()}{count(t['tokens'])} tokens{vsep()}gate pass {pct(t['gate_pass_rate'])}"),
    ]
    return "".join(body)


def run_detail(root: str, run_id: str, tab: str = "trace") -> str | None:
    """One run. The header keeps the facts that decide whether to trust the page
    (both chains), and the tabs separate the three ways of looking at it:
    trace, artifacts, ledger: exactly as PagerDuty splits an incident."""
    detail = data.run_detail(root, run_id)
    if detail is None:
        return None
    s = detail["summary"]
    budget = s["budget"]
    integrity = s["integrity"]
    ledger_ok = detail["ledger_ok"]
    trace_n = len(detail["trace"])
    art_n = len(detail["artifacts"])
    led_n = len(detail["ledger_entries"])

    tabbar = tabs([
        (f'Trace <span class="badge">{trace_n}</span>', f"/runs/{run_id}?tab=trace", "trace"),
        (f'Artifacts <span class="badge">{art_n}</span>', f"/runs/{run_id}?tab=artifacts", "artifacts"),
        (f'Ledger <span class="badge">{led_n}</span>', f"/runs/{run_id}?tab=ledger", "ledger"),
        ("Budget", f"/runs/{run_id}?tab=budget", "budget"),
    ], tab)

    body = [
        head(run_id, f"ticket #{s['ticket']} · {s['outcome']} · {count(len(s['stages']))} stages",
             crumb=f'<a href="/runs">Runs</a> / {esc(run_id)}',
             action=(a(f"/evidence/runs/{run_id}/ledger.jsonl", "Raw ledger", cls="btn")
                     if os.path.isfile(os.path.join(root, "evidence/runs", run_id, "ledger.jsonl"))
                     else "")
                     + button("Simulate again", "simulate", kind="primary"),
             tabbar=tabbar),
        strip([
            metric("tokens", count(budget["spent_tokens"]),
                   f"limit {count(budget['limit_tokens'])}" if budget.get("limit_tokens") else "no limit",
                   "bad" if budget.get("status") == "exceeded" else ""),
            metric("cost", money(budget["cost_usd"]),
                   "estimated" if budget.get("cost_usd_estimated") else "measured"),
            metric("fix rounds", str(len([st for st in detail['steps']
                                          if 'fix_round' in str(st.get('stage') or '')]))),
            metric("duration", secs(s["duration_seconds"]), "wall clock"),
            metric("journal", integrity["journal"], f"{integrity['journal_events']} events",
                   "ok" if integrity["journal"] == "ok" else "bad"),
            metric("ledger", integrity["ledger"], f"{integrity['ledger_entries']} entries",
                   "ok" if ledger_ok else "bad"),
        ]),
    ]

    # A stopped run's page should answer "what do I do now?" above the evidence,
    # in the run's own words and with the next step beside them.
    if "needs-help" in (s["outcome"] or "") or "needs-help" in (s.get("attention") or [""])[0]:
        needs = data.stop_reason(detail.get("attention"), ticket=s["ticket"],
                                 budget_status=budget.get("status") or "",
                                 outcome=s["outcome"] or "")
        said = "\n".join(detail.get("attention") or [])
        body.append(panel("What this run needs", (
            f'<div class="body">'
            f'<p><b>{esc(needs["label"])}</b> — {esc(needs["note"])}.</p>'
            + (pre(said, max_height="150px") if said else
               '<p class="dim">The journal records no stop line for this run.</p>')
            + f'<p><b>To unblock:</b> {markdown.inline(needs["action"])}'
              f' {_fix_link(needs.get("fix"))}</p>'
            f'</div>'),
            meta=f"read from {len(detail.get('attention') or [])} stop line(s)"))

    if detail["ledger_problems"] or detail["journal_problems"]:
        body.append(panel("Integrity problems", pre(
            "\n".join(detail["journal_problems"] + detail["ledger_problems"]), max_height="160px")))

    if tab == "artifacts":
        body.append(panel(f"Artifacts on disk ({art_n})", table(
            [("file", ""), ("bytes", "num")],
            [row(raw(a(f"/evidence/runs/{run_id}/{art['name']}", art["name"]), "mono"),
                 num(count(art["bytes"])))
             for art in detail["artifacts"]], empty="nothing on disk"), flush=True,
            foot=f"evidence/runs/{esc(run_id)}/: served read-only from the evidence root"))
    elif tab == "ledger":
        body.append(panel("Ledger entries", pre(
            "\n".join(f"{e.get('seq', '?'):>3}  {e.get('kind', '?'):<10} {e.get('outcome', '')}"
                       for e in detail["ledger_entries"]) or "no ledger entries", max_height="520px"),
            meta=f"{led_n} entries · head {esc(s.get('ledger_head', '')[:12])}" if s.get("ledger_head") else "",
            action=(a(f"/evidence/runs/{run_id}/ledger.jsonl", "raw", cls="btn sm")
                    if os.path.isfile(os.path.join(root, "evidence/runs", run_id, "ledger.jsonl"))
                    else "")))
    elif tab == "budget":
        pairs = [
            ("spent", count(budget["spent_tokens"])),
            ("limit", count(budget["limit_tokens"]) if budget.get("limit_tokens") else "unlimited"),
            ("cost", money(budget["cost_usd"])),
            ("estimated", money(budget["cost_usd_estimated"])),
            ("status", esc(budget.get("status", "-"))),
        ]
        body.append('<div class="grid g2">')
        body.append(panel("Budget", kv(pairs)))
        body.append(panel("Stages", "".join(
            f'<div class="datarow"><span class="mono">{esc(stage)}</span>'
            f'<span class="dim">{esc(_stage_note(detail, stage))}</span></div>'
            for stage in s["stages"]) or empty("no stages recorded")))
        body.append("</div>")
    else:
        body.append('<div class="grid g-21">')
        body.append(panel("Decision trace", f'<div class="body">{trace(detail["trace"])}</div>'
                         if detail["trace"] else empty("journal is empty or absent"),
                         meta=f"{trace_n} events"))
        body.append(panel("Budget", kv([
            ("spent", count(budget["spent_tokens"])),
            ("limit", count(budget["limit_tokens"]) if budget.get("limit_tokens") else "unlimited"),
            ("cost", money(budget["cost_usd"])),
            ("status", esc(budget.get("status", "-"))),
        ])))
        body.append("</div>")
    return "".join(body)


def _stage_note(detail: dict, stage: str) -> str:
    """The outcome a stage ended on, if the trace recorded one."""
    for step in reversed(detail["trace"]):
        if str(step.get("stage") or "") == stage:
            return str(step.get("detail") or step.get("kind") or "")
    return ""


# ── 03 tickets ─────────────────────────────────────────────────────────
def tickets(root: str = ".", opened: str = "") -> str:
    items = data.tickets(root)
    rows = [row(cell(f"#{t['ticket']}" if t["ticket"] != "-" else "-", "mono"),
                raw(a(f"/runs/{t['last']}", t["last"]), "mono dim"),
                raw(outcome_tag(t["outcome"])),
                num(t["runs"]), num(count(t["tokens"])), num(money(t["cost"])),
                cell(ago(t["last_started"]), "dim nowrap"))
            for t in items]
    done = sum(1 for t in items if t["outcome"] == "agent-done")
    banner = ""
    if opened and re.fullmatch(r"ticket-\d+-[a-z0-9-]+\.md", opened):
        banner = (f'<div class="callout ok" role="status"><b>Opened '
                  f'<code>tickets/{esc(opened)}</code>.</b> The forge does not know '
                  f"about it yet — open the issue there and label it "
                  f"<code>ready-for-agent</code> to start a run. This screen counts "
                  f"only tickets that have evidence, so yours is absent until it "
                  f"runs.</div>")
    body = [banner] if banner else []
    body += [
        head("Tickets",
             "Tickets observed in evidence. The live queue lives in the forge; this screen will "
             "not pretend to know a ticket it has never seen a run for.",
             action=a("/intake", "Open a ticket", cls="btn")),
        strip([
            metric("tickets", count(len(items)), "with at least one run"),
            metric("done", count(done), "latest run finished", "ok"),
            metric("needs help", count(len(items) - done), "latest run stopped", "warn"),
            metric("spend", money(sum(t["cost"] for t in items)), "across these runs"),
        ]),
        panel("Observed tickets", table(
            [("ticket", ""), ("latest run", ""), ("outcome", ""), ("runs", "num"),
             ("tokens", "num"), ("cost", "num"), ("last activity", "")],
            rows, empty="no tickets have runs yet", scroll=True), flush=True,
            foot="one row per ticket number found in evidence/runs/*/state.json"),
        '<div class="grid g2 mt16">',
        panel("Why this is not the queue", (
            '<div class="body prose" >'
            "A queue screen that reads a cached list is how a factory lies about its backlog. "
            "The authoritative queue is the forge’s issue labels (<code>agent-ready</code>, "
            "<code>agent-running</code>, <code>agent-needs-help</code>), which only exists when "
            "a live token is present. With no token, this screen shows what the runs prove and "
            "nothing else."
            "</div>")),
        panel("Reconcile with the forge", _preflight_block(root)),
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
            f'<div class="datarow">'
            f'<span class="mono">{esc(profile.get("name", "?"))}</span>'
            f'<span>{state}</span>'
            f'<button class="btn sm" data-job="preflight" '
            f'data-param-profile="{esc(profile.get("name", ""))}">preflight</button></div>')
    return ('<div class="body"><p class="muted">'
            "Preflight answers whether a tick would work right now, under a given profile: "
            "the difference between an environment problem and a factory problem.</p>"
            + "".join(rows) + "</div>")


# ── 04 quality gate ────────────────────────────────────────────────────
def gates(root: str = ".") -> str:
    g = data.gate(root)
    policy = g["policy"]
    body = [
        head("Quality gate",
             "The contract an agent’s work is judged by. The markdown is the source of truth; "
             "the machine-readable policy mirrors it, and a disagreement is a bug in the mirror."),
        strip([
            metric("blocks 'done'", " ".join(g["must_fix"]), "fix or dispute", "warn"),
            metric("flagged", " ".join(g["flag"]), "reported, not blocking", ""),
            metric("clears a finding", " / ".join(g["clearing"]), "needs-info does not", ""),
            metric("max fix rounds", str(policy.max_fix_rounds), "then escalate", ""),
        ]),
        '<div class="grid g2 mt16">',
        panel("quality-gate.md", doc(markdown.render(g["quality_gate"])) if g["quality_gate"]
              else empty("missing", "factory/gates/quality-gate.md"),
              meta=g["gate_file_sha"], action=button("Doctor", "doctor", kind="sm")),
        panel("ticket-standard.md", doc(markdown.render(g["ticket_standard"])) if g["ticket_standard"]
              else empty("missing", "factory/gates/ticket-standard.md")),
        "</div>",
        panel("Checks command", f'<div class="body">{pre(policy.checks_command, max_height="80px")}'
              f'<div class="hint">The gate runs this against the agent branch before it can call work done.</div></div>'),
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

    try:
        staged_note = f"{len(json.loads(current['raw']))} top-level keys" if current else ""
    except Exception:  # noqa: BLE001 - a policy file that does not parse is a fact to show, not a crash
        staged_note = ""
    file_tabs = segmented([(f"{f['name']}", f"/policy?file={f['name']}", f["name"])
                           for f in files], chosen) if files else ""

    editor = ""
    if current:
        editor = panel("", (
            f'<label class="field"><span>proposed {esc(current["name"])}</span>'
            f'<textarea id="policy-text" spellcheck="false" rows="22" class="tall">{esc(current["raw"])}</textarea></label>'
            f'<div class="hint">Validated before it can be staged. Staging writes nothing; '
            f'apply writes a backup first and appends an audit line. Two steps, on purpose.</div>'
            f'<div class="row mt12">'
            f'<button class="btn primary" id="policy-stage" '
            f'data-policy="{esc(current["name"])}">Validate &amp; stage</button>'
            f'<span id="policy-state" class="muted"></span></div>'
            f'<div id="policy-diff" class="mt12"></div>'), flush=False,
            meta=f"sha {esc(current['sha'][:12])}", action=file_tabs)
    body = [
        head("Policy",
             "What an agent may do: admission, budget, paths, stages, tools. Read them here, "
             "change them through stage → diff → apply, and every change is backed up and audited.",
             crumb="Govern / Policy"),
        '<div class="grid g-12">',
        '<div class="grid stack">',
        panel("Policy files", table(
            [("file", ""), ("rules", "num"), ("bytes", "num")],
            [row(raw(a(f"/policy?file={f['name']}", f["name"]),
                     "mono" + (" sel" if f["name"] == chosen else "")),
                 num(count(f["rules"])), num(count(f["bytes"])))
             for f in files], empty="no policy files"), flush=True,
            foot="deny by default: a stage, path or tool that is not listed is refused"),
        panel("Audit trail", table(
            [("when", ""), ("event", ""), ("file", "")],
            [row(cell(esc((e.get("ts") or "")[5:19]), "dim nowrap"),
                 raw(tag(str(e.get("event", "")).split(".")[-1],
                          "ok" if e.get("event") == "policy.apply" else "warn")),
                 cell(e.get("file", "-"), "mono")) for e in audit[:10]],
            empty="no policy changes from this UI"), flush=True),
        panel("Backups", table(
            [("file", ""), ("bytes", "num"), ("", "num")],
            [row(cell(b["name"], "mono dim"), num(count(b["bytes"])),
                 raw(f'<button class="btn sm" data-revert="{esc(b["name"])}">revert</button>'))
             for b in backups[:6]], empty="nothing to restore"), flush=True),
        "</div>",
        editor or panel("No policy files", empty("factory/policy/ is missing or empty")),
        "</div>",
    ]
    return "".join(body)
