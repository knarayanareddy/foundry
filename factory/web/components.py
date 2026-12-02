"""The machine-room component grammar.

Small, boring HTML helpers so every screen is built from the same six parts:
a panel with a numbered header, a metric strip, a table, a trace, a bar row and
a code pane. Consistency is the design: one place to change the shell, one set
of spacing decisions, one escaping rule.

Nothing here talks to the filesystem or the network. Pure string in, pure
string out, which is also what makes the screens testable.
"""
from __future__ import annotations

import html

#: The rail. Order is deliberate: what is happening now, then what governs it,
#: then how it is proven, then how it is set up.
NAV: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("observe", (
        ("deck", "Deck", "01"),
        ("runs", "Runs", "02"),
        ("tickets", "Tickets", "03"),
    )),
    ("govern", (
        ("gates", "Quality gate", "04"),
        ("policy", "Policy", "05"),
        ("access", "Access", "06"),
    )),
    ("operate", (
        ("models", "Models & cost", "07"),
        ("library", "Rules & playbooks", "08"),
        ("monitor", "Monitoring", "09"),
    )),
    ("prove", (
        ("evals", "Evals", "10"),
        ("review", "Review", "11"),
        ("evidence", "Evidence", "12"),
        ("security", "Security", "13"),
    )),
    ("setup", (
        ("setup", "Setup", "14"),
        ("jobs", "Job log", "15"),
    )),
)

_TITLES = {slug: f"{idx} · {label}" for _, group in NAV for slug, label, idx in group}


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value))


def idx_of(slug: str) -> str:
    for _, group in NAV:
        for name, _label, idx in group:
            if name == slug:
                return idx
    return "00"


def label_of(slug: str) -> str:
    for _, group in NAV:
        for name, label, _idx in group:
            if name == slug:
                return label
    return slug


def nav(screen: str) -> str:
    out = []
    for group, items in NAV:
        out.append(f'<div class="group">{esc(group)}</div>')
        for slug, label, idx in items:
            current = ' aria-current="page"' if slug == screen else ""
            out.append(f'<a href="/{slug}"{current}><i>{idx}</i>{esc(label)}</a>')
    return "".join(out)


def page(screen: str, content: str, *, pips: str = "", build: str = "",
         ticker: str = "") -> str:
    """The shell: rail, top bar, screen content, ledger ticker."""
    crumb = (f'<span class="crumb">factory / <b>{esc(label_of(screen))}</b></span>')
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FOUNDRY · {esc(label_of(screen))}</title>
<link rel="stylesheet" href="/assets/app.css">
</head>
<body data-screen="{esc(screen)}">
<div class="shell">
  <aside class="rail">
    <div class="mark"><b>FOUNDRY</b><span>machine room</span></div>
    <nav class="nav">{nav(screen)}</nav>
    <div class="rail-foot">{build or "no build stamp"}</div>
  </aside>
  <div class="main">
    <div class="topbar">
      {crumb}
      <span class="spacer"></span>
      <div class="pips">{pips}</div>
      <span class="clock" id="clock">--:--:--</span>
    </div>
    <main>{content}</main>
    <div class="ticker">
      <span class="lbl">ledger</span>
      <div class="lane" id="ticker-lane">{ticker or '<span class="dim">no ledger entries yet</span>'}</div>
    </div>
  </div>
</div>
<div id="toast" role="status" aria-live="polite"></div>
<script src="/assets/app.js" defer></script>
</body></html>"""


# ── primitives ──────────────────────────────────────────────────────────
def head(idx: str, title: str, sub: str = "", action: str = "") -> str:
    return (f'<div class="screen-head"><span class="idx">{esc(idx)}</span>'
            f"<div><h1>{esc(title)}</h1>"
            + (f'<div class="sub">{sub}</div>' if sub else "")
            + f'</div><span class="spacer"></span>{action}</div>')


def panel(title: str, body: str, *, meta: str = "", action: str = "",
          flush: bool = False, foot: str = "", idx: str = "") -> str:
    header = ""
    if title or meta or action or idx:
        # an empty header is a 34px bar of nothing: a metric strip is its own header
        header = (f'<header>{f"<span class=dim>{esc(idx)}</span>" if idx else ""}'
                  f"<b>{esc(title)}</b><span class=\"spacer\"></span>"
                  f'<span class="meta">{meta}</span>{action}</header>')
    body_html = body if flush else f'<div class="body">{body}</div>'
    return (f'<section class="panel">{header}{body_html}'
            + (f'<div class="foot">{foot}</div>' if foot else "")
            + "</section>")


def metric(label: str, value: str, note: str = "", cls: str = "") -> str:
    klass = f"metric {cls}".strip()
    return (f'<div class="{klass}"><div class="label">{esc(label)}</div>'
            f'<div class="value">{value}</div>'
            + (f'<div class="note">{note}</div>' if note else "") + "</div>")


def strip(metrics: list[str]) -> str:
    return f'<div class="strip">{"".join(metrics)}</div>'


def table(headers: list[tuple[str, str]], rows: list[str], *, empty: str = "no rows") -> str:
    if not rows:
        return f'<div class="empty">{empty}</div>'
    head_html = "".join(f'<th class="{cls}">{esc(h)}</th>' if cls else f"<th>{esc(h)}</th>"
                        for h, cls in headers)
    return (f"<table><thead><tr>{head_html}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>")


def row(*cells: str, cls: str = "") -> str:
    """`cells` are pre-escaped HTML; use `cell()` for text values."""
    return f'<tr class="{cls}">' + "".join(cells) + "</tr>"


def cell(value: object, cls: str = "") -> str:
    klass = f' class="{cls}"' if cls else ""
    return f"<td{klass}>{esc(value)}</td>"


def num(value: object, cls: str = "num") -> str:
    return cell(value, cls)


def raw(value: object, cls: str = "") -> str:
    """A cell whose value is already HTML (a tag, a link, a button).

    Named `raw` so every use is a visible decision: escaping is the default and
    this function exists for the handful of places that render a component.
    """
    klass = f' class="{cls}"' if cls else ""
    return f"<td{klass}>{value}</td>"


def tag(text: str, kind: str = "") -> str:
    klass = f"tag {kind}".strip()
    return f'<span class="{klass}"><span class="dot"></span>{esc(text)}</span>'


def a(href: str, text: str) -> str:
    return f'<a href="{esc(href)}">{esc(text)}</a>'


def kv(pairs: list[tuple[str, str]]) -> str:
    body = "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in pairs)
    return f'<dl class="kv">{body}</dl>'


def pre(text: str, *, max_height: str = "") -> str:
    style = f' style="max-height:{esc(max_height)}"' if max_height else ""
    return f"<pre{style}>{esc(text)}</pre>"


def empty(text: str, hint: str = "") -> str:
    hint_html = f" · <kbd>{esc(hint)}</kbd>" if hint else ""
    return f'<div class="empty">{esc(text)}{hint_html}</div>'


def button(label: str, job: str = "", *, kind: str = "", confirm: str = "",
           data: str = "") -> str:
    """A button is a *named job* or nothing. There is no free-form command here."""
    attrs = []
    if job:
        attrs.append(f'data-job="{esc(job)}"')
    if confirm:
        attrs.append(f'data-confirm="{esc(confirm)}"')
    if data:
        attrs.append(data)
    klass = f"btn {kind}".strip()
    return f'<button class="{klass}" type="button" {" ".join(attrs)}>{esc(label)}</button>'


def bars(items: list[tuple[str, float, str]], *, hot_when_over: float | None = None) -> str:
    """Label / track / value rows. `items` are (label, fraction 0..1, value text)."""
    if not items:
        return empty("no data yet")
    top = max((v for _, v, _ in items), default=0) or 1
    out = []
    for label, frac, value in items:
        width = max(0.0, min(1.0, frac / top if top > 1 else frac)) * 100
        hot = " hot" if hot_when_over is not None and frac > hot_when_over else ""
        out.append(f'<div class="bar-row"><span class="k">{esc(label)}</span>'
                   f'<span class="track"><span class="fill{hot}" '
                   f'style="display:block;width:{width:.1f}%"></span></span>'
                   f'<span class="v">{value}</span></div>')
    return f'<div class="bars">{"".join(out)}</div>'


def split_bar(parts: list[tuple[str, int, str]]) -> str:
    """A single proportional bar: (label, count, colour)."""
    total = sum(c for _, c, _ in parts) or 1
    segs = "".join(f'<i style="width:{100 * c / total:.2f}%;background:{col}"></i>'
                   for _l, c, col in parts)
    legend = "".join(f'<span><em style="background:{col}"></em>{esc(l)} '
                     f'<b>{c:,}</b></span>' for l, c, col in parts)
    return f'<div class="split">{segs}</div><div class="legend">{legend}</div>'


def trace(items: list[dict]) -> str:
    if not items:
        return empty("no trace")
    out = []
    for step in items:
        klass = "attention" if step.get("attention") else ("deny" if step.get("deny") else "")
        stamp = f'<span class="t">{esc(step.get("time", ""))}</span>' if step.get("time") else ""
        out.append(f'<li class="{klass}"><b>{esc(step.get("kind", ""))}</b> '
                   f'{esc(step.get("detail", ""))}{stamp}</li>')
    return f'<ul class="trace">{"".join(out)}</ul>'


def doc(text_html: str) -> str:
    return f'<div class="doc">{text_html}</div>'
