"""`/connectors`: what this console can reach, and how it knows.

Five rows, one per thing the runner talks to. Nothing on the page dials: each
row shows the configuration as it is on this request (which binary, which
variable) and the verdict from the last check, cached with its timestamp. A
connector nobody has checked says `never checked` — the screen would rather
admit that than infer reachability from a variable that happens to be set.

Pressing **Check now** starts the `connectors` job: a named, audited process with
a 2.5 s timeout per connector, whose log lands where every job's log lands. That
is the only place in this console where a packet leaves, and a person asked for
it by name.
"""
from __future__ import annotations

from .components import button, cell, esc, head, panel, raw, row, table, tag
from .fmt import ago
from . import connectors as reg

#: state → (label, tag kind). The words are the three states the panel promises,
#: and `unchecked` is deliberately not one of them.
PILL = {
    "ok": ("reachable", "ok"),
    "unreachable": ("unreachable", "bad"),
    "absent": ("not configured", "warn"),
    "unchecked": ("never checked", "plain"),
}


def _state(cell_state: dict) -> str:
    label, kind = PILL.get(cell_state["state"], PILL["unchecked"])
    return tag(label, kind)


def _when(row_data: dict) -> str:
    if row_data["state"] == "absent":
        return "not asked"
    if row_data["state"] == "unchecked" or not row_data["checked_at"]:
        return "never"
    taken = f"{row_data['checked_at']}"
    ms = row_data.get("ms")
    if isinstance(ms, int) and ms > 0:
        taken += f" · {ms} ms"
    return taken


def connectors(root: str = ".") -> str:
    rows = reg.screen_rows(root)
    checked = rows[0]["checked_at"] if rows else ""
    unresolved = [r for r in rows if r["state"] != "ok"]

    body = [head(
        "Connectors",
        "The five things the runner reaches out to: what each one powers, what it "
        "needs, and the verdict of the last check. This page dialled nothing — "
        "every state below was measured by the <code>connectors</code> job and "
        "cached.",
        crumb="Operate / Connectors",
        action=button("Check now", "connectors", kind="primary",
                      confirm="one short request per connector, about two seconds each"))]

    if not checked:
        body.append('<div class="callout"><b>Never checked on this machine.</b> The '
                    "configuration below is real — it was read on this request — but "
                    "reachability has not been measured. <b>Check now</b> runs the "
                    "job that does.</div>")
    else:
        body.append(f'<div class="callout"><b>Last check</b> {esc(ago(checked))} '
                    f"(<code>{esc(checked)}</code>). "
                    + (f"{len(rows) - len(unresolved)} of {len(rows)} connectors answered."
                       if unresolved else "All five answered.")
                    + " The job's own log is under "
                    f'<a href="/jobs">/jobs</a>.</div>')

    body.append('<div class="connectors">')
    body.append(panel(
        "What it can reach",
        table(
            [("connector", ""), ("state", ""), ("what it powers", ""),
             ("what it needs", ""), ("how it was checked", "")],
            [row(
                raw(f'<span class="cell-main">{esc(r["label"])}</span>'
                    f'<span class="cell-sub">{esc(r["id"])}</span>'),
                raw(_state(r)),
                cell(r["powers"], "wrap"),
                cell(r["needs"], "wrap"),
                raw(f'<span class="mono dim">{esc(r["detail"] or r["how"])}</span>'
                    + (f'<span class="cell-sub">{esc(_when(r))}</span>'
                       if r["detail"] else "")),
            ) for r in rows],
            empty="no connectors are registered",
            scroll=True),
        flush=True,
        meta=f"{sum(1 for r in rows if r['state'] != 'absent')} of {len(rows)} configured",
        foot="Credentials are named, never shown: the console reads whether a "
             "variable is set and sends it only to the endpoint it belongs to."))

    body.append(
        panel("What this panel is not",
              '<div class="body"><p>The console renders evidence and reads this '
              "machine. It has no forge token, no model key and no database; the "
              "runner is the thing with those, and this table is a view of the "
              "runner's world from the outside.</p>"
              "<p>A check is a named job, so it appears in the audit trail like "
              "every other write — including the ones that change nothing.</p></div>",
              foot="No credential can be entered on this page. The secrets file is "
                   "still the open item; when it lands it will be write-only."))
    body.append("</div>")
    return "".join(body)
