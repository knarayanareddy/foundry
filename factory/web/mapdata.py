"""The factory's own machine, as data.

`pipeline.md` is the canonical prose and `gates/quality-gate.md` is the
contract; this module is the same machine drawn as something a person can
point at. One node per gate, lane, control or ending; the columns are the
order; the edges are the only routes between them.

The node table is a description and stays one: `state()` is the only thing here
that reads evidence, it is called once per request, and it can only attach
numbers the evidence carries — runs that reached a step, runs that stopped at
one. There is no estimate in it, and a step whose count cannot be read says so
instead of showing a zero.

The rules this model has to obey, and `problems()` checks:

- every edge names two nodes that exist;
- every node names a screen that exists (or is an artifact with no screen);
- a node that can stop a run says so, and names the gate;
- no node is orphaned: the chain reaches it, or it is declared "anytime".
"""
from __future__ import annotations

#: Columns, in the order a run meets them.
COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("intake", "Intake", "before anything is built"),
    ("build", "Build", "the change itself"),
    ("land", "Land", "review and repair"),
    ("end", "Where it ends", "each lines up with the step that causes it"),
)

#: How many nodes sit in each column, so the band can clear the tallest one.
ROWS: dict[str, int] = {"intake": 3, "build": 4, "land": 3, "end": 4}

KINDS: dict[str, str] = {
    "gate": "a check that can refuse",
    "lane": "work the agent does",
    "control": "a rule every step obeys",
    "proof": "what makes the run believable",
    "state": "where a run comes to rest",
}

#: Every node. `screen` is a destination in `registry`; `stops` is the honest
#: sentence a person needs when the run is sitting in it.
NODES: tuple[dict, ...] = (
    {
        "id": "ticket", "col": "intake", "row": 0, "kind": "lane",
        "label": "A ticket", "gate": "GATE 0",
        "what": "An owner-opened issue that follows the ticket standard: the problem, "
                "the context, the fix, and acceptance criteria the gate can grade.",
        "when": "Before any run. The label `ready-for-agent` is what starts one.",
        "writes": "Nothing. A ticket is the input, not an artefact.",
        "contract": "factory/gates/ticket-standard.md",
        "stops": "Admission refuses a ticket with no acceptance criteria — the gate "
                 "would have nothing to grade against.",
        "screen": "tickets",
    },
    {
        "id": "claim", "col": "intake", "row": 1, "kind": "gate",
        "label": "Claim the ticket", "gate": "GATE 0b",
        "what": "One runner takes the ticket: a lock, a claim comment, and a run "
                "directory. State lives in labels and evidence, never in runner memory.",
        "when": "At the start of every run, before any model call.",
        "writes": "evidence/runs/run-issue-<n>-<stamp>/: state.json, journal.jsonl, "
                  "ledger.jsonl, run-log.md.",
        "contract": "factory/runner/",
        "stops": "A fresh lock means another runner has it: the run reports `locked` "
                 "and touches nothing. A stale lock (>1h) is taken over.",
        "screen": "runs",
    },
    {
        "id": "wisdom", "col": "intake", "row": 2, "kind": "gate",
        "label": "Investigation", "gate": "GATE 1",
        "what": "A pre-check against the codebase: how this fits, what to reuse, what "
                "it would break. The answer is a set of open design questions.",
        "when": "After the claim, before the build. Every run pays for it.",
        "writes": "A `wisdom` provenance line in the run log (agent, prompt hash).",
        "contract": "factory/gates/quality-gate.md",
        "stops": "Two or more open design questions that decide the approach: "
                 "nothing is built and the run asks.",
        "screen": "gates",
    },
    {
        "id": "build", "col": "build", "row": 0, "kind": "lane",
        "label": "Build the change", "gate": "GATE 2",
        "what": "The smallest safe change that meets the criteria, in a worktree, with "
                "a test that fails first. Commit only: the runner has no push and no merge.",
        "when": "Once the investigation has no blocking questions.",
        "writes": "A branch (agent/issue-<n>-…), commits, and the changed-file list in "
                  "state.json.",
        "contract": "factory/playbooks/",
        "stops": "A claimed commit that did not move the branch head is treated as "
                 "uncommitted and stops the run before push.",
        "screen": "runs",
    },
    {
        "id": "scope", "col": "build", "row": 1, "kind": "gate",
        "label": "Scope", "gate": "GATE 2",
        "what": "The ticket may list `## Allowed files`. Any change outside that list "
                "is refused before it can be pushed.",
        "when": "After the build, before the checks.",
        "writes": "The refusal in the journal, with the offending paths.",
        "contract": "factory/gates/ticket-standard.md",
        "stops": "A change outside the allowed files: threaded reply naming the "
                 "conflict, no push, a person decides.",
        "screen": "tickets",
    },
    {
        "id": "checks", "col": "build", "row": 2, "kind": "gate",
        "label": "Local checks", "gate": "GATE 3",
        "what": "The project's own checks — tests, lint, types — run before anything "
                "leaves the worktree.",
        "when": "After the build and every fix round.",
        "writes": "The check output into the run log, quoted verbatim on the run page.",
        "contract": "factory/playbooks/ci-failure.md",
        "stops": "Red checks stop the push. A check is never weakened to go green.",
        "screen": "runs",
    },
    {
        "id": "sealed", "col": "build", "row": 3, "kind": "gate",
        "label": "Sealed acceptance", "gate": "GATE 3c",
        "what": "Owner-written commands in `evidence/sealed/ticket-<n>.txt` that the "
                "agent never sees. Only pass/fail and a line number come back.",
        "when": "Optional per ticket. After local checks and after every fix round.",
        "writes": "Pass/fail and the failing line number. Never the contents.",
        "contract": "factory/gates/quality-gate.md",
        "stops": "Any command that exits non-zero, or an unreadable sealed file: the "
                 "gate fails closed and nothing is pushed.",
        "screen": "evidence",
    },
    {
        "id": "push", "col": "land", "row": 0, "kind": "gate",
        "label": "Push and open a PR", "gate": "GATE 3b",
        "what": "The branch is pushed and a PR opened with the evidence checklist. This "
                "is the only moment anything leaves the machine.",
        "when": "Once every pre-push gate has passed.",
        "writes": "The remote branch, the PR body, and the push in the ledger.",
        "contract": "factory/playbooks/",
        "stops": "A protected ref, or a branch name that does not follow the scheme: "
                 "the push is refused.",
        "screen": "runs",
    },
    {
        "id": "review", "col": "land", "row": 1, "kind": "gate",
        "label": "Review on the head", "gate": "GATE 4",
        "what": "A completed review that covers the current head commit. Findings are "
                "graded by severity and category, and each one needs a disposition.",
        "when": "After the push, and again after every fix round that moves the head.",
        "writes": "The review's findings and dispositions into state.json.",
        "contract": "factory/gates/quality-gate.md",
        "stops": "A review that is pending, skipped, timed out or failed, or one that "
                 "covers an older commit — a missing review is never clean.",
        "screen": "gates",
    },
    {
        "id": "fix", "col": "land", "row": 2, "kind": "lane",
        "label": "Fix rounds", "gate": "GATE 5",
        "what": "Each valid finding is fixed with a failing test first, or disputed "
                "with evidence. Low findings are listed, never silently touched.",
        "when": "After the review, at most twice. Counted per checked commit.",
        "writes": "A new commit per round, and the head it was checked at.",
        "contract": "factory/gates/quality-gate.md",
        "stops": "A round that produces no diff is a stall, and stops immediately. So "
                 "does a second round that still leaves blockers.",
        "screen": "runs",
    },
    {
        "id": "done", "col": "end", "row": 2, "kind": "state",
        "label": "agent-done", "gate": "GATE 6",
        "what": "Every finding at or above the threshold is resolved, the checks are "
                "green, and the review covers the head. The gate is met, not the merge.",
        "when": "When the last fix round clears the last blocker.",
        "writes": "The done summary, with low findings listed for a person.",
        "contract": "factory/gates/quality-gate.md",
        "stops": "Nothing stops here. It is one of the three endings a run can have.",
        "screen": "runs",
    },
    {
        "id": "merge", "col": "end", "row": 3, "kind": "state",
        "label": "A human merges", "gate": "GATE 6 / 7",
        "what": "The merge belongs to a person. The runner has no merge path, and "
                "server-side rulesets make that true regardless of prompts or bugs.",
        "when": "After agent-done, when a person has read the summary.",
        "writes": "The merged commit, and the forge-side confirmation if configured.",
        "contract": "docs/factory/human-merge-playbook.md",
        "stops": "Nothing can be automated through it: that is the point of it.",
        "screen": "gates",
        "blind": "A merge is a person's act in the forge. This console watches runs, not pull requests, so it does not count them.",
    },
    {
        "id": "help", "col": "end", "row": 1, "kind": "state",
        "label": "agent-needs-help", "gate": "",
        "what": "The other ending: a run stopped and said why. Every gate can land a "
                "run here, and the overview groups them by cause with the next step.",
        "when": "Whenever a gate refuses, a budget runs out, or a round stalls.",
        "writes": "An `attention` line in the journal — the sentence the console reads.",
        "contract": "factory/gates/quality-gate.md",
        "stops": "It is the stop. What unblocks it is written beside the cause on the "
                 "overview, and at the top of the run's page.",
        "screen": "runs",
    },
    {
        "id": "budget", "col": "", "row": 0, "kind": "control",
        "label": "Budget", "gate": "",
        "what": "Tokens are charged per stage against a limit. The budget is read "
                "before the model is called, not after.",
        "when": "Every stage, every run — including a run admitted with no limit.",
        "writes": "A `budget` entry per charge in the ledger, and the total on the run.",
        "contract": "factory/policy/budget.json",
        "stops": "An exceeded budget stops the run before the next stage. It is one of "
                 "the four causes the overview groups.",
        "screen": "policy",
    },
    {
        "id": "policy", "col": "", "row": 1, "kind": "control",
        "label": "Policy", "gate": "",
        "what": "Five files — admission, budget, paths, stages, tools — that decide "
                "what a run may do before it does it.",
        "when": "Read at admission and at every stage; edited only by a person.",
        "writes": "An edit is staged, diffed, applied with a backup, audited.",
        "contract": "factory/policy/",
        "stops": "A policy that refuses the run: it is recorded as a denial, not a "
                 "crash.",
        "screen": "policy",
        "blind": "Policy is read, not run: an edit is counted on the Jobs screen's audit log, and a refusal is counted on the step that was refused.",
    },
    {
        "id": "jobs", "col": "", "row": 2, "kind": "control",
        "label": "Named jobs", "gate": "",
        "what": "Every write this console can perform is a job in one registry. A "
                "button carries a job name; no button carries a command.",
        "when": "Whenever a person presses something, or an assistant calls a tool.",
        "writes": "evidence/ui/audit.jsonl — one line per start, per exit.",
        "contract": "factory/web/jobs.py",
        "stops": "An unknown name, an unknown parameter or a name with a space in it "
                 "is refused before anything starts.",
        "screen": "jobs",
        "blind": "A job is something a person or an assistant started, and the audit log has it. This console only counts runs here.",
    },
    {
        "id": "evidence", "col": "", "row": 3, "kind": "proof",
        "label": "Two chains", "gate": "",
        "what": "The journal and the ledger are hash-chained. Both are verified before "
                "a run is shown, and a run that fails verification says so in its row.",
        "when": "Every run, on every screen that displays one.",
        "writes": "Nothing: it is the thing that was written.",
        "contract": "factory/runner/ledger.py",
        "stops": "Broken evidence is never quietly hidden: the row marks it, and the "
                 "evidence screen lists the break.",
        "screen": "evidence",
        "blind": "Every run has both chains; a run that fails verification is marked where it is shown, not counted here.",
    },
)

#: The routes between nodes. `step` is the chain, `loop` is a return (a new head
#: voids a review), `stop` is a run leaving the chain for a person.
EDGES: tuple[tuple[str, str, str, str], ...] = (
    ("ticket", "claim", "step", ""),
    ("claim", "wisdom", "step", ""),
    ("wisdom", "build", "step", ""),
    ("build", "scope", "step", ""),
    ("scope", "checks", "step", ""),
    ("checks", "sealed", "step", ""),
    ("sealed", "push", "step", ""),
    ("push", "review", "step", ""),
    ("review", "fix", "step", ""),
    ("fix", "done", "step", ""),
    ("done", "merge", "step", ""),
    ("fix", "review", "loop", "a new head voids the review"),
    ("review", "help", "stop", "a finding, a missing review or a red check lands here"),
)

#: The band under the chain: rules that are true at every step, not one.
BAND: tuple[str, ...] = ("budget", "policy", "jobs", "evidence")
BAND_TITLE = "Anywhere in the run"
BAND_NOTE = ("These are not stages. They are in force while every stage runs, and each "
             "one can stop the run on its own.")


#: How a run's own evidence proves it reached a step: the stage names the runner
#: writes into `state.json`. Two runs of `claim` mean one claimed the ticket and
#: one was refused at admission, so the ticket gate counts both.
REACHED: dict[str, tuple[str, ...]] = {
    "ticket": ("claim", "admission"),
    "claim": ("claim",),
    "wisdom": ("investigate",),
    "build": ("build",),
    "scope": ("build",),
    "checks": ("checks",),
    "sealed": ("sealed",),
    "push": ("pr",),
    "review": ("review",),
    "fix": ("fix_round_1", "fix_round_2"),
    "budget": ("budget",),
}

#: Stage names the evidence carries that are not steps on this map. Named here
#: so that a new one is a test failure rather than a number that quietly
#: disappears from the picture.
OFF_MAP: dict[str, str] = {
    "finish": "written by every run, including the ones that stopped",
    "provenance": "an agent build stamp on each stage, not a step",
    "telemetry": "tokens and cost, not a step",
    "scan": "part of the sealed-acceptance stage",
    "ci": "the forge's check run, read at the review gate",
    "policy": "a denial, counted on the step that was refused",
    "error": "an ending, not a step",
    "worktree": "setup inside the build stage",
    "resume": "setup inside the claim stage",
    "guarded": "a tool call, not a step",
    "integration": "a check, counted at local checks",
}

#: A stop reason is a place, not a mood: this is where each one leaves the run.
STOPS: dict[str, str] = {
    "criteria": "ticket",
    "questions": "wisdom",
    "scope": "scope",
    "checks": "checks",
    "stall": "fix",
    "review": "review",
    "budget": "budget",
    "other": "help",
    "unstated": "help",
}

#: Endings that are an outcome rather than a stage.
OUTCOMES: dict[str, str] = {"done": "agent-done", "help": "agent-needs-help"}


def by_id() -> dict[str, dict]:
    return {n["id"]: n for n in NODES}


def search_text(node: dict) -> str:
    """The words a search box should match, in one lower-case line."""
    parts = [node["label"], node["gate"], KINDS.get(node["kind"], ""),
             node["what"], node["when"], node["writes"], node["contract"], node["stops"]]
    return " ".join(str(p) for p in parts if p).lower()


def state(root: str = ".") -> dict:
    """The live layer: how many runs on disk reached each step, and where they
    stopped. The only function in this file that reads evidence.

    Counts come from two things the runner already writes — the stage names in
    `state.json` and the stop reason the overview groups by — so the map cannot
    disagree with the overview. A step with no entry in `REACHED` gets `None`,
    and the page says so rather than drawing a zero.
    """
    from . import data

    board = data.runs(root)
    rows = board["runs"]
    reached = {node_id: sum(1 for row in rows if set(stages) & set(row.get("stages") or ()))
               for node_id, stages in REACHED.items()}
    outcomes = {node_id: sum(1 for row in rows if (row.get("outcome") or "") == want)
                for node_id, want in OUTCOMES.items()}

    stops: dict[str, int] = {}
    why: dict[str, list[str]] = {}
    for row in rows:
        if "needs-help" not in (row.get("outcome") or ""):
            continue
        read = data.stop_reason(data.stop_lines(root, row), ticket=row.get("ticket"),
                                budget_status=row.get("budget_status") or "",
                                outcome=row.get("outcome") or "")
        node_id = STOPS.get(read["key"], "help")
        stops[node_id] = stops.get(node_id, 0) + 1
        why.setdefault(node_id, []).append(read["label"])

    nodes = {}
    for node in NODES:
        node_id = node["id"]
        nodes[node_id] = {
            "reached": outcomes.get(node_id, reached.get(node_id)),
            "stopped": stops.get(node_id, 0),
            "why": sorted(set(why.get(node_id, []))),
        }
    return {"available": bool(rows), "runs": len(rows),
            "stopped": sum(stops.values()), "done": outcomes.get("done", 0),
            "unreadable": list(board.get("skipped") or ()), "nodes": nodes}


def problems(destinations: tuple[str, ...] = ()) -> list[str]:
    """What would make this picture lie. `destinations` are the screen slugs the
    console actually serves; pass them to check the "read it here" links."""
    out: list[str] = []
    nodes = by_id()
    if len(nodes) != len(NODES):
        out.append("duplicate node id")
    for node in NODES:
        if node["kind"] not in KINDS:
            out.append(f"{node['id']}: unknown kind {node['kind']!r}")
        for field in ("what", "when", "writes", "contract", "stops"):
            if not str(node.get(field, "")).strip():
                out.append(f"{node['id']}: empty {field}")
        if node["col"] and node["col"] not in {c[0] for c in COLUMNS}:
            out.append(f"{node['id']}: unknown column {node['col']!r}")
        if node["col"] and not 0 <= node["row"] < ROWS[node["col"]]:
            out.append(f"{node['id']}: row {node['row']} outside {node['col']}")
        if node["kind"] == "gate" and not node["gate"]:
            out.append(f"{node['id']}: a gate has to name its gate number")
        if destinations and node.get("screen") not in destinations:
            out.append(f"{node['id']}: points at screen {node.get('screen')!r}")
    for a, b, kind, label in EDGES:
        if a not in nodes or b not in nodes:
            out.append(f"edge {a}→{b} names a node that does not exist")
        if kind not in ("step", "loop", "stop"):
            out.append(f"edge {a}→{b}: unknown kind {kind!r}")
        if kind != "step" and not label:
            out.append(f"edge {a}→{b}: a {kind} edge has to say what it means")
    reached = {a for a, _b, _k, _l in EDGES} | {b for _a, b, _k, _l in EDGES}
    for node in NODES:
        if node["id"] not in reached and node["id"] not in BAND:
            out.append(f"{node['id']}: orphaned — no edge and not in the band")

    # the live layer: every number has to land on a node that exists, and every
    # way a run can stop has to land somewhere, or the map under-reports.
    from . import data
    for node_id in (*REACHED, *OUTCOMES, *STOPS.values()):
        if node_id not in nodes:
            out.append(f"a count points at node {node_id!r}, which does not exist")
    counted = {name for names in REACHED.values() for name in names}
    clash = counted & set(OFF_MAP)
    if clash:
        out.append(f"stages {sorted(clash)} are both a step and declared off the map")
    for node_id in REACHED:
        if node_id not in nodes:
            out.append(f"stage names point at node {node_id!r}, which does not exist")
    for key, _label, _note, _needles, _action in data.REASONS:
        if key not in STOPS:
            out.append(f"stop reason {key!r} has no node — the map would lose it")
    return out
