"""Screens 14–15: setup and the job log.

Setup is the answer to "how do I turn all of this on?" without reading a
runbook. Every row states a fact that was actually checked, the command that
fixes it, and whether it is required for the next step or merely unproven.
"""
from __future__ import annotations

import time

from . import data, jobs
from .components import (a, button, cell, empty, esc, head, metric, num, panel,
                         pre, raw, row, strip, table, tag)
from .fmt import ago, count


def _step(number: str, title: str, state: tuple[str, str], detail: str,
          action: str = "", command: str = "") -> str:
    kind, text = state
    cmd = f'<code class="cmd">{esc(command)}</code>' if command else ""
    return (f'<div class="step">'
            f'<span class="n">{esc(number)}</span>'
            f'<div class="s-body"><b>{esc(title)}</b>'
            f'<p>{detail}</p>{cmd}</div>'
            f'<div class="s-act">{tag(text, kind)}{action}</div>'
            f"</div>")


def setup(root: str = ".") -> str:
    info = data.setup(root)
    env = info["env"]
    token_set = info["forge_token"]
    agent = next((c for c in info["cli_agents"] if c["path"]), None)
    ready = [p for p in info["profiles"] if p.get("ok")]
    workflows = info["workflows"]
    dirs_ok = all(d["exists"] for d in info["evidence_dirs"])
    gate = info["gate_file"]

    steps = [
        _step("01", "Runtime", ("ok", f"python {info['python']}"),
              f"git: {info['git'] or 'not found'} · gh: {info['gh'] or 'not found'}",
              command="python3 --version"),
        _step("02", "Forge credentials", ("ok", "token present") if token_set else ("warn", "not set"),
              "GH_TOKEN or GITHUB_TOKEN. Without one the factory runs against the local stub "
              "forge: every offline feature works, and nothing touches GitHub.",
              command="gh auth login   # or: export GH_TOKEN=…"),
        _step("03", "Agent CLI", ("ok", agent["name"]) if agent else ("warn", "none on PATH"),
              "A tick needs a coding agent. Offline simulation does not.",
              command="which claude  # or codex"),
        _step("04", "Profiles", ("ok", f"{len(ready)}/{len(info['profiles'])} ready")
              if ready and len(ready) == len(info["profiles"]) else ("warn", f"{len(ready)}/{len(info['profiles'])} ready"),
              "A profile is agent + forge + budget + policy, in one file. Run preflight before a tick.",
              action=button("Preflight", "preflight", kind="sm"),
              command="python3 -m factory.runner.runner profiles"),
        _step("05", "Quality gate", ("ok", "present") if gate else ("bad", "missing"),
              "factory/gates/quality-gate.md is the contract the gate enforces.",
              command="ls factory/gates/"),
        _step("06", "Workflows", ("ok", f"{len(workflows)} installed") if workflows else ("bad", "none"),
              ", ".join(workflows) or "no .github/workflows: nothing can tick",
              command="ls .github/workflows"),
        _step("07", "Evidence directories",
              ("ok", "all present") if dirs_ok else ("warn", "some missing"),
              ", ".join(f"{d['name']}{'' if d['exists'] else ' (missing)'}" for d in info["evidence_dirs"]),
              command="make simulate"),
        _step("08", "Branch protection", ("warn", "unchecked"),
              "Governance §5 says main is protected. This checks it against the live ruleset: "
              "it needs an admin token to read, so it can honestly fail.",
              action=button("Check", "protect-check", kind="sm"),
              command="make protect-check"),
        _step("09", "First run", ("ok", "available") if dirs_ok else ("warn", "run one first"),
              "Six scripted scenarios through the real state machine. Writes new evidence; "
              "nothing is pushed anywhere.",
              action=button("Simulate", "simulate", kind="sm", confirm="writes six new runs to evidence/runs/")),
    ]

    body = [
        head("Setup",
             "Nine steps from a clone to a working loop. Each state below was checked on this "
             "request: a tick with no reason behind it would be decoration.",
             action=button("Doctor", "doctor", kind="primary")),
        strip([
            metric("ready profiles", f"{len(ready)}/{len(info['profiles'])}", "agent + forge + policy",
                   "ok" if ready else "warn"),
            metric("forge token", "set" if token_set else "absent", "GH_TOKEN / GITHUB_TOKEN",
                   "ok" if token_set else "warn"),
            metric("workflows", str(len(workflows)), ".github/workflows", ""),
            metric("repo", info["repo"], f"owner {info['owner']}", ""),
        ]),
        '<div class="grid g-21 mt16">',
        panel("Checklist", "".join(steps), flush=True),
        '<div class="grid">',
        panel("Environment", table(
            [("name", ""), ("state", "")],
            [row(cell(e["name"], "mono"),
                 raw(tag("set", "ok") if e["set"] else tag("absent", "plain")))
             for e in env], empty="no environment variables inspected"), flush=True,
            foot="names only: the UI never reads a value"),
        panel("Profiles", table(
            [("profile", ""), ("agent", ""), ("problems", "num")],
            [row(cell(p.get("name", "?"), "mono"), cell(p.get("agent", "-")),
                 num(str(len(p.get("problems") or []))
                     if not p.get("ok") else "0"))
             for p in info["profiles"]], empty="no profiles in deploy/profiles"), flush=True),
        panel("Recent jobs", table(
            [("job", ""), ("when", ""), ("exit", "num")],
            [row(raw(a(f"/jobs/{j['id']}", j.get("name", "?")), "mono"),
                 cell(ago(time.strftime('%Y-%m-%dT%H:%M:%S+00:00',
                                        time.gmtime(j.get("ended") or j.get("started") or 0))), "dim"),
                 cell(str(j.get("rc")) if j.get("rc") is not None else "-"))
             for j in jobs.recent(root, 6)], empty="nothing yet"), flush=True),
        "</div></div>",
    ]
    return "".join(body)


def jobs_page(root: str = ".", job_id: str = "") -> str | None:
    if job_id:
        job = jobs.get(root, job_id)
        if job is None:
            return None
        body = [
            head(job.get("name", "job"),
                 f'{job["id"]} · exit {job.get("rc")} · {job.get("status")}',
                 crumb=f'Configure / <a href="/jobs">Job log</a> / {esc(job["id"])}',
                 action=a("/jobs", "← all jobs")),
            panel("Command", pre("$ " + " ".join(job.get("argv") or []), max_height="80px")),
            panel("Output", f'<div class="body"><pre id="job-log" data-job-id="{esc(job["id"])}">'
                            f'{esc(job.get("log_text", ""))}</pre></div>',
                  meta=job.get("status", "")),
            panel("Audit", pre("\n".join(
                f'{e.get("ts", "")}  {e.get("event", "")}  {e.get("job", "")}  rc={e.get("rc", "-")}'
                for e in jobs.read_audit(root, 200) if e.get("job") == job["id"]) or "no audit lines")),
        ]
        return "".join(body)

    audit = jobs.read_audit(root, 200)
    runs_list = jobs.recent(root, 40)
    rows = [row(raw(a(f"/jobs/{j['id']}", j.get("name", "?")), "mono"),
                raw(tag(j.get("status", "?"), {"ok": "ok", "failed": "bad",
                                                "running": "warn", "timeout": "bad"}.get(
                    j.get("status", ""), "plain"))),
                cell(str(j.get("rc")) if j.get("rc") is not None else "-"),
                num(f'{j.get("duration") or 0:.2f}s'),
                cell(esc(" ".join((j.get("argv") or [])[1:])[:90]), "dim mono"))
            for j in runs_list]
    spec_rows = [row(cell(s.name, "mono"), cell(s.label, ""),
                     raw(tag("writes", "warn") if s.mutating else tag("read-only", "plain")),
                     cell(esc(s.why), "muted"))
                 for s in jobs.SPECS]
    body = [
        head("Job log",
             "Every button in this UI is a name in one registry, with a fixed argv and an audit "
             "line. There is no free-form command anywhere behind this surface."),
        strip([
            metric("jobs run", count(len(runs_list)), "from this UI"),
            metric("succeeded", count(sum(1 for j in runs_list if j.get("status") == "ok")),
                   "exit 0", "ok"),
            metric("failed", count(sum(1 for j in runs_list if j.get("status") in ("failed", "timeout"))),
                   "exit non-zero", "bad"),
            metric("registry", count(len(jobs.SPECS)), "named jobs, no free-form command"),
        ]),
        panel("Recent jobs", table(
            [("job", ""), ("state", ""), ("exit", "num"), ("took", "num"), ("argv", "")],
            rows, empty="nothing has been run from this UI yet"), flush=True),
        panel("The registry", table(
            [("name", ""), ("what it does", ""), ("writes", ""), ("why it exists", "")],
            spec_rows), flush=True,
            foot="parameters are validated against whitelists read from disk (profiles, run ids)"),
        panel("Audit trail", pre("\n".join(
            f'{e.get("ts", "")}  {e.get("event", "")}  {e.get("name") or e.get("file") or ""}  '
            f'rc={e.get("rc", "-")}' for e in audit[:40]) or "no audit lines")),
    ]
    return "".join(body)
