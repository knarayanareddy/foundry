"""Opening a ticket from the console — the one form that writes a document.

The map made the case: 13 of 54 runs stopped for want of acceptance criteria and
13 more for unanswered design questions. A ticket written in the forge is still
the normal path; this screen exists so a person can write one *here*, held to
the same rule the runner's gate 0 applies, and see that it passes before it
lands.

Three steps, the same shape as the policy editor:

1. **the form** — title, the problem, checkable criteria, what must not break,
   and optionally the files the change may touch;
2. **the preview** — the markdown that would be written, the verdict from
   `runner.ticket_problems` (the gate's own rule, imported, not retyped), and the
   diff. A staging token is issued; nothing is on disk yet;
3. **apply** — one token, one write, one audit line, and the file is created
   with `O_EXCL`, so a name that appears in between is refused rather than
   overwritten.

The form is stricter than the gate in exactly one place and says so: the gate
checks that the headings exist, the form will not save a `## Acceptance criteria`
heading with nothing checkable under it.
"""
from __future__ import annotations

import os
import re

from . import policyedit
from .components import a, esc, head, panel, pre
from .fmt import count

TICKETS_DIR = os.path.join("tickets")
#: 60 characters is a long slug; GitHub renders the first 50 or so in a list.
SLUG_LIMIT = 50


def next_ticket(root: str = ".") -> tuple[int, str]:
    """The next free number and the file name it would get, from what is on disk.

    The number is not a counter kept anywhere: it is `max(on disk) + 1`, so a
    ticket written by a person in an editor takes part in the same sequence.
    """
    base = os.path.join(root, TICKETS_DIR)
    numbers = []
    if os.path.isdir(base):
        for name in os.listdir(base):
            match = re.match(r"ticket-(\d+)", name)
            if match:
                numbers.append(int(match.group(1)))
    return (max(numbers) + 1 if numbers else 1), ""


def slugify(title: str) -> str:
    """A file name from a title: lower-case, hyphens, nothing that can escape."""
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")
    return slug[:SLUG_LIMIT].strip("-") or "ticket"


def existing_ticket(root: str = ".", number: int | None = None) -> str:
    """The file in this repo that carries ticket `number`, if there is one.

    The number in a run's evidence is the forge's issue number; the file here is
    the copy someone keeps. `ticket-08-…` and `ticket-8-…` are the same ticket,
    which is why this matches on the digits rather than on a formatted name.
    """
    if not number:
        return ""
    base = os.path.join(root, TICKETS_DIR)
    if not os.path.isdir(base):
        return ""
    pattern = re.compile(rf"^ticket-0*{int(number)}-.+\.md$")
    for name in sorted(os.listdir(base)):
        if pattern.match(name):
            return f"{TICKETS_DIR}/{name}"
    return ""


def ticket_path(title: str, number: int) -> str:
    return f"{TICKETS_DIR}/ticket-{number:02d}-{slugify(title)}.md"


#: The four sections the form owns, in the order the standard puts them.
OWNED = ("## What/Why", "## Acceptance criteria", "## Must not break", "## Allowed files")


def parse_ticket(text: str) -> dict:
    """An existing ticket back into the fields the form edits.

    The form owns four sections and nothing else: anything else in the file —
    a `## Context`, a `## Notes`, a checklist someone keeps by hand — comes back
    as `extra` and is carried through untouched. Losing a section a person wrote
    because a form did not know about it would be worse than not prefilling.
    """
    lines = (text or "").splitlines()
    title = ""
    out = {"why": "", "criteria": "", "must_not_break": "", "allowed": ""}
    rest: list[str] = []
    current = ""
    bucket: list[str] = []

    def flush() -> None:
        if not current:
            return
        body = "\n".join(bucket).strip("\n")
        key = {"## what/why": "why", "## acceptance criteria": "criteria",
               "## must not break": "must_not_break", "## allowed files": "allowed"}
        if current.lower() in key:
            out[key[current.lower()]] = body
        else:
            rest.append(current + ("\n" + body if body else ""))

    for line in lines:
        if line.startswith("# ") and not title:
            title = line[2:].strip()
            continue
        if line.startswith("## "):
            flush()
            current, bucket = line.strip(), []
            continue
        if current:
            bucket.append(line)
    flush()
    out["title"] = title
    out["extra"] = "\n\n".join(part.rstrip() for part in rest if part.strip())
    return out


def render_markdown(title: str, why: str, criteria: str, must_not_break: str,
                    allowed: str = "", extra: str = "") -> str:
    """The document a person will read, from the fields a person filled in."""
    def _raw(text: str) -> list[str]:
        """Every non-blank line, with its indentation — a wrapped bullet's
        continuation lines are part of the bullet, not new items."""
        return [line for line in (text or "").splitlines() if line.strip()]

    def bullets(text: str) -> list[str]:
        out = []
        for line in _raw(text):
            if re.match(r"^([-*]|\d+\.)\s", line):
                out.append(line)
            elif line[:1].isspace():
                out.append(line)          # continuation, kept where it was
            else:
                out.append(f"- {line}")
        return out

    def criteria_lines(text: str) -> list[str]:
        out = []
        for line in _raw(text):
            if re.match(r"^[-*]\s*\[", line):
                out.append(line)          # already a criterion, [ ] or [x]
            elif line[:1].isspace():
                out.append(line)          # continuation of the one above
            elif re.match(r"^[-*]\s+", line):
                out.append("- [ ] " + re.sub(r"^[-*]\s+", "", line))
            else:
                out.append(f"- [ ] {line}")
        return out

    parts = [f"# {(title or '').strip()}", "", "## What/Why", (why or "").strip(), "",
             "## Acceptance criteria", "\n".join(criteria_lines(criteria)).strip(), "",
             "## Must not break", "\n".join(bullets(must_not_break)).strip()]
    if (allowed or "").strip():
        parts += ["", "## Allowed files", "\n".join(bullets(allowed)).strip()]
    if (extra or "").strip():
        parts += ["", extra.strip()]
    return "\n".join(parts).rstrip() + "\n"


def _field(name: str, label: str, value: str, *, hint: str = "", rows: int = 0,
           placeholder: str = "", required: bool = False) -> str:
    need = ' required' if required else ''
    mark = ' <span class="req">required</span>' if required else ""
    if rows:
        control = (f'<textarea name="{name}" rows="{rows}" placeholder="{esc(placeholder)}"'
                   f'{need}>{esc(value)}</textarea>')
    else:
        control = (f'<input type="text" name="{name}" value="{esc(value)}"'
                   f' placeholder="{esc(placeholder)}"{need}>')
    return (f'<label class="frow"><span class="flab">{esc(label)}{mark}</span>'
            f'{control}' + (f'<span class="fhint">{hint}</span>' if hint else "")
            + "</label>")


def _form(values: dict, error: str = "", next_no: int = 1,
          ticket: int | None = None) -> str:
    callout = ""
    if error:
        callout = (f'<div class="callout bad" role="alert"><b>Not saved.</b> '
                   f"{esc(error)}</div>")
    return (
        callout
        + '<form method="post" action="/intake" class="intake">'
        + '<input type="hidden" name="ui" value="1">'
        + (f'<input type="hidden" name="ticket" value="{int(ticket)}">' if ticket else "")
        + _field("title", "Title", values.get("title", ""), required=True,
                 placeholder="What the ticket is about, in one line")
        + _field("why", "What/Why", values.get("why", ""), rows=3, required=True,
                 hint="The problem, in the voice of the person who has it.")
        + _field("criteria", "Acceptance criteria", values.get("criteria", ""), rows=5,
                 required=True,
                 hint="One checkable behaviour per line. At least one edge or failure case.")
        + _field("must_not_break", "Must not break", values.get("must_not_break", ""),
                 rows=3, required=True, hint="Contracts this change has to preserve.")
        + _field("allowed", "Allowed files (optional)", values.get("allowed", ""), rows=2,
                 hint="Globs the change may touch. Scoped work is cheaper work.")
        + '<div class="frow-actions">'
        + '<button class="btn" type="submit">Preview and stage</button>'
        + f'<span class="fhint">Nothing is written until you confirm on the next '
          f'page. This would be <code>tickets/ticket-{next_no:02d}'
          f'-\u2026</code>.</span>'
        + "</div></form>")


def _preview(markdown: str, staged: dict, next_no: int,
             ticket: int | None = None) -> str:
    problems = policyedit.ticket_problems(markdown)
    if problems:
        verdict = (f'<div class="callout bad" role="alert"><b>The gate would '
                   f'refuse this.</b> {esc("; ".join(problems))}</div>')
    else:
        verdict = ('<div class="callout ok"><b>This would pass gate 0.</b> '
                   'Both required sections are present and every criterion is '
                   'checkable. The runner may still stop on scope, budget or a '
                   'failing check — those are not documentary.</div>')
    return (
        verdict
        + '<div class="grid g-12 mt16"><div class="grid">'
        + panel("What would be written",
                f'<div class="body">{pre(markdown)}</div>',
                meta=esc(staged["name"]),
                foot=f'{count(len(markdown.splitlines()))} lines · '
                     f'{count(len(markdown))} characters')
        + "</div><div class=\"grid\">"
        + panel("The diff", f'<div class="body">{pre(staged["diff"])}</div>',
                meta="nothing on disk yet" if staged.get("creating") else "against disk")
        + panel("Write it", (
            '<div class="body">'
            f'<p class="muted">One token, one write. The file is '
            f'{"replaced after a backup is taken" if not staged.get("creating") else "created"} '
            f'— a path that appears in between is refused rather than overwritten — '
            f'and the write is one line in <code>evidence/ui/audit.jsonl</code>.</p>'
            + (f'<p class="muted">Ticket #{int(ticket)} is an issue in your forge; this '
               f'console cannot call it. Once the file exists, put it on the issue '
               f'with <code>gh issue edit {int(ticket)} --body-file '
               f'{esc(staged["name"])}</code>.</p>'
               if ticket and staged.get("creating") else "")
            + '<form method="post" action="/intake/apply" class="row">'
            '<input type="hidden" name="ui" value="1">'
            f'<input type="hidden" name="token" value="{esc(staged["token"])}">'
            '<button class="btn" type="submit">Write the ticket</button>'
            '<a class="btn ghost" href="/intake">Start again</a>'
            "</form></div>"))
        + "</div></div>"
    )


def _about(root: str, ticket: int | None) -> str:
    """What this form is looking at, when it was opened from a stopped run."""
    if not ticket:
        return ""
    existing = existing_ticket(root, ticket)
    if existing:
        return (f'<div class="callout"><b>Ticket #{int(ticket)}</b> \u2014 editing '
                f'<code>{esc(existing)}</code>, the copy in this repo. The diff on the '
                f'next page is against those bytes, and they are backed up before any '
                f'replacement.</div>')
    return (f'<div class="callout"><b>Ticket #{int(ticket)}</b> \u2014 no copy of it in '
            f'this repo. The issue lives in your forge and this console cannot call '
            f'it, so what you write here becomes '
            f'<code>tickets/ticket-{int(ticket):02d}-\u2026.md</code>; the next page '
            f'gives you the <code>gh issue edit</code> line to put on the issue.</div>')


def intake(root: str = ".", values: dict | None = None, error: str = "",
           staged: dict | None = None, ticket: int | None = None) -> str:
    values = dict(values or {})
    existing = existing_ticket(root, ticket) if ticket else ""
    if ticket and existing and not values:
        # opened from a stopped run: start from the file, so the person edits the
        # ticket they already have instead of retyping it
        values = parse_ticket(open(os.path.join(root, existing), encoding="utf-8").read())
    next_no = int(ticket) if ticket else next_ticket(root)[0]
    body = [
        head("Open a ticket",
             "A ticket the gate will accept, written here and held to the same rule "
             "the runner applies at gate 0 — so the run is not wasted on a heading.",
             crumb="Operate / Open a ticket",
             action=a("/tickets", "Tickets observed", cls="btn")),
    ]
    if staged is not None:
        body.append(_preview(str(values.get("markdown", "")), staged, next_no, ticket))
    else:
        body.append(_about(root, ticket))
        body.append('<div class="grid g-12 mt16"><div class="grid">'
                    + panel("The ticket", _form(values, error, next_no, ticket),
                            foot="The same fields the standard asks for: What/Why, "
                                 "Acceptance criteria, Must not break, Allowed files.")
                    + "</div><div class=\"grid\">"
                    + panel("Why here",
                            '<div class="body prose">'
                            "<p>The queue is the forge: a GitHub issue whose label is "
                            "the state. This screen does not replace it. It exists "
                            "because the most expensive stop on this factory is not "
                            "the build — it is a ticket with nothing to grade "
                            "against, and that is a documentary failure a form can "
                            "refuse at the door.</p>"
                            "<p>What it writes is a file: "
                            "<code>tickets/ticket-NN-slug.md</code>. Your forge will "
                            "not hear about it until you open the issue there; this "
                            "console cannot call the forge, by design.</p>"
                            "</div>")
                    + panel("What the gate demands",
                            '<div class="body prose">'
                            "<p>A <code>## What/Why</code>, at least one "
                            "<code>- [ ]</code> under <code>## Acceptance "
                            "criteria</code>, and something under "
                            "<code>## Must not break</code>. "
                            "<code>## Allowed files</code> is optional and worth it.</p>"
                            "<p>The rule is imported from the runner "
                            "(<code>runner.ticket_problems</code>), so the form and "
                            "the gate cannot disagree about what a ticket is.</p>"
                            "</div>")
                    + "</div></div>")
    return "".join(body)
