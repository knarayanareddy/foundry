"""The screens, in one table.

The rail, the command palette, the breadcrumb, the page title and the
`<body data-screen>` attribute are five renderings of one fact: which screen you
are on. Before this file they were five literals that happened to agree. Now the
literals live here once, and `components` and `app` read them.

A destination is:

- `slug`     the URL path, without the slash (and the key a route answers to)
- `label`    what the rail and the page title call it
- `group`    one of the five rail verbs; it also picks the section accent
- `icon`     a name in `components._PATHS`
- `question` the one line the page exists to answer, in the operator's words

`question` is not decoration. It is the sentence that decides whether a screen
belongs here at all, and `test_web` fails if one is missing or doubled.

Detail routes (`/runs/<id>`, `/jobs/<id>`, `/library/<doc>`) are not
destinations: they are children of one, and they carry their own breadcrumb.
"""
from __future__ import annotations

from typing import NamedTuple


class Destination(NamedTuple):
    slug: str
    label: str
    group: str
    icon: str
    question: str


#: Rail order. The groups follow the five products' convention: what is
#: happening, what governs it, what operates it, what proves it, then setup.
DESTINATIONS: tuple[Destination, ...] = (
    Destination("deck", "Overview", "Observe", "deck",
                "what is happening now, and why anything stopped"),
    Destination("map", "Map", "Observe", "map",
                "the whole machine in the order it runs, one node at a time"),
    Destination("runs", "Runs", "Observe", "runs",
                "every run on disk, and whether its evidence verifies"),
    Destination("tickets", "Tickets", "Observe", "tickets",
                "which tickets have evidence, and which have none"),

    Destination("anatomy", "Anatomy", "Observe", "anatomy",
                "what the loop is made of, and which parts have actually run"),
    Destination("gates", "Quality gate", "Govern", "gate",
                "what blocks done, what is flagged, what clears a finding"),
    Destination("policy", "Policy", "Govern", "policy",
                "the five files a run is admitted by, and how an edit lands"),
    Destination("access", "Access", "Govern", "access",
                "who may run and read this, and what governance protects"),

    Destination("intake", "Open a ticket", "Operate", "plus",
                "a ticket the gate will accept, written here and held to its rule"),
    Destination("files", "Files", "Operate", "files",
                "what is on this machine, and what has been dropped in the inbox"),
    Destination("connectors", "Connectors", "Operate", "plug",
                "what this machine can reach, and how it knows"),
    Destination("models", "Models & cost", "Operate", "models",
                "which model runs which stage, and what each stage costs"),
    Destination("library", "Rules & playbooks", "Operate", "library",
                "the rules and playbooks a run is handed"),
    Destination("monitor", "Monitoring", "Operate", "monitor",
                "whether the factory is up, and what it last saw"),

    Destination("evals", "Evals", "Prove", "evals",
                "whether the factory still behaves, case by case"),
    Destination("review", "Review", "Prove", "review",
                "a first-party pass on a branch or a pasted diff"),
    Destination("evidence", "Evidence", "Prove", "evidence",
                "every hash chain, sealed export and decision"),
    Destination("security", "Security", "Prove", "security",
                "what the scanner sees, and what it is allowed to ignore"),

    Destination("setup", "Setup", "Configure", "setup",
                "what is missing between this clone and a working loop"),
    Destination("jobs", "Job log", "Configure", "jobs",
                "every write a button may perform, and what it did"),
    Destination("style", "Design system", "Configure", "swatch",
                "every component in every state, drawn by the same code"),
)

GROUPS: tuple[str, ...] = ("Observe", "Govern", "Operate", "Prove", "Configure")

BY_SLUG: dict[str, Destination] = {d.slug: d for d in DESTINATIONS}


def slugs() -> tuple[str, ...]:
    return tuple(d.slug for d in DESTINATIONS)


def label(slug: str) -> str:
    entry = BY_SLUG.get(slug)
    return entry.label if entry else slug.replace("-", " ").title()


def group(slug: str) -> str:
    entry = BY_SLUG.get(slug)
    return entry.group.lower() if entry else GROUPS[0].lower()


def question(slug: str) -> str:
    entry = BY_SLUG.get(slug)
    return entry.question if entry else ""


def problems() -> list[str]:
    """What would make the table lie. Empty means the chrome can trust it."""
    out: list[str] = []
    seen: set[str] = set()
    described: set[str] = set()
    for d in DESTINATIONS:
        if d.slug in seen:
            out.append(f"duplicate slug {d.slug!r}")
        seen.add(d.slug)
        if d.group not in GROUPS:
            out.append(f"{d.slug}: group {d.group!r} is not one of {', '.join(GROUPS)}")
        if not d.label.strip():
            out.append(f"{d.slug}: no label")
        if not d.question.strip():
            out.append(f"{d.slug}: no question — every screen has to answer one")
        if d.question in described:
            out.append(f"{d.slug}: the question is a duplicate of another screen's")
        described.add(d.question)
        if d.slug != d.slug.lower() or " " in d.slug or "/" in d.slug:
            out.append(f"{d.slug!r} is not a bare lower-case slug")
    order = [GROUPS.index(d.group) for d in DESTINATIONS]
    if order != sorted(order):
        out.append("groups are interleaved; the rail renders them in DESTINATIONS order")
    return out
