"""Screens 10–13: evals, review, evidence, security — the proof surfaces.

These four exist to answer "how do you know?". Each one states what it measured,
how, and what it deliberately did not measure.
"""
from __future__ import annotations

import os

from . import data, policyedit
from .components import (a, button, cell, empty, esc, head, kv, main_cell,
                         metric, num, panel, pre, raw, row, strip, table,
                         tabs, tag, trace)
from .fmt import ago, chain_tag, count, money, pct, secs


# ── 10 evals ───────────────────────────────────────────────────────────
def evals(root: str = ".") -> str:
    view = data.evals(root)
    if view.get("error"):
        return "".join([head("Evals", "the frozen case set"),
                        panel("Cannot score", pre(view["error"]) + empty("no cases") )])
    totals = view["totals"]
    descriptions = {m["case_id"]: m["description"] for m in view.get("meta", [])}
    rows = []
    for case in view["cases"]:
        first = (case.get("attempts") or [{}])[0]
        metrics = first.get("metrics") or {}
        checks = first.get("checks") or []
        failed = [c for c in checks if c.get("status") == "fail"]
        skipped = [c for c in checks if c.get("status") == "skip"]
        verdict = tag("pass", "ok") if case["pass_at_k"] and not failed else tag("fail", "bad")
        detail = ("; ".join(f"{c['name']}: {c['detail'][:70]}" for c in failed)
                  or (f"{len(skipped)} skipped" if skipped else "all checks ran"))
        rows.append(row(
            cell(case["case"], "mono"),
            cell(esc(descriptions.get(case["case"], "")[:80]), "muted"),
            raw(verdict),
            cell(esc(detail), "dim"),
            num(count(metrics.get("tokens"))),
            num(money(metrics.get("cost_usd"))),
            cell(str(metrics.get("fix_rounds", "—"))),
            num(secs(metrics.get("duration_seconds"))),
        ))
    drift = view.get("drift") or []
    body = [
        head("Evals",
             "The frozen case set, scored now, against a recorded baseline. These are simulated "
             "runs: this measures the harness against its own contract, not a model's skill.",
             action=button("Score now", "evals", kind="primary")),
        strip([
            metric("cases", str(totals.get("cases", 0)), "frozen fixtures", ""),
            metric("pass@1", pct(totals.get("pass_at_1")), "mean per attempt",
                   "ok" if totals.get("pass_at_1") == 1 else "warn"),
            metric("solved", f"{totals.get('solved', 0)}/{totals.get('cases', 0)}", "cases",
                   "ok" if totals.get("solved") == totals.get("cases") else "bad"),
            metric("tokens", count(totals.get("tokens")), "across attempts", ""),
            metric("cost", money(totals.get("cost_usd")),
                   f"{money(totals.get('cost_per_solved_case_usd'))} / solved case", ""),
            metric("drift", str(len(drift)) if drift else "none", "vs evals/baseline.json",
                   "bad" if drift else "ok"),
        ]),
        panel("Cases", table(
            [("case", ""), ("what it is", ""), ("result", ""), ("checks", ""),
             ("tokens", "num"), ("cost", "num"), ("rounds", "num"), ("wall clock", "num")],
            rows, empty="no cases found"), flush=True,
            foot=("baseline drift: " + esc("; ".join(drift))) if drift else
                 "no baseline drift — the recorded numbers still hold"),
        '<div class="grid g2" style="margin-top:14px">',
        panel("What is scored, and what is not", (
            '<div class="body muted" style="line-height:1.75;font-size:11.5px">'
            "<b>Scored:</b> the contract — outcome, gate decisions, budget ceiling, fix rounds, "
            "both hash chains, and the presence of a PR body that tells the truth.<br><br>"
            "<b>Not scored:</b> wall-clock. These runs are simulated; a 0.1 s duration would be "
            "theatre. The column is shown because hiding a measurement is worse than a small one.<br><br>"
            "<b>Not scored:</b> whether the code is good. That is what the review pass and a human "
            "are for.</div>")),
        panel("Adding a case", (
            '<div class="body">' + pre(
                "python3 -m factory.runner.runner simulate\n"
                "python3 -m factory.evals --digest evidence/runs/<run-id>\n"
                "# write evals/cases/<id>.json with that digest\n"
                "python3 -m factory.evals --record-baseline", max_height="200px")
            + '<div class="hint">The digest pins the fixture: a case whose evidence changes is '
              "a case that must be re-recorded on purpose.</div></div>")),
        "</div>",
    ]
    return "".join(body)


# ── 11 review ──────────────────────────────────────────────────────────
def review(root: str = ".") -> str:
    recent = [j for j in __import__("factory.web.jobs", fromlist=["recent"]).recent(root, 40)
              if j.get("name") == "review"]
    last = recent[0] if recent else None
    last_block = ""
    if last:
        pairs = [("job", esc(last["id"])), ("status", esc(last["status"])),
                 ("exit", esc(last["rc"])), ("log", a("/jobs/" + str(last["id"]), "open"))]
        last_block = '<div class="body">' + kv(pairs) + "</div>"
    body = [
        head("Review",
             "A first-party review pass: diff + gate policy + secret scanner. It blocks secrets "
             "and protected paths, flags size and style, and never calls silence an approval.",
             action=button("Review branch", "review", kind="primary")),
        '<div class="grid g-21" style="margin-top:14px">',
        panel("Review an arbitrary diff", (
            '<div class="body">'
            '<label class="field"><span>unified diff</span>'
            '<textarea id="diff-text" spellcheck="false" rows="14" style="min-height:220px" placeholder="diff --git a/x b/x&#10;--- a/x&#10;+++ b/x&#10;@@ -0,0 +1,1 @@&#10;+print(1)"></textarea></label>'
            '<div class="row"><button class="btn primary" id="review-paste">Review this diff</button>'
            '<label class="row" style="gap:6px"><input type="checkbox" id="review-json"> '
            '<span class="muted" style="font-size:11px">machine-readable</span></label>'
            '<span id="review-state" class="muted"></span></div>'
            '<div id="review-out" style="margin-top:12px"></div>'
            '<div class="hint">Pasted diffs are reviewed in-process. Nothing is written to disk, '
            'and nothing is executed.</div></div>')),
        panel("What each rule means", (
            '<div class="body">' + table(
                [("rule", ""), ("severity", ""), ("why", "")],
                [row(cell(r, "mono"), raw(tag(s, "warn" if s in ("High", "Medium") else "plain")),
                     cell(why, "muted"))
                 for r, s, why in (
                     ("secret-shape", "High", "a shape match is not arguable"),
                     ("protected-path", "Medium", ".github, deploy, governance, security"),
                     ("no-test-change", "Medium", "source moved without a test"),
                     ("dependency-change", "Medium", "a supply-chain decision, not a nit"),
                     ("debug-leftover", "Low", "flagged, never hidden"),
                     ("oversized-diff", "Medium", "too big to review in one pass"),
                     ("high-entropy", "Low", "a hint, capped at three"),
                 )]) + "</div>")),
        "</div>",
        panel("Last branch review", (
            last_block if last_block else empty("this UI has not run a review yet", "make review"))),
    ]
    return "".join(body)


# ── 12 evidence ────────────────────────────────────────────────────────
def evidence(root: str = ".", tab: str = "chains") -> str:
    """The audit view. Tabs because the three questions — does it verify, what was
    sealed, what was decided — are asked at different times by different people."""
    info = data.evidence(root)
    chains = info["chains"]
    no_chain = sum(1 for c in chains if not c["has_ledger"])
    active = tab if tab in ("chains", "sealed", "decisions") else "chains"
    tabbar = tabs([
        (f'Chains <span class="badge">{len(chains)}</span>', "/evidence?tab=chains", "chains"),
        (f'Sealed &amp; live <span class="badge">{len(info["sealed"]) + len(info["live"])}</span>',
         "/evidence?tab=sealed", "sealed"),
        (f'Decisions <span class="badge">{len(info["decisions"])}</span>',
         "/evidence?tab=decisions", "decisions"),
    ], active)

    body = [
        head("Evidence",
             "Both hash chains are verified before a run is shown anywhere in this UI. This is the "
             "audit view: what exists, what verifies, and what does not.",
             crumb="Prove / Evidence", tabbar=tabbar),
        strip([
            metric("runs", str(len(chains)), "directories"),
            metric("verified", str(info["verified"]), "ledger chains",
                   "ok" if not info["broken"] else "bad"),
            metric("broken", str(len(info["broken"])), "must be investigated",
                   "bad" if info["broken"] else "ok"),
            metric("no chain", str(no_chain), "legacy fixtures", "warn" if no_chain else ""),
            metric("sealed", str(len(info["sealed"])), "exports"),
            metric("live", str(len(info["live"])), "G4 artifacts"),
        ]),
    ]

    if active == "chains":
        rows = [row(main_cell(c["run_id"], f'{count(c["entries"])} entries', href=f"/runs/{c['run_id']}"),
                    raw(chain_tag("ok" if c["ok"] else ("absent" if not c["has_ledger"] else "broken"))),
                    cell(esc("; ".join(c["problems"][:2])), "dim"))
                for c in chains]
        body.append(panel("Ledger chains", table(
            [("run", ""), ("ledger", ""), ("problems", "")], rows, empty="no runs on disk"),
            flush=True, foot=f"root: {esc(info['root'])}"))
        body.append(panel("How to verify from a shell", pre(
            "python3 -m factory.runner.ledger verify evidence/runs/<id>/ledger.jsonl\n"
            "python3 -m factory.runner.runner replay <id>          # full trace, re-verified\n"
            "make board                                            # exits 1 if any chain is broken",
            max_height="120px"), meta="the UI runs the same check on every request"))
    elif active == "sealed":
        body.append('<div class="grid g2">')
        body.append(panel("Sealed exports", pre("\n".join(info["sealed"]) or "nothing sealed"),
                          foot="sealed exports carry their own digest"))
        body.append(panel("Live (G4)", pre("\n".join(info["live"]) or "no G4 artifacts — run the G4 jobs"),
                          action=button("G4 board", "g4", kind="sm")))
        body.append("</div>")
    else:
        body.append(panel("Sealed decisions", pre("\n".join(info["decisions"]) or "no sealed decisions"),
                          meta="one line per decision, as recorded"))
    return "".join(body)


# ── 13 security ────────────────────────────────────────────────────────
def security(root: str = ".", tab: str = "patterns") -> str:
    info = data.security(root)
    allow_rows = []
    for entry in info["allowlist_entries"]:
        if isinstance(entry, dict):
            allow_rows.append(row(cell(esc(entry.get("pattern", "?"))[:70], "mono"),
                                  cell(esc(entry.get("reason", entry.get("why", ""))), "muted"),
                                  cell(esc(entry.get("paths", entry.get("path", "—"))), "dim")))
    active = tab if tab in ("patterns", "allowlist", "scans") else "patterns"
    tabbar = tabs([
        (f'Patterns <span class="badge">{len(info["patterns"])}</span>',
         "/security?tab=patterns", "patterns"),
        (f'Allowlist <span class="badge">{len(info["allowlist_entries"])}</span>',
         "/security?tab=allowlist", "allowlist"),
        (f'Scans <span class="badge">{len(info["evidence"])}</span>',
         "/security?tab=scans", "scans"),
    ], active)

    body = [
        head("Security",
             "The scanner that stands between a secret and a commit. High-confidence shapes block; "
             "entropy is a hint; the allowlist is a decision someone signed their name to.",
             crumb="Prove / Security",
             action=button("Scan the diff", "scan", kind="primary"), tabbar=tabbar),
        strip([
            metric("secret patterns", str(len(info["patterns"])), "shape matches",
                   "ok" if info["patterns"] else "warn"),
            metric("entropy rule", f">{info['entropy_threshold']} bits",
                   f"min length {info['entropy_min_len']}"),
            metric("allowlist", str(len(info["allowlist_entries"])), "entries, each with a reason"),
            metric("scan artifacts", str(len(info["evidence"])), "evidence/security/"),
        ]),
    ]

    if active == "patterns":
        body.append(panel("Shapes that block", "".join(
            f'<div class="row" style="justify-content:space-between;padding:8px 0;'
            f'border-bottom:1px solid var(--border)"><span class="mono">{esc(p)}</span>'
            f'{tag("masked on report", "plain")}</div>' for p in info["patterns"])
            + '<div class="hint">A match is never echoed back in full — the report shows a masked '
              'form, so a finding cannot leak the thing it found.</div>'))
    elif active == "allowlist":
        body.append(panel("Allowlist", table(
            [("pattern", ""), ("reason", ""), ("paths", "")], allow_rows,
            empty="allowlist is empty"), flush=True,
            foot=f'{esc(info["allowlist_path"])} · sha {esc(info["allowlist_sha"])}'))
    else:
        body.append(panel("Scan artifacts", "".join(
            f'<div style="padding:5px 0;border-bottom:1px solid var(--border)" class="mono dim">'
            f'{esc(name)}</div>' for name in info["evidence"])
            or empty("no scan artifacts yet", "scan the diff"), flush=True,
            foot="evidence/security/ — one file per scan"))
    return "".join(body)
