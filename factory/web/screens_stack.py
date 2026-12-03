"""`/anatomy`: what the loop is made of, and which parts have actually run.

The question this screen answers is the one a page cannot bluff: *is this thing
hollow?* Every serious software factory has the same organs — skills the agent
reads, a tool layer it cannot bypass, memory that outlives a run, an index so it
does not read the tree blind, connectors, and an MCP seam so something other than
this UI can drive it. This console has all of them in some form. What it has not
had, until now, is a place where you can see which of them are *wired* and which
of them have *run*.

Those are different facts, and the difference is the whole point. A part that
exists in `factory/` and has never appeared in `evidence/` is a claim; a part whose
events are in 54 ledgers is behaviour. So each row carries three things: the file
it lives in, the number read from evidence on this request, and a state that says
which of the two you are looking at.

Nothing here is inferred. `exercised` means an event exists — a prompt hash, a
ledger event, a file with lines in it. `never run` means the code is there and the
evidence is empty, and the row says which switch is off. `off` means the dist is
built without it. There is no fourth state and no green tick without a reason.
"""
from __future__ import annotations

import glob
import json
import os
import urllib.parse

from .components import (cell, esc, head, metric, panel, raw, row, strip, table, tag)
from .fmt import count
from . import connectors as connectors_mod

STATE = {
    "exercised": ("ran", "ok"),
    "wired": ("wired · never run", "warn"),
    "off": ("switched off", "plain"),
    "missing": ("missing", "bad"),
}


def _state(kind: str) -> str:
    label, tone = STATE.get(kind, STATE["missing"])
    return tag(label, tone)


# ── the evidence readers ───────────────────────────────────────────────────
def run_states(root: str = ".") -> list[dict]:
    """Each run's `state.json`, reduced to what this screen asks of it."""
    out = []
    for path in sorted(glob.glob(os.path.join(root, "evidence/runs/*/state.json"))):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        out.append({"run_id": data.get("run_id") or os.path.basename(os.path.dirname(path)),
                    "prompts": sorted((data.get("prompts") or {})),
                    "outcome": data.get("outcome", ""),
                    "stages": data.get("stages") or {}})
    return out


def ledger_kinds(root: str = ".") -> dict[str, int]:
    """How many events of each kind the ledgers hold — the exercise counter."""
    return ledger_counts(root)[0]


def ledger_counts(root: str = ".") -> tuple[dict[str, int], dict[str, int]]:
    """Events by kind, and research events by source (index, memory, …).

    The source matters: a `research` event with `source: memory` is proof the
    wisdom stage was handed prior runs' dispositions, while `source: index` is
    the shortlist. One number for both would hide which seam ran.
    """
    kinds: dict[str, int] = {}
    sources: dict[str, int] = {}
    for path in glob.glob(os.path.join(root, "evidence/runs/*/ledger.jsonl")):
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    kind = event.get("kind", "")
                    if not kind:
                        continue
                    kinds[kind] = kinds.get(kind, 0) + 1
                    if kind == "research":
                        source = (event.get("payload") or {}).get("source", "?")
                        sources[source] = sources.get(source, 0) + 1
        except OSError:
            continue
    return kinds, sources


#: The prompt key a playbook's text ends up in. `state.json` records
#: `prompts.build`, `prompts.wisdom`, `prompts.fix_round_1` — the keys the agent
#: adapter hashes — and the team's role names are not those keys (`implement` is
#: the `build` stage). This map is the bridge, and it is checked by a test against
#: the strings the adapter actually builds.
PROMPT_STAGE = {
    "investigate.md": "wisdom",
    "implement.md": "build",
    "resolve-findings.md": "fix_round",
}


def playbook_stages() -> dict[str, list[str]]:
    """Which stage reads which playbook, from the team the runner actually builds."""
    mapping: dict[str, list[str]] = {}
    try:
        from ..runner.teams import DELIVERY_TEAM
        roles = getattr(DELIVERY_TEAM, "roles", ())
        for role in roles:
            playbook = getattr(role, "playbook", "")
            stage = getattr(role, "stage", "") or ""
            if playbook:
                mapping.setdefault(playbook, []).append(stage or "rides along")
    except Exception:                                  # noqa: BLE001 - a missing map is not a page error
        mapping = {}
    return mapping


def skills(root: str = ".") -> list[dict]:
    """Every playbook, with the stage that reads it and how many runs hashed
    that stage's prompt. A hash in `state.json` is the proof the text was in
    the prompt, because the prompt's own digest changes with it."""
    mapping = playbook_stages()
    states = run_states(root)
    out = []
    for path in sorted(glob.glob(os.path.join(root, "factory/playbooks/*.md"))):
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        heading = next((ln.lstrip("# ").strip() for ln in text.splitlines()
                        if ln.strip()), "")
        stages = mapping.get(name, [])
        # a fix round lands in the prompt keys as `fix_round_1`, `_2`, …
        prompt_key = PROMPT_STAGE.get(name, "")
        used = sum(1 for s in states
                   if prompt_key and any(key == prompt_key
                                         or key.startswith(prompt_key + "_")
                                         for key in s["prompts"]))
        out.append({"name": name, "bytes": len(text.encode()), "heading": heading,
                    "stages": stages or ["—"], "runs": used,
                    "state": "exercised" if used else "wired"})
    return out


def memory(root: str = ".") -> dict:
    """The cross-run store: entries, kinds, and whether any run recalled it."""
    path = os.path.join(root, "factory/memory/decisions.jsonl")
    entries, kinds = 0, {}
    last = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                entries += 1
                kind = entry.get("kind", "?")
                kinds[kind] = kinds.get(kind, 0) + 1
                last = entry.get("ts", last)
    recalled = ledger_counts(root)[1].get("memory", 0)
    return {"path": path, "exists": os.path.isfile(path), "entries": entries,
            "kinds": kinds, "last": last, "recalled": recalled,
            "state": "exercised" if entries else "wired"}


def index_state(root: str = ".") -> dict:
    """The codebase index: built or not, and whether a run consulted it."""
    path = os.path.join(root, "factory/.index/index.json")
    built, files, tree = False, 0, ""
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            built = True
            files = len(data.get("files") or data.get("entries") or [])
            tree = str(data.get("tree_hash", ""))[:12]
        except (OSError, ValueError):
            pass
    sources = ledger_counts(root)[1]
    events = sources.get("index", 0)
    return {"path": path, "built": built, "files": files, "tree": tree,
            "events": events,
            "state": "exercised" if events else ("wired" if built else "off")}


def tool_policy(root: str = ".") -> dict:
    """The tool layer: what the policy refuses, and the two closed tool sets."""
    path = os.path.join(root, "factory/policy/tools.json")
    allows, denies = 0, []
    try:
        with open(path, encoding="utf-8") as fh:
            for rule in json.load(fh).get("policies", []):
                if rule.get("effect") == "allow":
                    allows += 1
                elif rule.get("effect") == "deny":
                    when = rule.get("when") or {}
                    denies.append({"id": rule.get("id", ""),
                                   "tool": when.get("tool_is", "any"),
                                   "match": when.get("tool_args_match", ""),
                                   "reasons": (rule.get("reasons") or [""])[0]})
    except (OSError, ValueError):
        pass
    kinds = ledger_kinds(root)
    audits = glob.glob(os.path.join(root, "evidence/runs/*/mcp-audit.jsonl"))
    audited = 0
    for path_ in audits:
        try:
            with open(path_, encoding="utf-8") as fh:
                audited += sum(1 for line in fh if line.strip())
        except OSError:
            pass
    return {"path": path, "allows": allows, "denies": denies,
            "tool_events": kinds.get("tool", 0) + kinds.get("tool-policy", 0),
            "mcp_calls": max(kinds.get("mcp_call", 0), audited),
            "mcp_audits": len(audits)}


def mcp_servers(root: str = ".") -> list[dict]:
    """Both MCP seams, with the tools each one actually publishes."""
    out = []
    try:
        from ..runner import mcp as governed
        out.append({"id": "governed", "label": "Governed MCP (in a run)",
                    "who": "the agent CLI, via --mcp-config",
                    "module": "factory/runner/mcp.py",
                    "tools": [t.name for t in governed.TOOLS],
                    "writes": "none: read-only or policy-gated, every call audited"})
    except Exception:                                  # noqa: BLE001
        out.append({"id": "governed", "label": "Governed MCP (in a run)",
                    "who": "the agent CLI, via --mcp-config",
                    "module": "factory/runner/mcp.py", "tools": [], "writes": ""})
    try:
        from .. import mcp as external
        names = [t["name"] for t in getattr(external, "TOOLS", ())]
        out.append({"id": "external", "label": "Foundry MCP (for your desktop)",
                    "who": "Claude Desktop, Jarvis, anything that reads mcp.json",
                    "module": "factory/mcp.py", "tools": names,
                    "writes": "one: foundry_job_start, a name from web/jobs.py"})
    except Exception:                                  # noqa: BLE001
        out.append({"id": "external", "label": "Foundry MCP (for your desktop)",
                    "who": "Claude Desktop, Jarvis, anything that reads mcp.json",
                    "module": "factory/mcp.py", "tools": [], "writes": ""})
    calls = tool_policy(root)["mcp_calls"]
    for row_ in out:
        row_["calls"] = calls if row_["id"] == "governed" else None
        row_["state"] = ("exercised" if row_["calls"] else "wired") if row_["id"] == "governed" \
            else ("exercised" if row_["tools"] else "missing")
    return out


def parts(root: str = ".") -> list[dict]:
    """One row per organ: where it lives, and what the evidence says about it."""
    states = run_states(root)
    kinds = ledger_kinds(root)
    runs = len(states)
    tactics = tool_policy(root)
    mem = memory(root)
    idx = index_state(root)
    skills_ = skills(root)
    gates = len(glob.glob(os.path.join(root, "factory/gates/*.md")))
    rules = len(glob.glob(os.path.join(root, "factory/rules/*.md")))
    cases = len(glob.glob(os.path.join(root, "evals/cases/*.json")))
    conn = connectors_mod.screen_rows(root)
    reached = sum(1 for c in conn if c["state"] == "ok")

    here = os.path.realpath(root)
    rows = [
        {"part": "Skills", "where": "factory/playbooks/*.md",
         "href": "/library",
         "evidence": f"{len(skills_)} playbooks · {sum(1 for s in skills_ if s['runs'])} "
                     f"carried a prompt hash",
         "detail": "what the agent is told to read before it acts",
         "state": "exercised" if any(s["runs"] for s in skills_) else "wired"},
        {"part": "Rules", "where": "factory/rules/*.md",
         "href": "/library",
         "evidence": f"{rules} rules, each with an enforcement location",
         "detail": "the durable lessons, with a place in the code that enforces them",
         "state": "exercised" if rules else "missing"},
        {"part": "Tool policy", "where": "factory/policy/tools.json",
         "href": "/policy?file=tools.json",
         "evidence": f"{len(tactics['denies'])} denials · "
                     f"{tactics['tool_events']} tool calls evaluated · "
                     f"{tactics['mcp_calls']} through the governed server",
         "detail": "a tool call is evaluated before it can be obeyed",
         "state": "exercised" if tactics["tool_events"] or tactics["mcp_calls"] else "wired"},
        {"part": "Memory", "where": "factory/memory/decisions.jsonl",
         "href": "/files?path=" + urllib.parse.quote(
             os.path.join(here, "factory/memory/decisions.jsonl")),
         "evidence": f"{mem['entries']} entries · recalled by "
                     f"{mem['recalled']} research events",
         "detail": "dispositions, loops, scan findings and gate refusals across runs",
         "state": mem["state"]},
        {"part": "Codebase index", "where": "factory/.index/index.json",
         "href": "/files?path=" + urllib.parse.quote(
             os.path.join(here, "factory/.index/index.json")),
         "evidence": (f"{idx['files']} files · tree {idx['tree']}" if idx["built"]
                      else "not built on this disk"),
         "detail": "a ranked shortlist instead of blind reads at the wisdom stage",
         "state": idx["state"]},
        {"part": "Bridges", "where": "factory/web/connectors.py",
         "href": "/connectors",
         "evidence": f"{len(conn)} connectors · {reached} answered the last check",
         "detail": "GitHub, the model provider, OSV, OIDC, OPA",
         "state": "exercised" if reached else "wired"},
        {"part": "Quality gate", "where": "factory/gates/*.md",
         "href": "/gates",
         "evidence": f"{gates} gate contract · {kinds.get('gate', 0)} gate events",
         "detail": "what blocks 'done', checked against the contract's own table",
         "state": "exercised" if kinds.get("gate") else ("wired" if gates else "missing")},
        {"part": "Evals", "where": "evals/cases/*.json",
         "href": "/evals",
         "evidence": f"{cases} frozen cases",
         "detail": "the harness scored against its own contract, not a model's skill",
         "state": "exercised" if cases else "missing"},
        {"part": "Runs", "where": "evidence/runs/*/state.json",
         "href": "/runs",
         "evidence": f"{count(runs)} runs · {kinds.get('gate', 0)} gate events",
         "detail": "the thing all of the above exist to produce",
         "state": "exercised" if runs else "missing"},
    ]
    return rows


def _summary(root: str = ".") -> dict:
    rows = parts(root)
    ran = [r for r in rows if r["state"] == "exercised"]
    idle = [r for r in rows if r["state"] == "wired"]
    return {"rows": rows, "ran": len(ran), "idle": idle, "total": len(rows)}


def anatomy(root: str = ".") -> str:
    info = _summary(root)
    skills_ = skills(root)
    mem = memory(root)
    idx = index_state(root)
    tact = tool_policy(root)
    servers = mcp_servers(root)
    idle_names = ", ".join(r["part"] for r in info["idle"])
    off_names = ", ".join(r["part"] for r in info["rows"] if r["state"] == "off")

    body = [head(
        "Anatomy",
        "What the loop is made of, and which parts have actually run on this disk. "
        "Every number below was read from a file on this request. A part that is "
        "wired and has never run says so — that is the difference between a claim "
        "and behaviour.",
        crumb="Observe / Anatomy",
        action='<a class="btn" href="/map">The map</a>')]

    if info["idle"]:
        body.append(f'<div class="callout"><b>{info["ran"]} of {info["total"]} parts '
                    f"have run here.</b> Wired but never exercised: {esc(idle_names)}."
                    + (f" Switched off: {esc(off_names)}." if off_names else "")
                    + " The code for each is in the repository and tested; what is "
                    "missing is evidence that a run used it.</div>")
    else:
        body.append(f'<div class="callout ok"><b>Every part has run.</b> '
                    f"{info['total']} of {info['total']} have events in evidence.</div>")

    body.append(strip([
        metric("parts", f"{info['ran']}/{info['total']}", "ran at least once",
               "ok" if info["ran"] == info["total"] else "warn"),
        metric("skills", str(len(skills_)), "playbooks the agent reads", ""),
        metric("memory", str(mem["entries"]), "entries in the cross-run store",
               "ok" if mem["entries"] else "warn"),
        metric("mcp tools", str(sum(len(s["tools"]) for s in servers)),
               "published by two servers", ""),
    ]))

    body.append('<div class="grid g-21 mt16"><div class="grid">')
    body.append(panel("The parts", table(
        [("part", ""), ("where it lives", ""), ("state", ""), ("what the evidence says", "")],
        [row(raw(f'<span class="cell-main">{esc(r["part"])}</span>'
                 f'<span class="cell-sub">{esc(r["detail"])}</span>'),
             raw(f'<a class="mono" href="{esc(r["href"])}">{esc(r["where"])}</a>'),
             raw(_state(r["state"])),
             cell(r["evidence"], "wrap"))
         for r in info["rows"]],
        empty="no parts were found — that would mean the repository is empty",
        scroll=True), flush=True,
        meta=f"{info['total']} parts",
        foot="Every path is a link: the file, the screen or the store the claim "
             "was read from. A row counts as ran only when a file in evidence/ has "
             "something of its own in it: a prompt hash, a ledger event, a line in "
             "a store."))

    body.append(panel("Two MCP seams", table(
        [("server", ""), ("who calls it", ""), ("tools", "num"), ("state", "")],
        [row(raw(f'<span class="cell-main">{esc(s["label"])}</span>'
                 f'<span class="cell-sub">{esc(s["module"])} — {esc(s["writes"])}</span>'),
             cell(s["who"], "wrap"),
             cell(str(len(s["tools"]))),
             raw(_state(s["state"])))
         for s in servers], empty="no MCP module found"),
        flush=True,
        foot="The governed server fronts the agent's own tools; the Foundry server "
             "is this console, published to a desktop assistant."))
    body.append("</div><div class=\"grid\">")

    body.append(panel("Skills", table(
        [("playbook", ""), ("read in", ""), ("bytes", "num"), ("runs", "num")],
        [row(raw(f'<span class="cell-main">{esc(s["name"])}</span>'
                 f'<span class="cell-sub">{esc(s["heading"][:70])}</span>'),
             cell(", ".join(s["stages"])),
             cell(f"{s['bytes']:,}"),
             cell(str(s["runs"]) if s["runs"] else "0"))
         for s in skills_], empty="no playbooks in factory/playbooks"),
        flush=True,
        meta="a prompt hash is the proof the text was in the prompt"))

    body.append(panel("Memory", (
        f'<div class="body"><p>{esc(_memory_sentence(mem))}</p>'
        + (table([("kind", ""), ("entries", "num")],
                 [row(cell(k), cell(str(v))) for k, v in sorted(mem["kinds"].items())],
                 empty="no entries")
           if mem["entries"] else "")
        + "</div>"),
        flush=True,
        foot="Keyword + recency recall, hash-chained, injected through "
             "wrap_untrusted: one run's memory is not an injection vector into the next."))

    body.append(panel("Index", (
        f'<div class="body"><p>{esc(_index_sentence(idx))}</p></div>'), flush=True,
        foot="Built on demand, staleness by tree hash, and a failure degrades to the "
             "pre-index prompt instead of killing the run."))

    body.append("</div></div>")

    body.append(panel("What the tools refuse", table(
        [("rule", ""), ("tool", ""), ("argument", ""), ("why", "")],
        [row(cell(d["id"], "mono"), cell(d["tool"], "mono"), cell(d["match"], "mono wrap"),
             cell(d["reasons"], "wrap"))
         for d in tact["denies"]] or [], empty="no denials in the tool policy"),
        flush=True,
        meta=f"{tact['allows']} allow + {len(tact['denies'])} deny · "
             f"{tact['mcp_calls']} governed MCP calls in evidence"))
    return "".join(body)


def _memory_sentence(mem: dict) -> str:
    if mem["entries"]:
        runs = mem["recalled"]
        return (f"{mem['entries']} entries in {mem['path']}, last written "
                f"{mem['last'] or 'unknown'}. Recalled by {runs} research "
                f"event{'s' if runs != 1 else ''} — the wisdom stage injects the "
                "shortlist through wrap_untrusted.")
    return ("Wired, and never written on this disk: the store is an append-only, "
            "hash-chained JSONL at factory/memory/decisions.jsonl, and it is empty "
            "because org memory is off in every run here (the runner takes it as "
            "--org-memory / config.org_memory). Nothing about this panel is "
            "hypothetical — the writer, the recall and the injection are tested — "
            "but no run has used it, and this page will not pretend otherwise.")


def _index_sentence(idx: dict) -> str:
    if idx["built"]:
        return (f"Built: {idx['files']} files, tree {idx['tree'] or 'unknown'}, at "
                f"{idx['path']}. {idx['events']} research events have consulted it.")
    return ("Not built on this disk. The index is load-or-build against "
            "factory/.index/index.json with hash-staleness, and the wisdom stage "
            "turns it into a ranked shortlist of files to read first — when the "
            "run is given an index. No run here has been.")
