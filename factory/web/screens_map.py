"""The Map screen: the factory's machine, drawn once, clickable.

The layout is data (`mapdata`): four columns in the order a run meets them, a
band underneath for the rules that are in force the whole time. Nothing is
measured at render time and nothing is dragged, so the picture is the same
bytes for the same model — which is what makes it safe to link to.

Two ways to read a node, and one rendering of it:

- with the script, a click clones the node's server-rendered panel into a
  dialog and puts `?node=` in the address;
- without it, the click is a plain link and the server renders the same panel
  under the map.

Search and the kind filter are URL state, like every other filter in this
console: they dim nodes rather than removing them, so the picture never
reflows while you are reading it.
"""
from __future__ import annotations

from urllib.parse import quote_plus

from . import mapdata
from .components import a, esc, head, panel, toolbar
from .fmt import count

# ── geometry ───────────────────────────────────────────────────────────
PAD = 16
NODE_W = 200
NODE_H = 64
COL_STEP = 224
ROW_STEP = 84
TOP = 56
BAND_GAP = 44

KIND_LABEL = {"gate": "Gates", "lane": "Work", "control": "Controls",
              "proof": "Proof", "state": "Endings"}


def _x(col_index: int) -> int:
    return PAD + col_index * COL_STEP


def _y(row: int) -> int:
    return TOP + row * ROW_STEP


def _wrap(text: str, room: int = 24) -> list[str]:
    """Split a node label into at most two lines, on a word boundary."""
    if len(text) <= room:
        return [text]
    words, lines, line = text.split(), [], ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if len(candidate) <= room:
            line = candidate
        else:
            lines.append(line)
            line = word
    lines.append(line)
    return lines[:2]


def _link(node_id: str, kind: str = "", query: str = "", live: bool = True) -> str:
    parts = [f"node={quote_plus(node_id)}"]
    if kind:
        parts.append(f"kind={quote_plus(kind)}")
    if query:
        parts.append(f"q={quote_plus(query)}")
    if not live:
        parts.append("live=0")
    return "/map?" + "&".join(parts)


def _matches(node: dict, kind: str, query: str) -> bool:
    if kind and node["kind"] != kind:
        return False
    if query and query not in mapdata.search_text(node):
        return False
    return True


def _segments(active: str, query: str, live: bool = True) -> str:
    def href(value: str) -> str:
        parts = []
        if value:
            parts.append(f"kind={value}")
        if query:
            parts.append("q=" + quote_plus(query))
        if not live:
            parts.append("live=0")
        return "/map" + ("?" + "&".join(parts) if parts else "")

    out = []
    for key, target in [("", href(""))] + [(k, href(k)) for k in KIND_LABEL]:
        label = "All" if not key else KIND_LABEL[key]
        current = ' aria-current="true"' if key == active else ""
        out.append(f'<a href="{esc(target)}"{current}>{esc(label)}</a>')
    return f'<div class="seg">{"".join(out)}</div>'


def _search(query: str, kind: str, live: bool = True) -> str:
    hidden = f'<input type="hidden" name="kind" value="{esc(kind)}">' if kind else ""
    if not live:
        hidden += '<input type="hidden" name="live" value="0">'
    clear = ""
    if query:
        target = esc(f"/map?kind={kind}" if kind else "/map")
        clear = f'<a class="btn ghost" href="{target}">Clear</a>'
    return ('<form method="get" action="/map" class="row grow">'
            + hidden
            + '<input type="search" name="q" class="grow" aria-label="Search the map" '
            + f'value="{esc(query)}" placeholder="Search the machine — a gate, a word, a file…">'
            + '<button class="btn" type="submit">Search</button>'
            + clear
            + "</form>")


def _route(ax: int, ay: int, bx: int, by: int, edge_kind: str) -> tuple[str, list[tuple[int, int]]]:
    """The one place an edge becomes a line.

    Returns the path and the polyline it draws, so a test can check that no route
    crosses a node that is not its own — the property a hand-placed diagram
    usually loses and then keeps forever.
    """
    cy_a, cy_b = ay + NODE_H // 2, by + NODE_H // 2
    if ax == bx and by > ay:                                  # down a column
        return (f"M{ax + NODE_W // 2},{ay + NODE_H} V{by}",
                [(ax + NODE_W // 2, ay + NODE_H), (ax + NODE_W // 2, by)])
    if ax == bx:                                              # loop back up
        mid = ax - 18
        return (f"M{ax},{cy_a} H{mid} V{cy_b} H{bx + NODE_W}",
                [(ax, cy_a), (mid, cy_a), (mid, cy_b), (bx + NODE_W, cy_b)])
    if by == ay:                                              # straight across
        return f"M{ax + NODE_W},{cy_a} H{bx}", [(ax + NODE_W, cy_a), (bx, cy_b)]
    exit_x = ax + NODE_W + (12 if edge_kind == "step" else 22)  # elbow across
    return (f"M{ax + NODE_W},{cy_a} H{exit_x} V{cy_b} H{bx}",
            [(ax + NODE_W, cy_a), (exit_x, cy_a), (exit_x, cy_b), (bx, cy_b)])


def _positions() -> dict[str, tuple[int, int]]:
    """Where every node sits, for the renderer and for the geometry test."""
    cols = {c[0]: i for i, c in enumerate(mapdata.COLUMNS)}
    pos = {n["id"]: (_x(cols[n["col"]]), _y(n["row"])) for n in mapdata.NODES if n["col"]}
    tallest = max(mapdata.ROWS.values())
    band_y = _y(tallest) - ROW_STEP + NODE_H + BAND_GAP
    for i, node_id in enumerate(mapdata.BAND):
        pos[node_id] = (PAD + i * (NODE_W + 16), band_y)
    return pos


def _counts(node_id: str, st: dict, live: bool) -> tuple[str, str]:
    """The two marks a node can carry, or nothing.

    `reached` is quiet and sits at the foot of the box; a stop count is amber and
    sits at the head, where the dot that says "this step can stop a run" would
    otherwise be — a number of runs that actually did is the stronger statement.
    """
    if not live or not st.get("available"):
        return "", ""
    reading = st["nodes"].get(node_id) or {}
    reached = reading.get("reached")
    stopped = reading.get("stopped") or 0
    stat = ("" if reached is None else
            f'<text class="nstat" x="{NODE_W - 14}" y="{NODE_H - 6}" '
            f'text-anchor="end">{reached}</text>')
    why = ", ".join(reading.get("why") or ()).lower()
    stop = (f'<text class="nstop" x="{NODE_W - 14}" y="17" text-anchor="end">'
            f'<title>{stopped} run{"s" if stopped != 1 else ""} stopped here'
            f'{": " + esc(why) if why else ""}</title>{stopped}</text>') if stopped else ""
    return stat, stop


def _svg(dim: set[str], selected: str, kind: str, query: str,
         st: dict | None = None, live: bool = True) -> str:
    cols = {c[0]: i for i, c in enumerate(mapdata.COLUMNS)}
    pos = _positions()
    band_y = pos[mapdata.BAND[0]][1]

    band_w = len(mapdata.BAND) * NODE_W + (len(mapdata.BAND) - 1) * 16
    width = max(PAD * 2 + (len(mapdata.COLUMNS) - 1) * COL_STEP + NODE_W, PAD * 2 + band_w)
    height = band_y + NODE_H + PAD

    out = [f'<svg class="map" viewBox="0 0 {width} {height}" width="{width}" '
           f'height="{height}" role="img" aria-label="The factory, from ticket to merge">',
           '<defs><marker id="map-ar" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
           'markerHeight="7" orient="auto"><path d="M0 0 L8 4 L0 8 z" class="arrow"/>'
           "</marker></defs>"]

    for name, title, note in mapdata.COLUMNS:
        x = _x(cols[name])
        out.append(f'<text class="colt" x="{x}" y="22">{esc(title)}</text>'
                   f'<text class="coln" x="{x}" y="40">{esc(note)}</text>')
    out.append(f'<text class="colt" x="{PAD}" y="{band_y - 22}">'
               f'{esc(mapdata.BAND_TITLE)}</text>'
               f'<text class="coln" x="{PAD}" y="{band_y - 6}">'
               f'{esc(mapdata.BAND_NOTE)}</text>')

    for start, end, edge_kind, label in mapdata.EDGES:
        (ax, ay), (bx, by) = pos[start], pos[end]
        d, _points = _route(ax, ay, bx, by, edge_kind)
        out.append(f'<path class="edge e-{edge_kind}" d="{d}" '
                   f'marker-end="url(#map-ar)"><title>{esc(label or "next step")}'
                   "</title></path>")

    for node in mapdata.NODES:
        x, y = pos[node["id"]]
        lines = _wrap(node["label"])
        tone = ""
        if node["id"] == "done":
            tone = " is-ok"
        elif node["id"] == "help":
            tone = " is-warn"
        classes = (f"node k-{node['kind']}{tone}"
                   + (" is-dim" if node["id"] in dim else "")
                   + (" is-current" if node["id"] == selected else ""))
        label_y = 40 if len(lines) == 1 else 33
        text = "".join(f'<text class="nlab" x="16" y="{label_y + i * 14}">{esc(line)}</text>'
                       for i, line in enumerate(lines))
        gate = (f'<text class="ngate" x="16" y="18">{esc(node["gate"])}</text>'
                if node["gate"] else "")
        stat, stop = _counts(node["id"], st or {}, live)
        marker = ('<circle class="stopmark" cx="188" cy="10" r="3.5"><title>'
                  "this step can stop the run</title></circle>"
                  if node["kind"] == "gate" and not stop else "")
        numbers = f'<g class="nums">{stat}{stop}</g>' if (stat or stop) else ""
        out.append(
            f'<a href="{esc(_link(node["id"], kind, query, live))}" class="{classes}" '
            f'data-id="{esc(node["id"])}" data-kind="{esc(node["kind"])}" '
            f'data-search="{esc(mapdata.search_text(node))}" '
            f'aria-label="{esc(node["label"])} — '
            f'{esc(node["gate"] or mapdata.KINDS[node["kind"]])}">'
            f'<g transform="translate({x},{y})">'
            f'<rect class="box" width="{NODE_W}" height="{NODE_H}" rx="10"/>'
            f'<rect class="bar" width="3" height="{NODE_H - 16}" rx="1.5" x="0" y="8"/>'
            f"{gate}{text}{marker}{numbers}</g></a>")

    out.append("</svg>")
    return "".join(out)


def _detours(node_id: str) -> str:
    """Every edge that is not the step forward, said in words on the node it
    touches. The legend used to spell these out under the drawing; a sentence
    belongs where the node is, not in a footnote you have to match up."""
    lines = []
    for start, end, edge_kind, label in mapdata.EDGES:
        if edge_kind == "step" or node_id not in (start, end):
            continue
        other = mapdata.by_id()[end if node_id == start else start]["label"]
        way = "back from" if node_id == end else "on to"
        lines.append(f"{way} {esc(other)}: {esc(label)}")
    return "<br>".join(lines)


def _state_row(node_id: str, st: dict, live: bool) -> tuple[str, str] | None:
    """What the evidence says about this node on this request — or why it says
    nothing, which is the more useful sentence when a step is not observable."""
    if not live:
        return None
    if not st.get("available"):
        return ("Right now", "No runs on disk yet, so there is nothing to count here.")
    reading = st["nodes"].get(node_id) or {}
    reached = reading.get("reached")
    if reached is None:
        blind = (mapdata.by_id()[node_id].get("blind")
                 or "This console does not read a count for this step.")
        return ("Right now", esc(blind))
    bits = [f"{count(reached)} of {count(st['runs'])} runs reached it"]
    stopped = reading.get("stopped") or 0
    if stopped:
        why = ", ".join(reading.get("why") or ())
        bits.append(f"{count(stopped)} stopped here"
                    + (f" \u2014 {esc(why.lower())}" if why else ""))
    elif not stopped:
        bits.append("no run has stopped here")
    return ("Right now", "; ".join(bits) + ".")


def _panel_for(node: dict, shown: bool, st: dict | None = None,
               live: bool = True) -> str:
    """One node's reading. Rendered once, used by the dialog and by the
    no-script path — the two cannot disagree because there is only one copy."""
    rows: list[tuple[str, str]] = []
    now = _state_row(node["id"], st or {}, live)
    if now:
        rows.append(now)
    rows += [
        ("When it runs", esc(node["when"])),
        ("What it does", esc(node["what"])),
        ("What it writes", esc(node["writes"])),
        ("Stops the run when", esc(node["stops"])),
    ]
    detour = _detours(node["id"])
    if detour:
        rows.append(("Detours", detour))
    rows += [
        ("The contract", f'<code>{esc(node["contract"])}</code>'),
        ("Where to read it", a(f'/{node["screen"]}', f'{esc(node["screen"].title())} \u2192')),
    ]
    pairs = "".join(f'<div class="mrow"><span class="mk">{esc(k)}</span>'
                    f'<span class="mv">{v}</span></div>' for k, v in rows)
    hidden = "" if shown else " hidden"
    return (f'<article class="map-panel" data-panel="{esc(node["id"])}" '
            f'id="panel-{esc(node["id"])}"{hidden}>'
            f'<h3>{esc(node["label"])}'
            + (f' <span class="tag plain">{esc(node["gate"])}</span>' if node["gate"] else "")
            + f'</h3><p class="map-kind">{esc(mapdata.KINDS[node["kind"]])}</p>'
            + pairs + "</article>")


def _live_line(st: dict, live: bool, kind: str, query: str) -> str:
    """One line above the drawing: how many runs the numbers describe, and a way
    to read the picture without them."""
    keep = "&".join(p for p in (f"kind={quote_plus(kind)}" if kind else "",
                                f"q={quote_plus(query)}" if query else "") if p)
    toggle = (f'/map?{keep}&live={1 if not live else 0}' if keep
              else f'/map?live={1 if not live else 0}')
    word = "Hide the numbers" if live else "Show the numbers"
    if not live:
        said = "Numbers hidden \u2014 the machine as a description."
    elif not st.get("available"):
        said = "No runs on disk yet, so nothing here has a number."
    else:
        said = (f"{count(st['runs'])} runs on disk \u00b7 {count(st['done'])} agent-done "
                f"\u00b7 {count(st['stopped'])} stopped somewhere")
        if st["unreadable"]:
            said += (f" \u00b7 {count(len(st['unreadable']))} could not be read, so the "
                     f"counts are a floor, not a total")
    return (f'<div class="map-live" data-live="{1 if live else 0}" role="status">'
            f"<span>{said}</span><a class=\"quiet\" href=\"{toggle}\">{word}</a></div>")


def map_screen(root: str = ".", node: str = "", kind: str = "", query: str = "",
               live: bool = True, st: dict | None = None) -> str:
    kind = kind if kind in KIND_LABEL else ""
    query = (query or "").strip().lower()
    selected = node if node in mapdata.by_id() else ""
    dim = {n["id"] for n in mapdata.NODES if not _matches(n, kind, query)}
    if st is None:
        st = mapdata.state(root) if live else {"available": False, "runs": 0, "done": 0,
                                               "stopped": 0, "unreadable": [], "nodes": {}}

    pill = ""
    if kind or query:
        why = " and ".join(filter(None, [KIND_LABEL.get(kind, "").lower(),
                                         f"matching \u201c{query}\u201d" if query else ""]))
        pill = (f'<div class="mappill" role="status">Showing {esc(why)} \u2014 '
                f"{count(len(dim))} dimmed. <a href=\"/map\">Show all</a></div>")

    panels = "".join(_panel_for(n, shown=(n["id"] == selected), st=st, live=live)
                     for n in mapdata.NODES)
    detail = (
        '<section class="panel map-detail" id="map-detail"'
        + ("" if selected else " hidden") + ">"
        "<header><b>One node</b><span class=\"spacer\"></span>"
        f'<span class="meta">{esc(selected)}</span></header>'
        f'<div class="body map-panels" id="map-panels" data-open="{esc(selected)}">'
        + panels + "</div></section>")

    body = [
        head("Map",
             "The machine, in the order a run meets it: seven gates, three endings, and "
             "four rules that are in force the whole time. Open a node for what it checks, "
             "what it writes and what stops there.",
             crumb="Observe / Map",
             action=a("/gates", "The gate contract", cls="btn")),
        toolbar(_search(query, kind, live), _segments(kind, query, live)),
        pill,
        '<section class="panel map-card">'
        + _live_line(st, live, kind, query)
        + '<div class="body map-scroll">'
        + _svg(dim, selected, kind, query, st, live) + "</div>"
        '<div class="foot map-legend">'
        '<span><i class="lg k-gate"></i>gate</span>'
        '<span><i class="lg k-lane"></i>work</span>'
        '<span><i class="lg k-control"></i>control</span>'
        '<span><i class="lg k-proof"></i>proof</span>'
        '<span><i class="lg k-state"></i>ending</span>'
        "<span>dot: the step can stop a run</span>"
        "<span>dashed: a detour, not the step forward</span>"
        + ('<span class="nstat-key">number: runs that reached it</span>'
           '<span class="nstop-key">amber: runs that stopped there</span>' if live else "")
        + "</div></section>",
        detail,
        '<dialog class="map-dialog" id="map-dialog" aria-label="One node"></dialog>',
        panel("What this picture is not",
              "<p>It is not a dashboard. The numbers on it are two facts the runner already "
              "writes \u2014 how many runs reached a step, and how many stopped at one "
              "\u2014 read on the request that rendered the page, with no estimate and no "
              "history. Nothing here is averaged, projected or inferred; a step the console "
              "cannot see says so in its panel instead of drawing a zero.</p>"
              "<p>The overview is still where you go to find out what is stuck and what to "
              "do about it. This tells you what the machine is, and how far work has got "
              "through it.</p>"
              "<p>Every node's rule lives in <code>factory/gates/quality-gate.md</code>, and "
              "the prose walk-through is <code>docs/factory/pipeline.md</code>. When they "
              "change, this page changes with them: the model is a Python file, not a "
              "drawing.</p>",
              foot=f"{count(len(mapdata.NODES))} nodes \u00b7 {count(len(mapdata.EDGES))} routes"),
    ]
    return "".join(body)
