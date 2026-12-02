"""Screens 06–09: access, models & cost, the library, monitoring."""
from __future__ import annotations

import os

from . import data, markdown
from .components import (a, bars, button, cell, doc, empty, esc, head, kv, metric,
                         num, panel, pre, raw, row, strip, table, tag)
from .fmt import ago, chain_tag, count, money, pct


# ── 06 access ──────────────────────────────────────────────────────────
def access(root: str = ".") -> str:
    info = data.access(root)
    members = info["members"]
    member_rows = [row(cell(esc(handle), "mono"), cell(esc(role), ""),
                       raw(tag("admin", "warn") if role == "admin" else tag(role or "member", "plain")))
                   for handle, role in sorted(members.items())]
    team_rows = []
    for team in info["teams"]:
        roles = team.get("roles") or []
        team_rows.append(row(
            cell(team.get("name", "?"), "mono"),
            num(len(roles)),
            cell(", ".join(r.get("name", "?") for r in roles) or "—", "muted"),
            cell(", ".join(sorted({r.get("stage", "?") for r in roles})) or "—", "dim mono"),
        ))
    body = [
        head("06", "Access",
             "Who may ask the factory for work, and what an agent is allowed to be. "
             "The owner is an admin because ownership is not something a file can grant."),
        '<div class="grid g-12" style="margin-top:14px">',
        '<div class="grid" style="gap:14px">',
        panel("Members", table([("handle", ""), ("role", ""), ("", "")], member_rows,
                               empty="no members — add a handle to factory/authz/roles.json"),
              idx="06.1", flush=True,
              foot=f"owner_is_admin: {info['owner_is_admin']}"),
        panel("Teams", table([("team", ""), ("roles", "num"), ("role names", ""), ("stages", "")],
                             team_rows, empty="no teams"), idx="06.2", flush=True),
        "</div>",
        '<div class="grid" style="gap:14px">',
        panel("The rule", (
            '<div class="body muted" style="line-height:1.75;font-size:11.5px">'
            "An agent holds no credentials (R-005). It acts through the runner, on a branch, "
            "under a policy directory. Access here is not a login screen — it is the list of "
            "humans who can authorise work, and the team shapes an agent may be asked to run in."
            "</div>"), idx="06.3"),
        panel("OIDC", (
            f'<div class="body">' +
            ("".join(f'<div class="row" style="justify-content:space-between;padding:4px 0;'
                     f'border-bottom:1px solid var(--rule)"><span class="mono">{esc(name)}</span>'
                     f'{tag("set", "ok")}</div>' for name in info["oidc_env"])
             or empty("no OIDC environment present")) +
            '<div class="hint" style="margin-top:8px">Absent is not broken: the factory runs '
            'against a local forge without federation. It is simply unproven until a token exists.</div>'
            "</div>"), idx="06.4"),
        panel("Governance files", (
            '<div class="body">' + "".join(
                f'<div style="padding:3px 0" class="mono dim">{esc(p)}</div>'
                for p in info["protected_files"]) + "</div>"), idx="06.5"),
        "</div></div>",
    ]
    return "".join(body)


# ── 07 models & cost ───────────────────────────────────────────────────
def models(root: str = ".") -> str:
    info = data.models(root)
    route_rows = [row(cell(r.get("stage", "?"), "mono"), cell(r.get("model", "—"), ""),
                       cell(r.get("fallback") or "—", "dim"))
                  for r in info["routes"]]
    rates = info["rates"]
    rate_rows = []
    for name, rate in (rates.get("models") or {}).items() if isinstance(rates.get("models"), dict) else []:
        if isinstance(rate, dict):
            rate_rows.append(row(cell(name, "mono"),
                                 num(money(rate.get("input_per_mtok"))),
                                 num(money(rate.get("output_per_mtok")))))
    stage_items = sorted(info["per_stage_tokens"].items(), key=lambda kv: kv[1], reverse=True)
    top = stage_items[0][1] if stage_items else 1
    bar_items = [(name, tokens, f"{tokens:,}") for name, tokens in stage_items]

    body = [
        head("07", "Models & cost",
             "Routing is data, not code: a stage points at a model, with at most one fallback. "
             "Dollars are reported as measured when a rate exists and labelled estimated when it is derived."),
        panel("", strip([
            metric("measured spend", money(info["spend"]), "from run state", ""),
            metric("estimated", money(info["estimated"]), "rate × tokens", "warn" if info["estimated"] else ""),
            metric("stages routed", str(len(info["routes"])), "rows in routes.json", ""),
            metric("models priced", str(len(rate_rows)), "rows in rates.json", ""),
        ]), flush=True),
        '<div class="grid g2" style="margin-top:14px">',
        panel("Stage → model", table([("stage", ""), ("model", ""), ("fallback", "")],
                                     route_rows, empty="no routes.json — single-model behaviour"),
              idx="07.1", flush=True, foot=esc(info["notes"][:180])),
        panel("Rates", table([("model", ""), ("in / Mtok", "num"), ("out / Mtok", "num")],
                             rate_rows, empty="no rates — every cost is estimated"), idx="07.2", flush=True),
        "</div>",
        '<div class="grid g2" style="margin-top:14px">',
        panel("Tokens by stage", f'<div class="body">{bars(bar_items)}</div>' if bar_items
              else empty("no per-stage budget recorded in run state"), idx="07.3"),
        panel("Why the split matters", (
            '<div class="body muted" style="line-height:1.75;font-size:11.5px">'
            "A cost with no calibration is a guess wearing a dollar sign. The runner records "
            "tokens per stage; a rate turns them into money. When a rate is missing the page says "
            "<em>estimated</em>, and the board's per-done-run figure inherits that label. "
            "Nothing here rounds a guess up into a fact.</div>"), idx="07.4"),
        "</div>",
    ]
    return "".join(body)


# ── 08 library ─────────────────────────────────────────────────────────
def library(root: str = ".", slug: str = "") -> str:
    lib = data.library(root)
    if slug:
        item = next((x for x in lib["all"] if x["slug"] == slug), None)
        if item is None:
            return None
        back = a("/library", "← library")
        body = [head("08", item["title"], f'{item["kind"]} · {item["name"]} · {item["lines"]} lines',
                     action=back),
                panel(item["name"], doc(markdown.render(item["text"])), idx="08.1"),
                panel("Raw", pre(item["text"]), idx="08.2")]
        return "".join(body)

    def listing(items: list[dict], title: str, idx: str, note: str) -> str:
        rows = [row(raw(a(f"/library/{i['slug']}", i["name"]), "mono"),
                    cell(i["title"], "muted"),
                    num(i["lines"]))
                for i in items]
        return panel(title, table([("file", ""), ("title", ""), ("lines", "num")], rows,
                                  empty="nothing here"), idx=idx, flush=True, foot=note)

    body = [
        head("08", "Rules & playbooks",
             "The written law: numbered rules that constrain the loop, playbooks the agent is "
             "handed per stage, and the gate contracts it is judged against. Read them in place."),
        '<div class="grid g3" style="margin-top:14px">',
        listing(lib["rules"], f"Rules ({len(lib['rules'])})", "08.1",
                "R-00x · each one exists because a failure taught it"),
        listing(lib["playbooks"], f"Playbooks ({len(lib['playbooks'])})", "08.2",
                "handed to the agent per stage"),
        listing(lib["gates"], f"Gate contracts ({len(lib['gates'])})", "08.3",
                "the markdown always wins over the code"),
        "</div>",
    ]
    return "".join(body)


# ── 09 monitoring ──────────────────────────────────────────────────────
def monitor(root: str = ".") -> str:
    info = data.monitoring(root)
    runs = info["runs"]
    latest = runs[0] if runs else None
    check_rows = []
    if latest:
        for check in latest.get("checks") or latest.get("results") or []:
            ok = bool(check.get("ok") if "ok" in check else check.get("status") == "ok")
            check_rows.append(row(cell(esc(check.get("name", "?")), "mono"),
                                  raw(tag("pass", "ok") if ok else tag("fail", "bad")),
                                  cell(str(check.get("ms", check.get("duration_ms", "—")))),
                                  cell(esc(check.get("detail", "")), "muted")))
    passed = sum(1 for c in (latest or {}).get("checks", []) or [] if c.get("ok"))
    total = len((latest or {}).get("checks", []) or [])
    body = [
        head("09", "Monitoring",
             "Synthetic checks against the product surface. A monitor that has never run is not "
             "evidence of health — so the empty state says so.",
             action=button("Run monitors", "monitor", kind="primary")),
        panel("", strip([
            metric("runs recorded", str(info["count"]), "evidence/monitoring/", ""),
            metric("latest", (latest or {}).get("_file", "—")[:22],
                   (latest or {}).get("mode", ""), ""),
            metric("checks", f"{passed}/{total}" if total else "—", "passed",
                   "ok" if total and passed == total else ("warn" if total else "")),
        ]), flush=True),
        '<div class="grid g-21" style="margin-top:14px">',
        panel("Latest checks", table([("check", ""), ("state", ""), ("ms", "num"), ("detail", "")],
                                     check_rows, empty="no checks in the latest artifact"),
              idx="09.1", flush=True),
        panel("Artifacts", table(
            [("file", ""), ("mode", "")],
            [row(cell(r.get("_file", "?"), "mono dim"), cell(r.get("mode", "—")))
             for r in runs] or [], empty="nothing recorded"), idx="09.2", flush=True),
        "</div>",
    ]
    return "".join(body)
