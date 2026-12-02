"""The console grammar: one shell, one page header, one tab row, six primitives.

Patterns are taken from what Salesforce Lightning, Databricks, Datadog, Kong
Konnect and PagerDuty actually ship (see docs/factory/ui.md § Research):

- a persistent dark rail with the product mark, a command/search pill, grouped
  nav, and exactly one filled pill for the current location;
- a page header band carrying breadcrumb, title, description, primary actions
  and a **tab row** with an underline indicator;
- a toolbar strip for filters under the tabs;
- cards on a pale canvas, dense tables, inline status chips.

Nothing here reads state. Pure strings in, pure strings out.
"""
from __future__ import annotations

import html

# ── icons ──────────────────────────────────────────────────────────────
# 16px stroke icons, drawn here so the app ships no icon dependency.
_PATHS = {
    # a design-system swatch: three stacked bars of different widths
    "swatch": "M4 6h9M4 12h16M4 18h6",
    "deck": "M3 12h4l2 5 4-10 2 5h2",
    "runs": "M4 6h16M4 12h16M4 18h10",
    "tickets": "M8 4h8a2 2 0 0 1 2 2v14l-4-3-4 3V6a2 2 0 0 1 2-2z",
    "gate": "M12 3l7 3v6c0 4-3 7-7 8-4-1-7-4-7-8V6l7-3z",
    "policy": "M6 3h9l4 4v14H6zM15 3v4h4",
    "access": "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7l8-4z M9 12l2 2 4-4",
    "models": "M4 7h16M4 12h16M4 17h10M18 15l2 2-2 2",
    "library": "M4 5h7v14H4zM13 5h7v14h-7",
    "monitor": "M3 12l3-3 3 6 3-9 3 6 3-3",
    "evals": "M5 4h14v16H5zM8 9l2 2 3-3M8 15h8",
    "review": "M4 4h11l5 5v11H4zM9 13l2 2 4-4",
    "evidence": "M12 3l8 4-8 4-8-4 8-4zM4 12l8 4 8-4M4 17l8 4 8-4",
    "security": "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7l8-4z M12 9v4M12 16h.01",
    "setup": "M10.5 3h3l.4 2.4 2 1.2 2.2-1 1.5 2.6-1.7 1.7v2.2l1.7 1.7-1.5 2.6-2.2-1-2 1.2L13.5 21h-3l-.4-2.4-2-1.2-2.2 1L4.4 15.8 6.1 14.1v-2.2L4.4 10.2l1.5-2.6 2.2 1 2-1.2z",
    "jobs": "M4 5h16v14H4zM8 9l2 3-2 3M13 15h4",
    "search": "M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14zM20 20l-4-4",
    "sun": "M12 4v2M12 18v2M4 12H2M22 12h-2M6 6l1.5 1.5M16.5 16.5L18 18M18 6l-1.5 1.5M7.5 16.5L6 18M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
    "moon": "M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z",
    "density": "M4 7h16M4 12h16M4 17h16",
    "logout": "M9 4H5v16h4M15 8l4 4-4 4M9 12h10",
    "menu": "M4 7h16M4 12h16M4 17h16",
    "chevrons": "M14 7l-5 5 5 5",
}

#: The rail. Order follows the five products' convention: what is happening,
#: what governs it, what operates it, what proves it, then setup.
NAV: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("Observe", (
        ("deck", "Overview", "deck"),
        ("runs", "Runs", "runs"),
        ("tickets", "Tickets", "tickets"),
    )),
    ("Govern", (
        ("gates", "Quality gate", "gate"),
        ("policy", "Policy", "policy"),
        ("access", "Access", "access"),
    )),
    ("Operate", (
        ("models", "Models & cost", "models"),
        ("library", "Rules & playbooks", "library"),
        ("monitor", "Monitoring", "monitor"),
    )),
    ("Prove", (
        ("evals", "Evals", "evals"),
        ("review", "Review", "review"),
        ("evidence", "Evidence", "evidence"),
        ("security", "Security", "security"),
    )),
    ("Configure", (
        ("setup", "Setup", "setup"),
        ("jobs", "Job log", "jobs"),
        ("style", "Design system", "swatch"),
    )),
)

_TITLES = {slug: label for _, group in NAV for slug, label, _icon in group}

#: Where each screen sits in the rail's taxonomy, so a page's breadcrumb agrees
#: with the nav item that is lit up. Detail pages pass their own trail.
#: plain text, escaped once by head(). Pre-escaping here used to double-escape
#: every "&" in a title ("Models &amp;amp; cost").
_CRUMBS = {label: f"{group} / {label}"
           for group, items in NAV for _slug, label, _icon in items}
_CRUMBS["Deck"] = "Observe / Overview"


#: The canvas colour, painted by the first bytes of the document, before
#: `app.css` has been fetched. It duplicates `--bg` on purpose: the whole point is
#: that it exists before the stylesheet does. `test_web` keeps the two in step.
_BOOT_BG = {"dark": "#080b11", "light": "#f3f5f9"}
_BOOT_SCHEME = {"dark": "dark", "light": "light"}

#: The chrome a person chose last time lives in a cookie as well as localStorage,
#: so the *server* can render the shell in that state. localStorage alone meant
#: every navigation painted dark-and-open first and then corrected itself.
PREFERENCES = {"theme": ("dark", "light"),
               "density": ("comfortable", "compact"),
               "rail": ("open", "collapsed")}


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value))


def vsep() -> str:
    """A hairline between facts in a meta line, instead of a middle dot."""
    return '<span class="vsep" aria-hidden="true"></span>'


def meta_line(*parts: str) -> str:
    return vsep().join(p for p in parts if p)


def icon(name: str, size: int = 16) -> str:
    path = _PATHS.get(name, _PATHS["runs"])
    return (f'<svg viewBox="0 0 24 24" width="{size}" height="{size}" fill="none" '
            f'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true"><path d="{path}"/></svg>')


def label_of(slug: str) -> str:
    return _TITLES.get(slug, slug.title())


_GROUP_OF = {slug: group.lower() for group, items in NAV for slug, _l, _i in items}


def group_of(screen: str) -> str:
    """The verb this screen sits under. It drives one attribute on <body>, and
    every accent on the page follows it."""
    return _GROUP_OF.get(screen, "observe")


def nav(screen: str, counts: dict[str, str] | None = None) -> str:
    """The rail: five collapsible groups, each a native <details>, so folding a
    section away is keyboard-usable and works with the script switched off.

    Every group ships *open*: a first-time visitor has to be able to read all
    fifteen destinations without guessing which of five labels hides them. The
    script folds the ones a person folded; the group holding the current screen
    is never folded."""
    counts = counts or {}
    here = {slug: group for group, items in NAV for slug, _l, _i in items}
    out = []
    for group, items in NAV:
        is_open = True
        out.append(f'<details class="grp"{" open" if is_open else ""}>'
                   f"<summary><span>{esc(group)}</span></summary>")
        for slug, label, icon_name in items:
            current = ' aria-current="page"' if slug == screen else ""
            badge = counts.get(slug, "")
            badge_html = f'<span class="count">{esc(badge)}</span>' if badge else ""
            out.append(f'<a href="/{slug}"{current} title="{esc(label)}">{icon(icon_name)}'
                       f"<span>{esc(label)}</span>{badge_html}</a>")
        out.append("</details>")
    return "".join(out)


def tabs(items: list[tuple[str, str, str]], active: str) -> str:
    """Page-level tabs: (label, href, key) — underline indicator, optional count
    already embedded in the label by the caller."""
    out = []
    for label, href, key in items:
        # aria-current="page" is reserved for the rail: a tab selects a view of
        # this page, it does not navigate to another one.
        current = ' aria-current="true"' if key == active else ""
        out.append(f'<a href="{esc(href)}"{current}>{label}</a>')
    return f'<nav class="tabs" aria-label="Page sections">{"".join(out)}</nav>'


def page(screen: str, content: str, *, pips: str = "", build: str = "",
         session: str = "", theme: str = "dark", density: str = "comfortable",
         rail: str = "open") -> str:
    """The shell: a collapsible rail on the left, a utility bar on top, the
    session row, the page below. `content` starts with `head(...)`, the page
    header card.

    `session` is the same row on every screen: the eight figures an operator
    carries between pages, so moving from Runs to Models does not cost them the
    context they just had. It is rendered by `fmt.session` from the same reads
    the screen below it uses, so the row and the page cannot disagree."""
    theme = theme if theme in PREFERENCES["theme"] else "dark"
    density = density if density in PREFERENCES["density"] else "comfortable"
    rail = rail if rail in PREFERENCES["rail"] else "open"
    return f"""<!doctype html>
<html lang="en" data-theme="{theme}" data-density="{density}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="{_BOOT_SCHEME[theme]}">
<title>{esc(label_of(screen))} · Foundry console</title>
<meta name="description" content="Foundry console: {esc(label_of(screen))}. Every number on this screen is read from evidence on the request that rendered it.">
<style>html{{background:{_BOOT_BG[theme]};color-scheme:{_BOOT_SCHEME[theme]}}}</style>
<link rel="stylesheet" href="/assets/app.css">
</head>
<body data-screen="{esc(screen)}" data-group="{esc(group_of(screen))}">
<div class="app" data-rail="{rail}">
  <aside class="side" id="rail">
    <div class="side-head">
      <a class="brand" href="/deck">
        <span class="glyph" aria-hidden="true">F</span>
        <span class="name"><b>FOUNDRY</b><span>console</span></span>
      </a>
      <button class="rail-toggle" type="button" data-rail-toggle
              aria-label="Collapse navigation" aria-expanded="true" aria-controls="rail">{icon("chevrons", 14)}</button>
    </div>
    <nav class="nav" aria-label="Primary">{nav(screen)}</nav>
    <div class="side-foot">{build}</div>
  </aside>
  <div class="canvas">
    <header class="topbar">
      <button class="icon-btn menu-btn" type="button" data-drawer
              aria-label="Open navigation" aria-controls="rail">{icon("menu", 15)}</button>
      <button class="search-pill" type="button" data-palette>
        {icon("search", 14)}<span>Search or jump to…</span><kbd>⌘K</kbd>
      </button>
      <span class="spacer"></span>
      <div class="pips-inline">{pips or '<span class="pip ok"><em></em>local · offline</span>'}</div>
      <button class="icon-btn" type="button" data-theme-toggle aria-label="Switch theme"
              title="Switch theme">{icon("moon", 14)}</button>
      <button class="icon-btn" type="button" data-density-toggle aria-label="Switch density"
              title="Switch density">{icon("density", 14)}</button>
    </header>
    {session}
    <main class="content">{content}</main>
  </div>
</div>
<div class="palette" id="palette" hidden>
  <div class="palette-box" role="dialog" aria-modal="true" aria-label="Go to">
    <input type="text" id="palette-input" placeholder="Go to a screen or search a run…" autocomplete="off">
    <div class="palette-list" id="palette-list">{palette_list()}</div>
  </div>
</div>
<div id="toast" role="status" aria-live="polite"></div>
<script src="/assets/app.js" defer></script>
</body></html>"""


def palette_list() -> str:
    """Every destination the palette can reach, rendered server-side so the
    filter is a DOM search and not a second source of navigation truth."""
    return "".join(
        f'<a href="/{slug}" data-palette-item><span class="lbl">{esc(label)}</span>'
        f"<span>{esc(group)}</span></a>"
        for group, items in NAV for slug, label, _icon in items)


# ── page header ────────────────────────────────────────────────────────
def head(title: str, sub: str = "", *, action: str = "", crumb: str = "",
         tabbar: str = "", icon_name: str = "") -> str:
    """The header band: breadcrumb, title (+icon), description, actions, tabs.

    The breadcrumb, not a back arrow, is how a detail page says where it sits:
    the pattern all five products use. `crumb` defaults to the title itself.
    """
    trail = crumb or _CRUMBS.get(title, title)
    crumb_html = (f'<div class="crumbs"><a href="/">Factory</a>'
                  f'<span class="sep">/</span><span>{trail if "<" in trail else esc(trail)}</span></div>')
    glyph = f'<span class="head-glyph">{icon(icon_name, 22)}</span>' if icon_name else ""
    return (f'<div class="screen-head">'
            f"{crumb_html}"
            f'<div class="title-row"><div class="title-block">'
            f"{glyph}<div><h1>{title}</h1>"
            + (f'<div class="sub">{sub}</div>' if sub else "")
            + f'</div></div><div class="actions">{action}</div></div>'
            f"{tabbar}</div>")


# ── primitives ─────────────────────────────────────────────────────────
def panel(title: str, body: str, *, meta: str = "", action: str = "",
          flush: bool = False, foot: str = "") -> str:
    """A card. No numbered headers: in this idiom a panel is titled by its
    content, and the page's tabs carry the structure."""
    header = ""
    if title or meta or action:
        header = (f'<header><b>{esc(title)}</b><span class="spacer"></span>'
                  f'<span class="meta">{meta}</span>{action}</header>')
    # Some callers hand over their own `.body` (they append a legend or a foot
    # line after it); wrapping again would double the padding.
    own_body = body.lstrip().startswith('<div class="body">')
    body_html = body if (flush or own_body) else f'<div class="body">{body}</div>'
    return f'<section class="panel">{header}{body_html}' + \
        (f'<div class="foot">{foot}</div>' if foot else "") + "</section>"


def metric(label: str, value: str, note: str = "", cls: str = "") -> str:
    klass = f"metric {cls}".strip()
    return (f'<div class="{klass}"><div class="label">{esc(label)}</div>'
            f'<div class="value">{value}</div>'
            + (f'<div class="note">{note}</div>' if note else "") + "</div>")


def strip(metrics: list[str]) -> str:
    return f'<div class="strip">{"".join(metrics)}</div>'


def table(headers: list[tuple[str, str]], rows: list[str], *, empty: str = "No rows yet",
          scroll: bool = False, select: str = "") -> str:
    """A dense table.

    Two opt-ins, both about long tables rather than looks:

    - `scroll` gives the wrapper its own vertical scrollport, which is the only
      way `position: sticky` can pin the column heads: with a wrapper that never
      scrolls, a sticky `th` has nothing to stick to. Use it for tables that run
      past a screenful.
    - `select` marks the table as one whose rows remember where you were. The
      script keeps the mark in `sessionStorage` keyed by this name; the mark is a
      `data-selected` attribute, not `aria-selected`, because it is a visual
      bookmark and announces nothing a screen reader should hear twice.
    """
    if not rows:
        return f'<div class="empty">{empty}</div>'
    head_html = "".join(f'<th class="{cls}">{esc(h)}</th>' if cls else f"<th>{esc(h)}</th>"
                        for h, cls in headers)
    klass = "table-wrap scroll" if scroll else "table-wrap"
    attr = f' data-select="{esc(select)}"' if select else ""
    return (f'<div class="{klass}"><table{attr}><thead><tr>{head_html}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table></div>")


def row(*cells: str, cls: str = "", key: str = "") -> str:
    """A table row. `key` is the row's stable identity, used only by the
    row-selection bookmark."""
    attrs = (f' class="{cls}"' if cls else "") + (f' data-row="{esc(key)}"' if key else "")
    return f"<tr{attrs}>" + "".join(cells) + "</tr>"


def cell(value: object, cls: str = "") -> str:
    klass = f' class="{cls}"' if cls else ""
    return f"<td{klass}>{esc(value)}</td>"


def num(value: object, cls: str = "num") -> str:
    return cell(value, cls)


def raw(value: object, cls: str = "") -> str:
    """A cell whose value is already HTML. Named `raw` so each use is a decision."""
    klass = f' class="{cls}"' if cls else ""
    return f"<td{klass}>{value}</td>"


def main_cell(title: str, sub: str = "", href: str = "") -> str:
    """The two-line primary cell Kong and PagerDuty both use: name, then a muted
    second line. Link on the name only, so the row stays scannable."""
    name = f'<a class="cell-main" href="{esc(href)}">{esc(title)}</a>' if href else \
        f'<span class="cell-main">{esc(title)}</span>'
    sub_html = f'<span class="cell-sub">{esc(sub)}</span>' if sub else ""
    return f"<td>{name}{sub_html}</td>"


def tag(text: str, kind: str = "") -> str:
    klass = f"tag {kind}".strip()
    return f'<span class="{klass}"><span class="dot"></span>{esc(text)}</span>'


def a(href: str, text: str, cls: str = "") -> str:
    klass = f' class="{cls}"' if cls else ""
    return f'<a href="{esc(href)}"{klass}>{esc(text)}</a>'


def kvlist(items_: list[tuple[str, str]]) -> str:
    """Label on the left, a value (often a chip) on the right — the read-only
    counterpart of `kv`, used where the value is a state rather than a number."""
    return ('<div class="list">' + "".join(
        f'<div class="li"><span class="k">{esc(label)}</span><span>{value}</span></div>'
        for label, value in items_) + "</div>")


def kv(pairs: list[tuple[str, str]]) -> str:
    body = "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in pairs)
    return f'<dl class="kv">{body}</dl>'


def pre(text: str, *, max_height: str = "") -> str:
    klass = ' class="pre-tall"' if max_height else ""
    return f"<pre{klass}>{esc(text)}</pre>"


def empty(text: str, hint: str = "") -> str:
    hint_html = f" <kbd>{esc(hint)}</kbd>" if hint else ""
    return f'<div class="empty">{esc(text)}{hint_html}</div>'


def button(label: str, job: str = "", *, kind: str = "", confirm: str = "",
           data: str = "", href: str = "") -> str:
    """A button is a named job, or a link. Never a command."""
    if href:
        klass = f"btn {kind}".strip()
        return f'<a class="{klass}" href="{esc(href)}">{esc(label)}</a>'
    attrs = []
    if job:
        attrs.append(f'data-job="{esc(job)}"')
    if confirm:
        attrs.append(f'data-confirm="{esc(confirm)}"')
    if data:
        attrs.append(data)
    klass = f"btn {kind}".strip()
    return f'<button class="{klass}" type="button" {" ".join(attrs)}>{esc(label)}</button>'


def toolbar(left: str, right: str = "") -> str:
    return f'<div class="toolbar">{left}<span class="spacer"></span>{right}</div>'


def segmented(items: list[tuple[str, str, str]], active: str) -> str:
    """Filter control inside a view — Databricks uses these next to the tabs and
    the distinction matters: tabs change the view, segments refine it."""
    out = []
    for label, href, key in items:
        # aria-current="page" is reserved for the rail: a tab selects a view of
        # this page, it does not navigate to another one.
        current = ' aria-current="true"' if key == active else ""
        out.append(f'<a href="{esc(href)}"{current}>{label}</a>')
    return f'<div class="seg">{"".join(out)}</div>'


def bars(items_: list[tuple[str, float, str]], *, hot_when_over: float | None = None) -> str:
    if not items_:
        return empty("No data yet")
    top = max((v for _, v, _ in items_), default=0) or 1
    out = []
    for label, frac, value in items_:
        width = max(0.0, min(1.0, frac / top if top > 1 else frac)) * 100
        hot = " hot" if hot_when_over is not None and frac > hot_when_over else ""
        out.append(f'<div class="bar-row"><span class="k">{esc(label)}</span>'
                   f'<span class="track"><span class="fill{hot}" '
                   f'style="display:block;width:{width:.1f}%"></span></span>'
                   f'<span class="v">{value}</span></div>')
    return f'<div class="bars">{"".join(out)}</div>'


def split_bar(parts: list[tuple[str, int, str]]) -> str:
    total = sum(c for _, c, _ in parts) or 1
    # `kind` is a class name (done | help | stuck | other), never a colour: the
    # palette lives in the stylesheet and the caller names an outcome.
    segs = "".join(f'<i class="{esc(kind)}" style="--w:{100 * c / total:.2f}%"></i>'
                   for _l, c, kind in parts)
    legend = "".join(f'<span><em class="{esc(kind)}"></em>{esc(l)} '
                     f'<b>{c:,}</b></span>' for l, c, kind in parts)
    return f'<div class="split">{segs}</div><div class="legend">{legend}</div>'


def trace(items_: list[dict]) -> str:
    if not items_:
        return empty("No trace recorded")
    out = []
    for step in items_:
        klass = "attention" if step.get("attention") else ("deny" if step.get("deny") else "")
        stamp = f'<span class="t">{esc(step.get("time", ""))}</span>' if step.get("time") else ""
        out.append(f'<li class="{klass}"><b>{esc(step.get("kind", ""))}</b> '
                   f'{esc(step.get("detail", ""))}{stamp}</li>')
    return f'<ul class="trace">{"".join(out)}</ul>'


def doc(text_html: str) -> str:
    return f'<div class="doc">{text_html}</div>'
