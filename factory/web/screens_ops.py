"""Screens 06–09: access, models & cost, the library, monitoring."""
from __future__ import annotations

import os

from . import data, markdown
from .components import (a, bars, button, cell, doc, empty, esc, head, kv,
                         main_cell, metric, num, panel, pre, raw, row, strip,
                         table, tabs, tag)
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
            cell(", ".join(r.get("name", "?") for r in roles) or "-", "muted"),
            cell(", ".join(sorted({r.get("stage", "?") for r in roles})) or "-", "dim mono"),
        ))
    body = [
        head("Access",
             "Who may ask the factory for work, and what an agent is allowed to be. "
             "The owner is an admin because ownership is not something a file can grant."),
        '<div class="grid g-12" style="margin-top:14px">',
        '<div class="grid" style="gap:14px">',
        panel("Members", table([("handle", ""), ("role", ""), ("", "")], member_rows,
                               empty="no members: add a handle to factory/authz/roles.json"), flush=True,
              foot=f"owner_is_admin: {info['owner_is_admin']}"),
        panel("Teams", table([("team", ""), ("roles", "num"), ("role names", ""), ("stages", "")],
                             team_rows, empty="no teams"), flush=True),
        "</div>",
        '<div class="grid" style="gap:14px">',
        panel("The rule", (
            '<div class="body prose" >'
            "An agent holds no credentials (R-005). It acts through the runner, on a branch, "
            "under a policy directory. Access here is not a login screen: it is the list of "
            "humans who can authorise work, and the team shapes an agent may be asked to run in."
            "</div>")),
        panel("OIDC", (
            f'<div class="body">' +
            ("".join(f'<div class="row" style="justify-content:space-between;padding:4px 0;'
                     f'border-bottom:1px solid var(--rule)"><span class="mono">{esc(name)}</span>'
                     f'{tag("set", "ok")}</div>' for name in info["oidc_env"])
             or empty("no OIDC environment present")) +
            '<div class="hint" style="margin-top:8px">Absent is not broken: the factory runs '
            'against a local forge without federation. It is simply unproven until a token exists.</div>'
            "</div>")),
        panel("Governance files", (
            '<div class="body">' + "".join(
                f'<div style="padding:3px 0" class="mono dim">{esc(p)}</div>'
                for p in info["protected_files"]) + "</div>")),
        "</div></div>",
    ]
    return "".join(body)


# ── 07 models & cost ───────────────────────────────────────────────────
def models(root: str = ".") -> str:
    info = data.models(root)
    route_rows = [row(cell(r.get("stage", "?"), "mono"), cell(r.get("model", "-"), ""),
                       cell(r.get("fallback") or "-", "dim"))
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
        head("Models & cost",
             "Routing is data, not code: a stage points at a model, with at most one fallback. "
             "Dollars are reported as measured when a rate exists and labelled estimated when it is derived."),
        strip([
            metric("measured spend", money(info["spend"]), "from run state", ""),
            metric("estimated", money(info["estimated"]), "rate × tokens", "warn" if info["estimated"] else ""),
            metric("stages routed", str(len(info["routes"])), "rows in routes.json", ""),
            metric("models priced", str(len(rate_rows)), "rows in rates.json", ""),
        ]),
        '<div class="grid g2" style="margin-top:14px">',
        panel("Stage → model", table([("stage", ""), ("model", ""), ("fallback", "")],
                                     route_rows, empty="no routes.json: single-model behaviour"), flush=True, foot=esc(info["notes"][:180])),
        panel("Rates", table([("model", ""), ("in / Mtok", "num"), ("out / Mtok", "num")],
                             rate_rows, empty="no rates: every cost is estimated"), flush=True),
        "</div>",
        '<div class="grid g2" style="margin-top:14px">',
        panel("Tokens by stage", f'<div class="body">{bars(bar_items)}</div>' if bar_items
              else empty("no per-stage budget recorded in run state")),
        panel("Why the split matters", (
            '<div class="body prose" >'
            "A cost with no calibration is a guess wearing a dollar sign. The runner records "
            "tokens per stage; a rate turns them into money. When a rate is missing the page says "
            "<em>estimated</em>, and the board’s per-done-run figure inherits that label. "
            "Nothing here rounds a guess up into a fact.</div>")),
        "</div>",
    ]
    return "".join(body)


# ── 08 library ─────────────────────────────────────────────────────────
def library(root: str = ".", slug: str = "", tab: str = "rules") -> str:
    """The written law, as three tabs rather than three columns: rules, playbooks
    and gate contracts are different kinds of document and are read one at a time."""
    lib = data.library(root)
    if slug:
        # The router lowercases the path, so compare the same way. A rule at
        # /library/R-005-… is reachable as /library/r-005-… too.
        slug = slug.lower()
        item = next((x for x in lib["all"] if x["slug"].lower() == slug), None)
        if item is None:
            return None
        body = [head(item["title"], f'{item["kind"]} · {item["name"]} · {item["lines"]} lines',
                     crumb=f'<a href="/library">Rules &amp; playbooks</a> / {esc(item["name"])}',
                     action=a("/library", "← All documents", cls="btn")),
                panel(item["name"], doc(markdown.render(item["text"]))),
                panel("Raw source", pre(item["text"]))]
        return "".join(body)

    sets = (
        ("rules", f'Rules <span class="badge">{len(lib["rules"])}</span>', lib["rules"],
         "R-00x · each one exists because a failure taught it"),
        ("playbooks", f'Playbooks <span class="badge">{len(lib["playbooks"])}</span>', lib["playbooks"],
         "handed to the agent per stage"),
        ("gates", f'Gate contracts <span class="badge">{len(lib["gates"])}</span>', lib["gates"],
         "the markdown always wins over the code"),
    )
    active = tab if tab in {k for k, *_ in sets} else "rules"
    tabbar = tabs([(label, f"/library?tab={key}", key) for key, label, _items, _note in sets], active)
    _key, _label, items, note = next(x for x in sets if x[0] == active)

    rows = [row(main_cell(i["name"], i["title"], href=f"/library/{i['slug']}"),
                num(i["lines"]),
                cell("", ""))
            for i in items]
    body = [
        head("Rules & playbooks",
             "The written law: numbered rules that constrain the loop, playbooks the agent is "
             "handed per stage, and the gate contracts it is judged against. Read them in place.",
             crumb="Govern / Rules & playbooks", tabbar=tabbar),
        panel("", table([("document", ""), ("lines", "num")], rows,
                        empty="nothing in this set"), flush=True, foot=note),
        panel("Why these are tabs and not a tree",
              '<div class="body prose" style="line-height:1.75;max-width:86ch">'
              "Each document is short and is cited by identifier: R-005, the build playbook, the "
              "quality gate. Three tabs beat a navigation tree for a set this small, and the count "
              "on each tab is the honest size of the set.</div>"),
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
                                  cell(str(check.get("ms", check.get("duration_ms", "-")))),
                                  cell(esc(check.get("detail", "")), "muted")))
    passed = sum(1 for c in (latest or {}).get("checks", []) or [] if c.get("ok"))
    total = len((latest or {}).get("checks", []) or [])
    body = [
        head("Monitoring",
             "Synthetic checks against the product surface. A monitor that has never run is not "
             "evidence of health: so the empty state says so.",
             action=button("Run monitors", "monitor", kind="primary")),
        strip([
            metric("runs recorded", str(info["count"]), "evidence/monitoring/", ""),
            metric("latest", (latest or {}).get("_file", "-")[:22],
                   (latest or {}).get("mode", ""), ""),
            metric("checks", f"{passed}/{total}" if total else "-", "passed",
                   "ok" if total and passed == total else ("warn" if total else "")),
        ]),
        '<div class="grid g-21" style="margin-top:14px">',
        panel("Latest checks", table([("check", ""), ("state", ""), ("ms", "num"), ("detail", "")],
                                     check_rows, empty="no checks in the latest artifact"), flush=True),
        panel("Artifacts", table(
            [("file", ""), ("mode", "")],
            [row(cell(r.get("_file", "?"), "mono dim"), cell(r.get("mode", "-")))
             for r in runs] or [], empty="nothing recorded"), flush=True),
        "</div>",
    ]
    return "".join(body)
