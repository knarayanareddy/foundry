"""The design system, as a page.

Every component and every state the console can render, in one place, drawn by
the same code the screens use. It exists so "is it consistent?" is a question
with an answer you can look at, instead of an opinion: if a screen disagrees
with this page, the screen is wrong.
"""

from __future__ import annotations

from .components import (a, button, cell, empty, esc, head, kv, kvlist, main_cell,
                         metric, num, panel, pre, raw, row, segmented, split_bar,
                         strip, table, tabs, tag, toolbar)
from . import fmt


def _swatch(label: str, token: str, note: str = "") -> str:
    """A colour chip whose own background is the token, so the sample cannot
    drift from the value."""
    return (f'<div class="sw">'
            f'<span class="chip" style="background:var({token})"></span>'
            f'<span class="nm">{esc(label)}</span>'
            f'<span class="tk">{esc(token)}</span>'
            + (f'<span class="nt">{esc(note)}</span>' if note else "")
            + "</div>")


def style(root: str = ".") -> str:
    tabbar = tabs([("Trace", "/style?tab=trace", "trace"),
                   ("Artifacts <span class=\"badge\">5</span>", "/style?tab=artifacts", "artifacts"),
                   ("Ledger", "/style?tab=ledger", "ledger"),
                   ("Budget", "/style?tab=budget", "budget")], "trace")

    body = [head("Design system",
                 "Every component in every state, drawn by the same functions the screens "
                 "call. One page, so a drift shows up here before it shows up in front of you.",
                 crumb="Configure / Design system",
                 action=button("Copy the CSS path", href="/assets/app.css"),
                 tabbar=tabbar)]

    body.append('<div class="grid g-21">')
    body.append('<div class="grid stack">')

    body.append(panel("Navigation", (
        '<p class="muted">Two levels, deliberately different shapes. A <b>tab</b> changes '
        'which view of this object you are reading and carries the section accent. A '
        '<b>facet</b> refines the rows inside that view and stays neutral, so it can never '
        'be mistaken for the tab you are in.</p>'
        '<div class="demo-row"><span class="demo-k">tabs</span>'
        + tabs([("Trace", "/style", "trace"), ("Artifacts", "/style", "artifacts"),
                ("Ledger", "/style", "ledger")], "trace") + "</div>"
        '<div class="demo-row"><span class="demo-k">facet</span>'
        + segmented([("All runs", "/style", "all"), ("Agent-done", "/style", "done"),
                     ("Needs a human", "/style", "help")], "all") + "</div>"
        '<div class="demo-row"><span class="demo-k">breadcrumb</span>'
        '<div class="crumbs"><a href="/">Factory</a><span class="sep">/</span>'
        '<span>Configure / Design system</span></div></div>'), flush=False))

    body.append(panel("Buttons: the eight states", (
        '<div class="demo-row">'
        + button("Primary", kind="primary") + button("Default")
        + '<button class="btn" disabled>Disabled</button>'
        + '<button class="btn is-loading">Running</button>'
        + '<button class="btn is-ok">Applied</button>'
        + '<button class="btn is-error">Refused</button>'
        + button("Ghost", kind="ghost") + button("Small", kind="sm")
        + "</div>"
        '<p class="hint">Default, hover, focus-visible, active, disabled, loading, success and '
        'error. A button that starts work shows the spinner in place, so the layout never '
        'jumps while a job runs.</p>'), flush=False))

    body.append(panel("Chips and status", (
        '<div class="demo-row">' + tag("pass", "ok") + tag("escalated", "warn")
        + tag("refused", "bad") + tag("info", "info") + tag("plain", "plain")
        + tag("no dot, plain text") + "</div>"
        '<p class="hint">The dot carries the state in colour and the label carries it in '
        'words: one of the two is enough for anyone, and neither is a guess.</p>'), flush=False))

    body.append(panel("Session row", (
        '<p class="muted">The row under the topbar, on every screen, drawn by <code>fmt.session'
        '</code> from the same read the pips in the topbar use, so the two can never disagree. '
        'Eight figures, each one a link to the evidence behind it:</p>'
        + kv([("runs · done · needs help", "the board, and the two ways a run ends badly"),
              ("gate pass", "of the runs that reached a gate, not of all runs"),
              ("chains", "journal and ledger both verify, out of every run on disk"),
              ("spend · tokens", "measured, never estimated"),
              ("evals", "solved over cases; a hyphen when the cases cannot be read")])
        + '<p class="hint">It does not move. A figure that animates makes a reader wait for it, '
          'and a console is read at a glance.</p>'), flush=False))

    body.append(panel("Table", table(
        [("run", ""), ("outcome", ""), ("tokens", "num"), ("cost", "num"), ("chain", "")],
        [row(main_cell("run-issue-12-20261202-191916", "issue 12 · budget exhausted", href="/runs"),
             raw(tag("needs help", "warn")), num("1,540"), num("$0.0180"), raw(tag("ok", "ok"))),
         row(main_cell("run-issue-7-20261201-231025", "issue 7 · done, legacy", href="/runs"),
             raw(tag("done", "ok")), num("-"), num("-"), raw(tag("none", "plain"))),
         row(main_cell("run-issue-9-20261201-235613", "issue 9 · escalated", href="/runs"),
             raw(tag("needs help", "warn")), num("6,160"), num("$0.0720"), raw(tag("ok", "ok")))])
        .replace("<tbody><tr>", '<tbody><tr data-selected="true">', 1),
        flush=True,
        foot="A missing value is a hyphen, never a dash and never a blank cell. The tinted row "
             "is the bookmark: the row you last opened, still marked when you come back from it. "
             "Long tables pass scroll=True, which gives the wrapper its own scrollport so the "
             "column heads can pin while the rows move under them."))

    body.append(panel("Notices", (
        '<div class="callout ok"><b>This would pass gate 0.</b> A notice that a person '
        'did the thing right says what was checked, not that it was "successful".</div>'
        '<div class="callout bad"><b>Not saved.</b> the gate would refuse this: at least '
        'one <code>- [ ]</code> criterion under ## Acceptance criteria. A refusal names '
        'the rule and the place, and the form keeps what was typed.</div>'
        '<div class="callout">An ordinary notice, for context that is neither good nor '
        'bad news.</div>'), flush=False,
        foot="One shape, three tones. The only place this console raises its voice "
             "about a write."))

    body.append(panel("Empty state", empty("no evidence in this directory yet",
                                           hint="press Simulate"), flush=False,
                      foot="The empty state says what would fill it, not just that it is empty."))

    body.append(panel("Prose", (
        '<p>The written explanation of a screen sits in a paragraph, 13px, at a measure of '
        '72 characters. Anything longer is a document, and documents are read on the screen '
        'that owns them. Emphasis is weight and colour, never an underline that pretends to '
        'be a link.</p>'), flush=False))

    body.append("</div>")  # end left column

    body.append('<div class="grid stack">')
    body.append(panel("Section hues", (
        '<p class="muted">Five verbs, five temperatures. The accent follows the group you '
        'are in and touches exactly three things: the current nav item, the tick beside the '
        'title, and the tab you are on. Nothing else takes a colour.</p>'
        '<div class="sw-grid">'
        + _swatch("Observe", "--hue-observe") + _swatch("Govern", "--hue-govern")
        + _swatch("Operate", "--hue-operate") + _swatch("Prove", "--hue-prove")
        + _swatch("Configure", "--hue-configure") + "</div>"), flush=False))

    body.append(panel("Surfaces and ink", (
        '<div class="sw-grid">'
        + _swatch("canvas", "--bg") + _swatch("panel", "--surface")
        + _swatch("recessed", "--surface-2") + _swatch("control", "--surface-3")
        + _swatch("raised", "--surface-4") + _swatch("hairline", "--border")
        + _swatch("text", "--text") + _swatch("text 2", "--text-2")
        + _swatch("text 3", "--text-3") + _swatch("text 4", "--text-4")
        + "</div>"), flush=False))

    body.append(panel("Status", (
        '<div class="sw-grid">'
        + _swatch("ok", "--ok") + _swatch("warn", "--warn")
        + _swatch("danger", "--danger") + _swatch("info", "--info") + "</div>"), flush=False))

    body.append(panel("Scale", (
        '<dl class="kv"><dt>type</dt><dd>11 · 12 · 13 · 14 · 16 · 20 · 24 · 28 px. Nothing '
        'functional below 11, and 11 is only for labels.</dd>'
        '<dt>space</dt><dd>2 · 4 · 8 · 12 · 16 · 20 · 24 · 28 · 32. No other number appears '
        'in a padding, margin or gap.</dd>'
        '<dt>radius</dt><dd>6 · 8 · 12 px, and a pill for chips.</dd>'
        '<dt>motion</dt><dd>120ms and 180ms on one curve; reduced-motion sets both to zero.</dd>'
        '<dt>density</dt><dd>40px rows comfortable, 32px compact.</dd></dl>'), flush=False))

    body.append(panel("Metric strip", strip([
        metric("gate pass", fmt.pct(0.39), "of runs that reached a gate"),
        metric("spend", fmt.money(0.52), "measured"),
        metric("needs help", "22", "of 36 runs", "warn"),
    ]), flush=False))

    body.append(panel("Key and value", kv([("profile", "local-sim"), ("budget", "120,000 tokens"),
                                          ("status", "exceeded")]), flush=False))

    body.append(panel("Log", pre("19:19:16  state    state anchored: ticket\n"
                                 "19:19:16  claim    run claimed ticket #12\n"
                                 "19:19:16  budget   EXCEEDED before build: 1540/1000 tokens"),
                      flush=False))

    body.append("</div>")  # end right column
    body.append("</div>")

    body.append(panel("Ledger of decisions this page is held to", (
        '<div class="list">'
        '<div class="li"><span class="k">One token block</span><span>every colour and font '
        'family is declared in <code>:root</code>, and used by name below it</span></div>'
        '<div class="li"><span class="k">Two navigation levels</span><span>tab = view, facet '
        '= rows; they never share a shape</span></div>'
        '<div class="li"><span class="k">One accent</span><span>the current section, in three '
        'places, nowhere else</span></div>'
        '<div class="li"><span class="k">Hairlines, not shadows</span><span>panels are '
        'separated by a 1px line; shadow is only for things that float</span></div>'
        '<div class="li"><span class="k">Tabular numerals</span><span>every number is '
        'monospaced-for-digits, so columns do not shiver</span></div>'
        '<div class="li"><span class="k">The session row never forks</span><span>the topbar '
        'pips and the row below them come from one read of the evidence</span></div>'
        '<div class="li"><span class="k">Heads pin, rows move</span><span>a table longer than '
        'the screen keeps its column heads; the wrapper scrolls, not the page</span></div>'
        "</div>"), flush=False,
        foot='<a href="/library/README">Where this is written down: docs/factory/ui.md</a>'))

    return "".join(body)
