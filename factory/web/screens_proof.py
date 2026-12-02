"""Screens 10–13: evals, review, evidence, security — the proof surfaces.

These four exist to answer "how do you know?". Each one states what it measured,
how, and what it deliberately did not measure.
"""
from __future__ import annotations

import os

from . import data, policyedit
from .components import (a, button, cell, empty, esc, head, kv, metric, num, panel,
                         pre, raw, row, strip, table, tag, trace)
from .fmt import ago, chain_tag, count, money, pct, secs


# ── 10 evals ───────────────────────────────────────────────────────────
def evals(root: str = ".") -> str:
    view = data.evals(root)
    if view.get("error"):
        return "".join([head("10", "Evals", "the frozen case set"),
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
        head("10", "Evals",
             "The frozen case set, scored now, against a recorded baseline. These are simulated "
             "runs: this measures the harness against its own contract, not a model's skill.",
             action=button("Score now", "evals", kind="primary")),
        panel("", strip([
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
        ]), flush=True),
        panel("Cases", table(
            [("case", ""), ("what it is", ""), ("result", ""), ("checks", ""),
             ("tokens", "num"), ("cost", "num"), ("rounds", "num"), ("wall clock", "num")],
            rows, empty="no cases found"), idx="10.1", flush=True,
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
            "are for.</div>"), idx="10.2"),
        panel("Adding a case", (
            '<div class="body">' + pre(
                "python3 -m factory.runner.runner simulate\n"
                "python3 -m factory.evals --digest evidence/runs/<run-id>\n"
                "# write evals/cases/<id>.json with that digest\n"
                "python3 -m factory.evals --record-baseline", max_height="200px")
            + '<div class="hint">The digest pins the fixture: a case whose evidence changes is '
              "a case that must be re-recorded on purpose.</div></div>"), idx="10.3"),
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
        head("11", "Review",
             "A first-party review pass: diff + gate policy + secret scanner. It blocks secrets "
             "and protected paths, flags size and style, and never calls silence an approval.",
             action=button("Review branch", "review", kind="primary")),
        '<div class="grid g-21" style="margin-top:14px">',
        panel("Review an arbitrary diff", (
            '<div class="body">'
            '<label class="field"><span>unified diff</span>'
            '<textarea id="diff-text" spellcheck="false" placeholder="diff --git a/x b/x&#10;--- a/x&#10;+++ b/x&#10;@@ -0,0 +1,1 @@&#10;+print(1)"></textarea></label>'
            '<div class="row"><button class="btn primary" id="review-paste">Review this diff</button>'
            '<label class="row" style="gap:6px"><input type="checkbox" id="review-json"> '
            '<span class="muted" style="font-size:11px">machine-readable</span></label>'
            '<span id="review-state" class="muted"></span></div>'
            '<div id="review-out" style="margin-top:12px"></div>'
            '<div class="hint">Pasted diffs are reviewed in-process. Nothing is written to disk, '
            'and nothing is executed.</div></div>'), idx="11.1"),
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
                 )]) + "</div>"), idx="11.2"),
        "</div>",
        panel("Last branch review", (
            last_block if last_block else empty("this UI has not run a review yet", "make review")),
            idx="11.3"),
    ]
    return "".join(body)


# ── 12 evidence ────────────────────────────────────────────────────────
def evidence(root: str = ".") -> str:
    info = data.evidence(root)
    chains = info["chains"]
    rows = [row(raw(a(f"/runs/{c['run_id']}", c["run_id"]), "mono"),
                num(count(c["entries"])),
                raw(chain_tag("ok" if c["ok"] else ("absent" if not c["has_ledger"] else "broken"))),
                cell(esc("; ".join(c["problems"][:2])), "dim"))
            for c in chains]
    body = [
        head("12", "Evidence",
             "Both hash chains are verified before a run is shown anywhere in this UI. "
             "This screen is the audit view: what exists, what verifies, and what does not."),
        panel("", strip([
            metric("runs", str(len(chains)), "directories", ""),
            metric("verified", str(info["verified"]), "ledger chains",
                   "ok" if not info["broken"] else "bad"),
            metric("broken", str(len(info["broken"])), "must be investigated",
                   "bad" if info["broken"] else "ok"),
            metric("no chain", str(sum(1 for c in chains if not c["has_ledger"])), "legacy fixtures", "warn"),
            metric("sealed", str(len(info["sealed"])), "exports", ""),
            metric("live", str(len(info["live"])), "G4 artifacts", ""),
        ]), flush=True),
        panel("Chains", table(
            [("run", ""), ("entries", "num"), ("ledger", ""), ("problems", "")],
            rows, empty="no runs on disk"), idx="12.1", flush=True,
            foot=f"root: {esc(info['root'])}"),
        '<div class="grid g3" style="margin-top:14px">',
        panel("Sealed", pre("\n".join(info["sealed"]) or "nothing sealed"), idx="12.2"),
        panel("Live (G4)", pre("\n".join(info["live"]) or "no G4 artifacts — run the G4 jobs"),
              idx="12.3", action=button("G4 board", "g4", kind="sm")),
        panel("Decisions", pre("\n".join(info["decisions"]) or "no sealed decisions"), idx="12.4"),
        "</div>",
        panel("How to verify from a shell", (
            '<div class="body">' + pre(
                "python3 -m factory.runner.ledger verify evidence/runs/<id>/ledger.jsonl\n"
                "python3 -m factory.runner.runner replay <id>          # full trace, re-verified\n"
                "make board                                            # exits 1 if any chain is broken",
                max_height="120px") + "</div>"), idx="12.5"),
    ]
    return "".join(body)


# ── 13 security ────────────────────────────────────────────────────────
def security(root: str = ".") -> str:
    info = data.security(root)
    allow_rows = []
    for entry in info["allowlist_entries"]:
        if isinstance(entry, dict):
            allow_rows.append(row(cell(esc(entry.get("pattern", "?"))[:70], "mono"),
                                  cell(esc(entry.get("reason", entry.get("why", ""))), "muted"),
                                  cell(esc(entry.get("paths", entry.get("path", "—"))), "dim")))
    body = [
        head("13", "Security",
             "The scanner that stands between a secret and a commit. High-confidence shapes block; "
             "entropy is a hint; the allowlist is a decision someone signed their name to.",
             action=button("Scan the diff", "scan", kind="primary")),
        panel("", strip([
            metric("secret patterns", str(len(info["patterns"])), "shape matches",
                   "ok" if info["patterns"] else "warn"),
            metric("entropy rule", f">{info['entropy_threshold']} bits",
                   f"min length {info['entropy_min_len']}", ""),
            metric("allowlist", str(len(info["allowlist_entries"])), "entries, each with a reason", ""),
            metric("scan artifacts", str(len(info["evidence"])), "evidence/security/", ""),
        ]), flush=True),
        '<div class="grid g2" style="margin-top:14px">',
        panel("Patterns", (
            '<div class="body">' + "".join(
                f'<div class="row" style="justify-content:space-between;padding:3px 0;'
                f'border-bottom:1px solid var(--rule)"><span class="mono dim">{esc(p)}</span>'
                f'{tag("masked on report", "plain")}</div>' for p in info["patterns"])
            + '<div class="hint" style="margin-top:8px">A match is never echoed back in full — '
              'the report shows a masked form, so a finding cannot leak the thing it found.</div>'
            "</div>"), idx="13.1"),
        panel("Allowlist", (
            (table([("pattern", ""), ("reason", ""), ("paths", "")], allow_rows)
             if allow_rows else empty("allowlist is empty"))
            + f'<div class="foot">{esc(info["allowlist_path"])} · sha {esc(info["allowlist_sha"])}</div>'),
            idx="13.2", flush=True),
        "</div>",
        panel("Last scan", (
            '<div class="body">' + ("".join(
                f'<div style="padding:3px 0" class="mono dim">{esc(name)}</div>'
                for name in info["evidence"]) or empty("no scan artifacts yet", "scan the diff"))
            + "</div>"), idx="13.3"),
    ]
    return "".join(body)
