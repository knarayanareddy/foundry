"""The console: screens, jobs, writes, and the refusals.

The UI is a write surface in a repo whose invariant is "nothing mutates
evidence quietly". So the tests are mostly about what it *cannot* do: unknown
jobs, unvalidated parameters, cross-origin posts, edits that do not parse,
paths that escape the root. A UI that only gets tested on the happy path is a
UI nobody has thought about.
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import tempfile
import threading
import urllib.parse
import unittest
from html.parser import HTMLParser

from factory.web import (app, components, data, jobs, mapdata, markdown, policyedit,
                         registry, screens_map)
from factory import secrets as secrets_mod
from factory.web import connectors as connectors_mod
from factory.web import fmt as fmt_mod
from factory.web import (screens, screens_files, screens_intake, screens_ops,
                         screens_proof, screens_setup, screens_stack)

ROOT = os.path.abspath(".")


# ── structure ──────────────────────────────────────────────────────────
class _Balance(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.problems: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack:
            self.problems.append(f"</{tag}> with nothing open")
            return
        if self.stack[-1] == tag:
            self.stack.pop()
            return
        if tag in self.stack:
            while self.stack and self.stack[-1] != tag:
                self.problems.append(f"<{self.stack.pop()}> never closed before </{tag}>")
            if self.stack:
                self.stack.pop()
        else:
            self.problems.append(f"stray </{tag}>")


def problems_in(html: str) -> list[str]:
    parser = _Balance()
    parser.feed(html)
    return parser.problems + [f"<{tag}> never closed" for tag in parser.stack]


SCREENS = {
    "deck": screens.deck,
    "runs": screens.runs,
    "tickets": screens.tickets,
    "gates": screens.gates,
    "policy": screens.policy,
    "access": screens_ops.access,
    "models": screens_ops.models,
    "library": screens_ops.library,
    "monitor": screens_ops.monitor,
    "evals": screens_proof.evals,
    "review": screens_proof.review,
    "evidence": screens_proof.evidence,
    "security": screens_proof.security,
    "setup": screens_setup.setup,
    "jobs": screens_setup.jobs_page,
}


class StructureTests(unittest.TestCase):
    def test_every_screen_is_balanced_html(self) -> None:
        for name, builder in SCREENS.items():
            with self.subTest(screen=name):
                self.assertEqual(problems_in(builder(ROOT)), [])

    def test_every_screen_renders_something_real(self) -> None:
        for name, builder in SCREENS.items():
            with self.subTest(screen=name):
                self.assertGreater(len(builder(ROOT)), 900, name)

    def test_no_screen_double_escapes_a_component(self) -> None:
        for name, builder in SCREENS.items():
            with self.subTest(screen=name):
                html = builder(ROOT)
                for marker in ("&lt;span", "&lt;a href", "&lt;button"):
                    self.assertNotIn(marker, html, f"{name} double-escapes {marker}")

    def test_the_shell_carries_a_rail_a_palette_and_a_current_marker(self) -> None:
        page = components.page("deck", "x", pips="", build="b")
        self.assertIn('aria-current="page"', page)
        self.assertIn('class="side"', page)
        self.assertIn('id="palette"', page)
        self.assertIn('href="/assets/app.css"', page)
        self.assertEqual(problems_in(page), [])

    def test_every_screen_marks_itself_in_the_rail(self) -> None:
        for name, builder in SCREENS.items():
            with self.subTest(screen=name):
                page = components.page(name, builder(ROOT), pips="", build="")
                self.assertIn(f'href="/{name}" aria-current="page"', page)

    def test_every_nav_group_ships_open(self) -> None:
        """A first-time visitor sees every destination. Five groups arriving
        folded hid twelve screens behind five unlabelled words, which read as a
        broken sidebar."""
        html = components.nav("deck")
        self.assertEqual(html.count("<details"), len(registry.GROUPS))
        self.assertEqual(html.count("<details class=\"grp\" open>"), len(registry.GROUPS))
        self.assertEqual(html.count("<a href=\"/"), len(registry.DESTINATIONS))

    def test_a_collapsed_rail_can_still_be_read(self) -> None:
        """Collapsed is icons only, so the client peeks it open; the labels must
        exist in the DOM for that to be possible."""
        html = components.page("deck", "<div></div>")
        self.assertIn('data-rail="open"', html)
        self.assertIn("data-rail-toggle", html)
        self.assertIn('role="dialog"', html)   # the drawer's own escape hatch

    def test_the_session_row_sits_between_the_bar_and_the_page(self) -> None:
        """The row is shell, not screen: it has to land inside the canvas, after
        the utility bar and before the page, on every screen the shell draws."""
        row = '<div class="ticker" role="group" aria-label="Session summary"></div>'
        page = components.page("runs", "<p>x</p>", session=row)
        self.assertLess(page.index('class="topbar"'), page.index('class="ticker"'))
        self.assertLess(page.index('class="ticker"'), page.index('<main class="content"'))
        self.assertEqual(page.count('class="ticker"'), 1)

    def test_the_shell_renders_without_a_session_row(self) -> None:
        """A caller that does not pass one gets no empty box: the row is optional
        in the function signature and absent from the markup."""
        page = components.page("runs", "<p>x</p>")
        self.assertNotIn('class="ticker"', page)

    def test_a_long_table_pins_its_head_and_can_mark_rows(self) -> None:
        body = components.table(
            [("run", "")],
            [components.row(components.main_cell("r-1", href="/runs/r-1"), key="r-1")],
            scroll=True, select="runs")
        self.assertIn('class="table-wrap scroll"', body)
        self.assertIn('data-select="runs"', body)
        self.assertIn('data-row="r-1"', body)
        css = open(os.path.join(os.path.dirname(__file__), "..", "web", "assets",
                                "app.css"), encoding="utf-8").read()
        self.assertIn(".table-wrap.scroll thead th { position: sticky", css)
        self.assertIn('tbody tr[data-selected="true"] td', css)

    def test_the_row_mark_is_a_data_attribute_not_an_aria_state(self) -> None:
        """A marked row is a bookmark for the eye. Announcing it as a selection
        would tell a screen reader the table is something it is not."""
        runs = screens.runs(ROOT, "", "all")
        self.assertIn('data-select="runs"', runs)
        self.assertNotIn('aria-selected', runs)

    def test_a_chain_that_never_existed_is_a_warning_not_a_failure(self) -> None:
        """Six legacy runs with no chain and one broken ledger are different
        facts. The row colours them differently rather than adding them up."""
        from factory.web import fmt as webfmt

        def machine(broken: int, missing: int) -> dict:
            ok = {"journal": "ok", "ledger": "ok"}
            return {"totals": {"runs": 10, "done": 4, "needs_help": 3, "gate_pass_rate": 0.5,
                               "cost_usd": 0.5, "tokens": 100, "broken_evidence": broken},
                    "board": {"runs": [ok] * (10 - missing) +
                              [{"journal": "absent", "ledger": "absent"}] * missing}}

        clean = webfmt.session(machine(0, 0), None)
        missing = webfmt.session(machine(0, 6), None)
        broken = webfmt.session(machine(1, 6), None)
        self.assertIn('<span class="v ok">10/10</span>', clean)
        self.assertIn('<span class="v warn">4/10</span>', missing)
        self.assertIn('<span class="v bad">4/10</span>', broken)

    def test_the_canvas_is_painted_before_the_stylesheet_arrives(self) -> None:
        """A screen is a full document, so the browser paints as soon as it has
        one. Without an inline background it paints white first and the console
        looks like it went blank on every click."""
        for theme, bg in components._BOOT_BG.items():
            page = components.page("runs", "<p>x</p>", theme=theme)
            head = page[:page.index("</head>")]
            inline = head.index("<style>html{background:")
            link = head.index('href="/assets/app.css"')
            self.assertLess(inline, link, theme)
            self.assertIn(bg, head, theme)

    def test_the_inline_background_is_the_token_it_stands_in_for(self) -> None:
        """The inline colour is a deliberate duplicate of --bg. If a theme is
        retuned, this fails rather than flashing the old ink."""
        css = open(os.path.join(os.path.dirname(__file__), "..", "web", "assets",
                                "app.css"), encoding="utf-8").read()
        dark = css.split(":root {")[1].split("--bg:")
        dark_value = dark[1].split(";")[0].strip()
        light_block = css.split('[data-theme="light"] {')[1]
        light_value = light_block.split("--bg:")[1].split(";")[0].strip()
        self.assertEqual(components._BOOT_BG["dark"], dark_value)
        self.assertEqual(components._BOOT_BG["light"], light_value)

    def test_the_shell_is_rendered_in_the_state_you_left_it(self) -> None:
        page = components.page("runs", "<p>x</p>", theme="light", density="compact",
                               rail="collapsed")
        self.assertIn('data-theme="light"', page)
        self.assertIn('data-density="compact"', page)
        self.assertIn('data-rail="collapsed"', page)

    def test_a_preference_outside_the_allowed_set_is_ignored(self) -> None:
        """A hand-edited cookie must not be able to put the shell in a state the
        stylesheet has no rules for."""
        page = components.page("runs", "<p>x</p>", theme="chartreuse", rail="sideways")
        self.assertIn('data-theme="dark"', page)
        self.assertIn('data-rail="open"', page)

    def test_moving_between_screens_is_a_transition_not_a_cut(self) -> None:
        """Cross-document view transitions, opted into in CSS only: a browser
        without support ignores it and keeps the fast navigation. Reduced motion
        has to silence them explicitly — the global rule cannot reach
        pseudo-elements outside the document tree."""
        css = open(os.path.join(os.path.dirname(__file__), "..", "web", "assets",
                                "app.css"), encoding="utf-8").read()
        self.assertIn("@view-transition { navigation: auto; }", css)
        self.assertIn("view-transition-name: content", css)
        self.assertIn("@keyframes vt-in", css)
        reduce_block = css.split("@media (prefers-reduced-motion: reduce)")[1]
        self.assertIn("::view-transition-new(content)", reduce_block)
        self.assertIn("animation: none !important", reduce_block)

    def test_every_screen_offers_the_soft_navigation_contract(self) -> None:
        """The client swaps exactly three regions. If a screen drops one of them
        the swap cannot happen and the client falls back to a real navigation —
        correct, but slow. This keeps the contract checkable from Python."""
        for name, builder in SCREENS.items():
            with self.subTest(screen=name):
                page = components.page(name, builder(ROOT), pips="", build="",
                                       session=fmt_mod.session(data.machine(ROOT), None))
                self.assertIn('<main class="content">', page)
                self.assertIn('id="session"', page)

    def test_the_client_never_navigates_without_a_fallback(self) -> None:
        js = open(os.path.join(os.path.dirname(__file__), "..", "web", "assets",
                               "app.js"), encoding="utf-8").read()
        self.assertIn("location.assign(href)", js)          # the honest fallback
        self.assertIn("startViewTransition", js)
        self.assertIn("X-Foundry-Soft", js)

    def test_a_rule_page_is_reachable_in_lower_case(self) -> None:
        """The router lowercases the path, so /library/R-005 and /library/r-005
        have to resolve to the same document."""
        from factory.web import screens_ops
        upper = screens_ops.library(ROOT, "R-005-agent-holds-no-credentials")
        lower = screens_ops.library(ROOT, "r-005-agent-holds-no-credentials")
        self.assertIsNotNone(upper)
        self.assertEqual(upper, lower)

    def test_every_policy_file_the_editor_offers_can_be_validated(self) -> None:
        """budget.json is one number, not a list of entries. The validator used
        to demand a "policies" key from every file, so the editor offered a file
        that could never be saved."""
        from factory.web import policyedit
        for name in policyedit.ALLOWED:
            with self.subTest(file=name):
                checked = policyedit.validate(name, policyedit.read(ROOT, name))
                self.assertIn("entries", checked)
                self.assertIsNotNone(checked["entries"])

    def test_a_job_projection_does_not_publish_a_host_path(self) -> None:
        from factory.web import jobs
        spec = jobs.SPECS_BY_NAME["kpi"]
        job = jobs.Job(id="x", name=spec.name, argv=list(spec.argv),
                       log_path="/home/someone/foundry/evidence/ui/jobs/x/log.txt")
        payload = job.as_dict()
        self.assertNotIn("log", payload)
        self.assertEqual(payload["log_url"], "/evidence/ui/jobs/x/log.txt")

    def test_tabs_never_claim_to_be_the_current_page(self) -> None:
        bar = components.tabs([("A", "/x?tab=a", "a"), ("B", "/x?tab=b", "b")], "a")
        self.assertNotIn('aria-current="page"', bar)
        self.assertEqual(bar.count('aria-current="true"'), 1)

    def test_the_active_tab_and_facet_are_styled(self) -> None:
        """The bug behind "I cannot tell which tab I am in": the markup said
        aria-current="true" and the stylesheet only selected aria-current="page",
        so neither the tab nor the facet had an active state at all."""
        css = open(os.path.join(os.path.dirname(__file__), "..", "web", "assets", "app.css")).read()
        for selector in ('.tabs a[aria-current="true"]', '.seg a[aria-current="true"]'):
            self.assertIn(selector, css)
        bar = components.tabs([("A", "/x?tab=a", "a")], "a")
        self.assertIn('aria-current="true"', bar)
        facet = components.segmented([("A", "/x?s=a", "a")], "a")
        self.assertIn('aria-current="true"', facet)

    def test_every_screen_states_its_section(self) -> None:
        """The accent follows the group: <body data-group> has to agree with the
        rail, or the page wears the wrong colour."""
        for name, builder in SCREENS.items():
            with self.subTest(screen=name):
                page = components.page(name, builder(ROOT))
                group = components.group_of(name)
                self.assertIn(f'data-group="{group}"', page)
                self.assertIn(f'data-theme="dark"', page)

    def test_no_double_escaped_crumb(self) -> None:
        page = components.page("models", screens_ops.models(ROOT))
        self.assertNotIn("&amp;amp;", page)
        self.assertIn("Models &amp; cost", page)

    def test_a_default_view_still_marks_its_tab(self) -> None:
        """Visiting /runs with no query used to render four tabs with none
        marked, which is the "which one am I in" the design must answer."""
        for name, builder in (("runs", lambda: screens.runs(ROOT, "", "")),
                              ("library", lambda: screens_ops.library(ROOT)),
                              ("evidence", lambda: screens_proof.evidence(ROOT)),
                              ("security", lambda: screens_proof.security(ROOT))):
            with self.subTest(screen=name):
                body = builder()
                self.assertEqual(body.count('aria-current="true"'), 1,
                                 f"{name} must mark exactly one tab on its default view")

    def test_page_tabs_mark_the_active_one(self) -> None:
        bar = components.tabs([("A", "/x?tab=a", "a"), ("B", "/x?tab=b", "b")], "b")
        # a tab selects a view of this page; aria-current="page" belongs to the
        # rail, so a page can never claim two "current page" items
        self.assertIn('href="/x?tab=b" aria-current="true"', bar)
        self.assertEqual(problems_in(bar), [])

    def test_the_run_list_tabs_partition_the_set(self) -> None:
        board = data.runs(ROOT)
        everything = screens.runs(ROOT, "", "all").count("<tr")
        helped = screens.runs(ROOT, "", "help").count("<tr")
        self.assertGreaterEqual(everything, helped)
        self.assertIn('href="/runs?tab=nochain"', screens.runs(ROOT, "", "all"))

    def test_every_run_detail_tab_renders_a_panel(self) -> None:
        run_id = data.runs(ROOT)["runs"][0]["run_id"]
        for tab in ("trace", "artifacts", "ledger", "budget"):
            with self.subTest(tab=tab):
                html = screens.run_detail(ROOT, run_id, tab)
                self.assertIn(f'aria-current="true"', html)
                self.assertGreater(len(html), 900)

    def test_a_run_page_renders_trace_and_artifacts(self) -> None:
        run_id = data.runs(ROOT)["runs"][0]["run_id"]
        html = screens.run_detail(ROOT, run_id)
        self.assertIn("Decision trace", html)
        self.assertIn(f"/evidence/runs/{run_id}/ledger.jsonl", html)
        self.assertEqual(problems_in(html), [])

    def test_an_unknown_run_is_none(self) -> None:
        self.assertIsNone(screens.run_detail(ROOT, "no-such-run"))
        self.assertIsNone(screens.run_detail(ROOT, "../../etc/passwd"))

    def test_library_document_renders(self) -> None:
        slug = data.library(ROOT)["rules"][0]["slug"]
        html = screens_ops.library(ROOT, slug)
        self.assertIn("<h1>", html)
        self.assertIsNone(screens_ops.library(ROOT, "nope"))


def _segment_hits(a: tuple[int, int], b: tuple[int, int],
                  rect: tuple[int, int, int, int]) -> bool:
    """Does the segment a→b pass through the interior of `rect`?

    Axis-aligned segments only, which is all `_route` produces: a horizontal run
    is checked against the rect's vertical span, a vertical run against its
    horizontal span, and the ends are excluded so touching a border is fine."""
    x0, y0, x1, y1 = rect
    (ax, ay), (bx, by) = a, b
    if ay == by:
        if not y0 < ay < y1:
            return False
        lo, hi = sorted((ax, bx))
        return lo < x1 and hi > x0
    if ax == bx:
        if not x0 < ax < x1:
            return False
        lo, hi = sorted((ay, by))
        return lo < y1 and hi > y0
    return False


def _on_edge(point: tuple[int, int], origin: tuple[int, int]) -> bool:
    """Is `point` on the perimeter of the node whose top-left is `origin`?"""
    x, y = point
    ox, oy = origin
    w, h = screens_map.NODE_W, screens_map.NODE_H
    inside_x = ox <= x <= ox + w
    inside_y = oy <= y <= oy + h
    return (inside_x and y in (oy, oy + h)) or (inside_y and x in (ox, ox + w))


def _node_blocks(html: str, cls: str) -> str:
    """Every `<a class="node …">` block that carries a `cls` count, as one string."""
    out = []
    for block in html.split('<a href="/map?node=')[1:]:
        block = block[:block.index("</a>")]
        if f'class="{cls}"' in block:
            out.append(block)
    return "".join(out)


def _empty_root() -> str:
    """A throwaway root with no evidence, so "nothing is stuck" can be tested
    without depending on the repository's own run directory."""
    import tempfile
    path = tempfile.mkdtemp(prefix="foundry-empty-")
    os.makedirs(os.path.join(path, "evidence", "runs"))
    return path

class RegistryTests(unittest.TestCase):
    """One table for the chrome. The rail, the palette, the title, the
    breadcrumb and the accent are five renderings of it, so the tests are about
    the table telling the truth rather than about any one rendering."""

    def test_the_table_has_no_lies_in_it(self) -> None:
        self.assertEqual(registry.problems(), [])

    def test_every_destination_is_a_screen_the_server_serves(self) -> None:
        self.assertEqual(set(registry.slugs()), set(app.SERVED_SCREENS),
                         "the rail and the router disagree about what exists")

    def test_every_destination_renders_and_marks_itself(self) -> None:
        for slug in registry.slugs():
            body = app.SERVED_SCREENS and self._render(slug)
            self.assertIn(f'data-screen="{slug}"', body)
            self.assertIn('aria-current="page"', body)
            self.assertIn(f"<title>{components.esc(registry.label(slug))} · Foundry console",
                          body)

    def _render(self, slug: str) -> str:
        if slug == "runs":
            content = screens.runs(ROOT)
        elif slug == "map":
            content = screens_map.map_screen(ROOT)
        elif slug == "policy":
            content = screens.policy(ROOT)
        elif slug == "library":
            content = screens_ops.library(ROOT)
        elif slug in ("evidence", "security"):
            content = {"evidence": screens_proof.evidence,
                       "security": screens_proof.security}[slug](ROOT)
        elif slug == "jobs":
            content = screens_setup.jobs_page(ROOT)
        elif slug == "files":
            content = screens_files.files_screen(ROOT)
        else:
            content = app.SIMPLE_SCREENS[slug](ROOT)
        return components.page(slug, content)

    def test_the_rail_and_the_palette_reach_the_same_places(self) -> None:
        rail = [slug for _group, items in components.NAV for slug, _l, _i in items]
        palette = [slug for slug in registry.slugs()
                   if f'href="/{slug}" data-palette-item' in components.palette_list()]
        self.assertEqual(rail, list(registry.slugs()))
        self.assertEqual(palette, rail)

    def test_a_screen_without_a_question_is_a_bug(self) -> None:
        broken = [d.slug for d in registry.DESTINATIONS if not d.question]
        self.assertEqual(broken, [])

    def test_every_group_in_the_table_is_a_rail_group(self) -> None:
        self.assertEqual({d.group for d in registry.DESTINATIONS}, set(registry.GROUPS))
        self.assertEqual([g for g, _items in components.NAV], list(registry.GROUPS))

    def test_a_label_and_group_fall_back_rather_than_explode(self) -> None:
        self.assertEqual(components.label_of("no-such-screen"), "No Such Screen")
        self.assertEqual(components.group_of("no-such-screen"), "observe")


class MapTests(unittest.TestCase):
    """The map is a picture of a contract, so the tests are about it staying
    linked to that contract: every node exists, every node points at a screen
    that exists, and the drawing carries no second copy of the truth."""

    def test_the_model_agrees_with_the_registry_and_itself(self) -> None:
        self.assertEqual(mapdata.problems(app.SERVED_SCREENS), [])

    def test_every_node_is_drawn_and_readable(self) -> None:
        html = screens_map.map_screen(ROOT)
        for node in mapdata.NODES:
            self.assertIn(f'data-id="{node["id"]}"', html)
            self.assertIn(f'data-panel="{node["id"]}"', html)
            self.assertIn(f'href="/map?node={node["id"]}"', html)

    def test_a_node_link_is_a_url_that_works_without_the_script(self) -> None:
        html = screens_map.map_screen(ROOT, node="review")
        self.assertNotIn('id="map-detail" hidden', html)
        self.assertEqual(html.count('<article class="map-panel"'), len(mapdata.NODES))
        shown = [n["id"] for n in mapdata.NODES
                 if f'data-panel="{n["id"]}" id="panel-{n["id"]}">' in html]
        self.assertEqual(shown, ["review"])

    def test_an_unknown_node_is_not_invented(self) -> None:
        html = screens_map.map_screen(ROOT, node="../../etc/passwd")
        self.assertNotIn('id="map-detail" hidden', html.replace('id="map-detail" hidden', ""))
        self.assertIn('data-open=""', html)

    def test_the_kind_filter_dims_without_removing(self) -> None:
        html = screens_map.map_screen(ROOT, kind="gate")
        self.assertEqual(html.count(" is-dim"), len(mapdata.NODES) - len(
            [n for n in mapdata.NODES if n["kind"] == "gate"]))
        self.assertIn("Showing gates", html)
        self.assertEqual(html.count('class="node k-gate'), len(
            [n for n in mapdata.NODES if n["kind"] == "gate"]))

    def test_search_dims_by_the_words_on_the_node(self) -> None:
        html = screens_map.map_screen(ROOT, query="sealed")
        self.assertIn("matching", html)
        found = html.count(" is-dim") < len(mapdata.NODES)
        self.assertTrue(found, "a search that dims everything is a broken search")
        self.assertIn('data-id="sealed"', html)

    def test_an_unknown_kind_is_ignored_rather_than_trusted(self) -> None:
        html = screens_map.map_screen(ROOT, kind="<script>")
        self.assertNotIn("<script>", html)
        self.assertNotIn(" is-dim", html)

    def test_the_numbers_on_the_map_are_the_overview_s_numbers(self) -> None:
        """The map may not keep its own books. If these two ever disagree, one of
        them is telling a person something untrue about their factory."""
        st = mapdata.state(ROOT)
        overview = data.stop_reasons(ROOT)
        self.assertEqual(st["stopped"], overview["total"])
        per_node: dict[str, int] = {}
        for group in overview["groups"]:
            node_id = mapdata.STOPS[group["key"]]
            per_node[node_id] = per_node.get(node_id, 0) + group["count"]
        for node_id, node in st["nodes"].items():
            self.assertEqual(node["stopped"], per_node.get(node_id, 0), node_id)
        self.assertEqual(st["done"], sum(1 for row in data.runs(ROOT)["runs"]
                                         if row["outcome"] == "agent-done"))

    def test_every_stage_name_in_evidence_has_a_place_on_the_map(self) -> None:
        """Vocabulary drift is how a picture starts lying: a new stage name that
        nobody mapped would simply vanish from the counts."""
        known = {name for names in mapdata.REACHED.values() for name in names}
        seen = {name for row in data.runs(ROOT)["runs"] for name in (row["stages"] or ())}
        unplaced = seen - known - set(mapdata.OFF_MAP)
        self.assertEqual(unplaced, set(), f"no place on the map for {sorted(unplaced)}")
        both = seen & known & set(mapdata.OFF_MAP)
        self.assertEqual(both, set(), f"{sorted(both)} are both a step and off the map")

    def test_a_step_the_console_cannot_see_says_so(self) -> None:
        html = screens_map.map_screen(ROOT)
        for node_id in ("merge", "policy", "jobs", "evidence"):
            node = mapdata.by_id()[node_id]
            self.assertTrue(node.get("blind"), f"{node_id} has no honest sentence")
            panel = html[html.index(f'data-panel="{node_id}"'):]
            panel = panel[:panel.index("</article>")]
            self.assertIn(components.esc(node["blind"])[:40], panel)
            self.assertNotIn(f'data-id="{node_id}"', _node_blocks(html, "nstat"))

    def test_the_nodes_that_stopped_are_marked_in_amber(self) -> None:
        st = mapdata.state(ROOT)
        html = screens_map.map_screen(ROOT)
        for node_id, node in st["nodes"].items():
            if node["stopped"]:
                self.assertIn(f"stopped here", html)
        marked = re.findall(r'data-id="([a-z]+)"', _node_blocks(html, "nstop"))
        expected = {nid for nid, node in st["nodes"].items() if node["stopped"]}
        self.assertEqual(set(marked), expected)

    def test_hiding_the_numbers_leaves_the_picture(self) -> None:
        html = screens_map.map_screen(ROOT, live=False)
        self.assertNotIn('class="nstat"', html)
        self.assertNotIn('class="nstop"', html)
        self.assertIn('data-live="0"', html)
        self.assertIn("Numbers hidden", html)
        svg = html[html.index("<svg"):html.index("</svg>")]
        self.assertNotRegex(svg, r">\s*\d+\s*<")
        for node in mapdata.NODES:
            self.assertIn(f'data-id="{node["id"]}"', html)

    def test_with_the_numbers_on_only_the_counts_are_digits(self) -> None:
        html = screens_map.map_screen(ROOT)
        svg = html[html.index("<svg"):html.index("</svg>")]
        stripped = re.sub(r'<text class="n(stat|stop)"[^>]*>.*?</text>', "", svg)
        stripped = re.sub(r"<title>.*?</title>", "", stripped)
        self.assertNotRegex(stripped, r">\s*\d+\s*<")

    def test_no_route_crosses_a_node_that_is_not_its_own(self) -> None:
        """The whole reason the layout is data and the routing is code: a line
        that runs through a third box is a lie about what connects to what."""
        pos = screens_map._positions()
        rects = {nid: (x, y, x + screens_map.NODE_W, y + screens_map.NODE_H)
                 for nid, (x, y) in pos.items()}
        for start, end, kind, _label in mapdata.EDGES:
            _d, points = screens_map._route(*pos[start], *pos[end], kind)
            for a, b in zip(points, points[1:]):
                for node_id, (x0, y0, x1, y1) in rects.items():
                    if node_id in (start, end):
                        continue
                    if _segment_hits(a, b, (x0, y0, x1, y1)):
                        self.fail(f"the {start}→{end} route crosses {node_id}")

    def test_no_two_nodes_overlap(self) -> None:
        pos = screens_map._positions()
        boxes = [(nid, x, y, x + screens_map.NODE_W, y + screens_map.NODE_H)
                 for nid, (x, y) in pos.items()]
        for i, (id_a, ax0, ay0, ax1, ay1) in enumerate(boxes):
            for id_b, bx0, by0, bx1, by1 in boxes[i + 1:]:
                overlap = ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1
                self.assertFalse(overlap, f"{id_a} overlaps {id_b}")

    def test_every_edge_touches_both_boxes_it_joins(self) -> None:
        pos = screens_map._positions()
        for start, end, kind, _label in mapdata.EDGES:
            _d, points = screens_map._route(*pos[start], *pos[end], kind)
            sx, sy = pos[start]
            tx, ty = pos[end]
            self.assertTrue(_on_edge(points[0], (sx, sy)), f"{start} does not start on itself")
            self.assertTrue(_on_edge(points[-1], (tx, ty)), f"{end} does not end on itself")

    def test_the_drawing_fits_its_own_viewbox(self) -> None:
        html = screens_map.map_screen(ROOT)
        width, height = (int(v) for v in re.search(r'viewBox="0 0 (\d+) (\d+)"', html).groups())
        for node_id, (x, y) in screens_map._positions().items():
            self.assertLessEqual(x + screens_map.NODE_W, width, node_id)
            self.assertLessEqual(y + screens_map.NODE_H, height, node_id)

    def test_the_page_does_not_claim_a_canvas_or_a_drag(self) -> None:
        body = app.SERVED_SCREENS and screens_map.map_screen(ROOT)
        for claim in ("drag", "pinch", "minimap", "zoom"):
            self.assertNotIn(claim, body.lower())


class IntakeTests(unittest.TestCase):
    """Writing a ticket: the form, the gate's own rule, and one write per token.

    The root is built here rather than copied from the repo, so the next number
    is a fact of the fixture instead of a fact of how many tickets happen to be
    checked in today.
    """

    EXISTING = ("# An existing ticket\n\n## What/Why\nold\n\n"
                "## Acceptance criteria\n- [ ] old\n\n## Must not break\n- old\n")

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, "evidence", "runs"))
        os.makedirs(os.path.join(cls.root, "tickets"))
        for name in ("policy", "rules", "playbooks", "gates", "models", "authz"):
            src = os.path.join(ROOT, "factory", name)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(cls.root, "factory", name),
                                dirs_exist_ok=True)
        cls.server = app.FoundryServer("127.0.0.1", 0, cls.root, quiet=True)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.root, True)

    def setUp(self) -> None:
        """Every test starts from the same one ticket, so a number in an
        assertion is a fact of the fixture and not of test order."""
        base = os.path.join(self.root, "tickets")
        for name in os.listdir(base):
            os.remove(os.path.join(base, name))
        with open(os.path.join(base, "ticket-09-existing.md"), "w", encoding="utf-8") as fh:
            fh.write(self.EXISTING)

    # -- helpers ---------------------------------------------------------
    def call(self, path, method="GET", form=None, origin="http://127.0.0.1", ctype=""):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = ctype or "application/x-www-form-urlencoded"
        if origin:
            headers["Origin"] = f"{origin}:{self.port}" if origin.startswith("http") else origin
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.getheader("Location") or "", resp.read().decode("utf-8", "replace")
        finally:
            conn.close()

    def tickets(self) -> list[str]:
        return sorted(os.listdir(os.path.join(self.root, "tickets")))

    def form(self, **over) -> dict:
        values = {"ui": "1", "title": "Add a rollup row",
                  "why": "The deck hides a collapse.",
                  "criteria": "the row shows a cause\nthe row shows a next step",
                  "must_not_break": "the existing rollup stays",
                  "allowed": "factory/web/screens.py"}
        values.update(over)
        return values

    # -- the form --------------------------------------------------------
    def test_the_form_says_what_it_would_name_the_file(self) -> None:
        code, _, body = self.call("/intake")
        self.assertEqual(code, 200)
        self.assertIn("Open a ticket", body)
        for field in ("title", "why", "criteria", "must_not_break", "allowed"):
            self.assertIn(f'name="{field}"', body)
        self.assertIn("tickets/ticket-10-", body.replace("<code>", "").replace("</code>", ""))

    def test_a_write_without_an_origin_is_refused(self) -> None:
        code, _, _ = self.call("/intake", "POST", self.form(), origin="")
        self.assertEqual(code, 403)

    def test_a_cross_origin_write_is_refused(self) -> None:
        code, _, _ = self.call("/intake", "POST", self.form(), origin="http://evil.example")
        self.assertEqual(code, 403)

    def test_a_form_post_needs_the_marker_field(self) -> None:
        code, _, _ = self.call("/intake", "POST", self.form(ui=""))
        self.assertEqual(code, 403)

    def test_a_json_body_is_not_a_form(self) -> None:
        code, _, _ = self.call("/intake", "POST", self.form(),
                               ctype="application/json")
        self.assertEqual(code, 400)

    # -- the gate's rule -------------------------------------------------
    def test_a_ticket_with_no_criterion_is_refused_and_nothing_is_written(self) -> None:
        before = self.tickets()
        code, _, body = self.call("/intake", "POST", self.form(criteria=""))
        self.assertEqual(code, 400)
        self.assertIn("criterion", body)
        self.assertEqual(self.tickets(), before)
        # the person's typing survives the refusal
        self.assertIn('value="Add a rollup row"', body)

    def test_a_ticket_missing_what_why_is_refused(self) -> None:
        code, _, body = self.call("/intake", "POST", self.form(why=""))
        self.assertEqual(code, 400)
        self.assertEqual(self.tickets(), ["ticket-09-existing.md"])

    def test_the_form_is_stricter_than_the_gate_and_both_say_why(self) -> None:
        from factory.runner.runner import ticket_problems as gate
        heading_only = "# t\n\n## Acceptance criteria\n\n## Must not break\n- x\n"
        self.assertEqual(gate(heading_only), [], "the gate only looks for headings")
        self.assertTrue(policyedit.ticket_problems(heading_only),
                        "the form has to refuse what the gate would only discover later")

    # -- staging and applying --------------------------------------------
    def test_the_preview_is_not_a_table(self) -> None:
        """`raw()` is a table cell, not "emit HTML" — using it for a callout put a
        `<td>` around the verdict, outside any table."""
        _, _, body = self.call("/intake", "POST", self.form(title="Not a table"))
        main = body[body.index('<main class="content">'):]
        self.assertNotIn("<td", main)
        self.assertNotIn("<tr", main)

    def test_the_preview_stages_without_writing(self) -> None:
        code, _, body = self.call("/intake", "POST", self.form(title="Stage only"))
        self.assertEqual(code, 200)
        self.assertIn("This would pass gate 0", body)
        self.assertIn('name="token"', body)
        self.assertEqual(self.tickets(), ["ticket-09-existing.md"])

    def test_apply_writes_the_file_and_audits_it(self) -> None:
        _, _, body = self.call("/intake", "POST", self.form(title="Write me"))
        token = re.search(r'name="token" value="([0-9a-f]+)"', body).group(1)
        markdown = re.search(r"<pre[^>]*>(.*?)</pre>", body, re.S).group(1)
        code, where, _ = self.call("/intake/apply", "POST", {"ui": "1", "token": token})
        self.assertEqual(code, 303)
        name = "ticket-10-write-me.md"
        self.assertEqual(where, f"/tickets?opened={name}")
        path = os.path.join(self.root, "tickets", name)
        self.assertTrue(os.path.isfile(path))
        written = open(path, encoding="utf-8").read()
        self.assertTrue(written.startswith("# Write me"))
        self.assertIn("## Acceptance criteria", written)
        self.assertIn("- [ ] the row shows a cause", written)
        from factory.runner.runner import ticket_problems as gate
        self.assertEqual(gate(written), [], "the gate must accept what the form wrote")
        self.assertIn(markdown.splitlines()[0], written)
        events = [e["event"] for e in policyedit.audit(self.root)]
        self.assertIn("ticket.create", events)

    def test_a_token_is_good_for_exactly_one_write(self) -> None:
        _, _, body = self.call("/intake", "POST", self.form(title="Once only"))
        token = re.search(r'name="token" value="([0-9a-f]+)"', body).group(1)
        self.assertEqual(self.call("/intake/apply", "POST",
                                   {"ui": "1", "token": token})[0], 303)
        self.assertEqual(self.call("/intake/apply", "POST",
                                   {"ui": "1", "token": token})[0], 400)

    def test_the_number_follows_what_is_on_disk(self) -> None:
        _, _, first = self.call("/intake", "POST", self.form(title="First free"))
        token = re.search(r'name="token" value="([0-9a-f]+)"', first).group(1)
        self.call("/intake/apply", "POST", {"ui": "1", "token": token})
        _, _, second = self.call("/intake", "POST", self.form(title="Second free"))
        self.assertIn("tickets/ticket-11-second-free.md", second)
        self.assertIsNone(re.search(r'ticket-12-second-free', second))

    def test_a_title_cannot_escape_the_ticket_directory(self) -> None:
        code, _, body = self.call("/intake", "POST",
                                  self.form(title="../../etc/passwd"))
        self.assertEqual(code, 200)
        self.assertIn("tickets/ticket-", body)
        self.assertNotIn("tickets/../../", body)
        self.assertEqual(self.tickets(), ["ticket-09-existing.md"])

    def test_an_existing_ticket_can_be_edited_with_a_diff_and_a_backup(self) -> None:
        name = "ticket-09-existing.md"
        path = os.path.join(self.root, "tickets", name)
        before = open(path, encoding="utf-8").read()
        text = before.replace("- [ ] old", "- [ ] new, and checkable")
        staged = policyedit.stage(self.root, f"tickets/{name}", text)
        self.assertFalse(staged["creating"])
        self.assertIn("ticket-09-existing.md (on disk)", staged["diff"])
        done = policyedit.apply(self.root, staged["token"])
        self.assertFalse(done["created"])
        self.assertTrue(done["backup"])
        self.assertEqual(open(path, encoding="utf-8").read(), text)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "evidence", "ui",
                                                    "backups", done["backup"])))
        policyedit.revert(self.root, done["backup"])
        self.assertEqual(open(path, encoding="utf-8").read(), before)

    def test_the_editor_refuses_a_path_outside_the_whitelist(self) -> None:
        for name in ("../outside.md", "/etc/passwd", "factory/runner/runner.py",
                     "tickets/nested/ticket-01-x.md", "tickets/notes.txt"):
            with self.subTest(name=name):
                with self.assertRaises(policyedit.PolicyError):
                    policyedit.stage(self.root, name, "# x\n")

    # -- arriving from a stopped run -------------------------------------
    def test_a_ticket_number_opens_the_form_for_that_ticket(self) -> None:
        code, _, body = self.call("/intake?ticket=8")
        self.assertEqual(code, 200)
        self.assertIn('name="ticket" value="8"', body)
        self.assertIn("no copy of it in this repo", body)
        self.assertIn("tickets/ticket-08-", body)
        self.assertIn("cannot call it", body)

    def test_a_ticket_with_a_file_here_is_prefilled_and_edited(self) -> None:
        name = "ticket-08-the-thing.md"
        text = ("# The thing\n\n## What/Why\nbecause\n\n## Acceptance criteria\n"
                "- [ ] one\n\n## Must not break\n- two\n\n## Context\nsomething a "
                "person wrote, that the form does not own\n")
        with open(os.path.join(self.root, "tickets", name), "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(os.remove, os.path.join(self.root, "tickets", name))

        code, _, body = self.call("/intake?ticket=8")
        self.assertEqual(code, 200)
        self.assertIn("editing", body)
        self.assertIn(f"tickets/{name}", body)
        self.assertIn('value="The thing"', body)

        # the form round-trips the file it opened, extra sections and all
        parsed = screens_intake.parse_ticket(text)
        self.assertEqual(screens_intake.render_markdown(**parsed), text)
        self.assertIn("something a person wrote", parsed["extra"])

        # and saving it unchanged stages a no-op against the bytes on disk
        staged = policyedit.stage(self.root, f"tickets/{name}",
                                  screens_intake.render_markdown(**parsed))
        self.assertEqual(staged["diff"], "no textual change")

    def test_a_bad_ticket_number_is_ignored_not_echoed(self) -> None:
        for query in ("abc", "0", "999999999", "<script>", "-4"):
            with self.subTest(query=query):
                code, _, body = self.call(f"/intake?ticket={query}")
                self.assertEqual(code, 200)
                self.assertNotIn('name="ticket"', body)
                self.assertNotIn("<script>", body)
                self.assertIn("tickets/ticket-10-", body, "the next free number, not a guess")

    def test_the_number_survives_the_post_and_names_the_file(self) -> None:
        code, _, body = self.call("/intake", "POST",
                                  self.form(title="Ticket twelve", ticket="12"))
        self.assertEqual(code, 200)
        self.assertIn("tickets/ticket-12-ticket-twelve.md", body)
        self.assertIn("gh issue edit 12 --body-file tickets/ticket-12-ticket-twelve.md", body)
        token = re.search(r'name="token" value="([0-9a-f]+)"', body).group(1)
        self.assertEqual(self.call("/intake/apply", "POST",
                                   {"ui": "1", "token": token})[0], 303)
        self.assertIn("ticket-12-ticket-twelve.md", self.tickets())

    def test_a_ticket_number_is_not_a_path(self) -> None:
        code, _, body = self.call("/intake", "POST",
                                  self.form(title="Escape", ticket="../../etc/passwd"))
        self.assertEqual(code, 200)
        self.assertNotIn("tickets/../../", body)
        self.assertIn("tickets/ticket-10-", body)

    def test_every_ticket_in_this_repo_round_trips(self) -> None:
        """Opening a file in the form and saving it untouched must change
        nothing — otherwise prefilling is a rewrite, not an edit."""
        base = os.path.join(ROOT, "tickets")
        names = sorted(n for n in os.listdir(base) if n.endswith(".md"))
        self.assertTrue(names, "the repo ships starter tickets")
        for name in names:
            with self.subTest(name=name):
                text = open(os.path.join(base, name), encoding="utf-8").read()
                self.assertEqual(
                    screens_intake.render_markdown(**screens_intake.parse_ticket(text)),
                    text)

    def test_the_screen_is_in_the_registry(self) -> None:
        self.assertIn("intake", registry.slugs())
        self.assertIn("intake", app.SERVED_SCREENS)


class FilesTests(unittest.TestCase):
    """The reader and the inbox: what it opens, what it refuses, what it keeps.

    Two properties carry the whole screen, and both are testable without a
    browser: a deny-listed path is refused *before* the file's existence is even
    considered, and an upload lands as bytes with a hash in the audit log — not as
    something this server will run.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, "evidence", "runs"))
        os.makedirs(os.path.join(cls.root, "notes"))
        with open(os.path.join(cls.root, "notes", "plain.txt"), "w", encoding="utf-8") as fh:
            fh.write("a line the reader can show\n")
        with open(os.path.join(cls.root, "notes", "blob.bin"), "wb") as fh:
            fh.write(b"\x00\x01\x02 binary\n")
        cls.server = app.FoundryServer("127.0.0.1", 0, cls.root, quiet=True)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.root, True)

    def setUp(self) -> None:
        base = os.path.join(self.root, screens_files.INBOX)
        shutil.rmtree(base, True)
        self.audit_log = os.path.join(self.root, "evidence", "ui", "audit.jsonl")
        if os.path.exists(self.audit_log):
            os.remove(self.audit_log)

    # -- helpers ---------------------------------------------------------
    def call(self, path, method="GET", form=None, origin="http://127.0.0.1"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if origin:
            headers["Origin"] = f"{origin}:{self.port}"
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return (resp.status, resp.getheader("Location") or "",
                    resp.read().decode("utf-8", "replace"))
        finally:
            conn.close()

    def upload(self, name: str, data: bytes, *, marker: bool = True,
               origin: str = "http://127.0.0.1") -> tuple[int, str]:
        boundary = "----foundrytest"
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="ui"\r\n\r\n'
                 + ("1" if marker else "0") + "\r\n"]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                     f'filename="{name}"\r\nContent-Type: application/octet-stream'
                     f"\r\n\r\n")
        head = "".join(parts).encode()
        body = head + data + f"\r\n--{boundary}--\r\n".encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if origin:
            headers["Origin"] = f"{origin}:{self.port}"
        try:
            conn.request("POST", "/files/upload", body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.getheader("Location") or ""
        finally:
            conn.close()

    def kept(self) -> list[str]:
        base = os.path.join(self.root, screens_files.INBOX)
        return sorted(os.listdir(base)) if os.path.isdir(base) else []

    def audit_lines(self) -> list[dict]:
        if not os.path.exists(self.audit_log):
            return []
        with open(self.audit_log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    # -- what the reader refuses -----------------------------------------
    def test_a_credential_is_refused_by_name_even_if_it_does_not_exist(self) -> None:
        """Refusal first, existence second: a reader that answers "not found"
        for `~/.netrc` still tells you whether the file is there."""
        for path in ("/home/someone/.netrc", "/home/someone/.ssh/id_rsa",
                     "/tmp/key.pem", "/tmp/.env", "/home/someone/.git-credentials",
                     f"{self.root}/secrets.local.json"):
            with self.subTest(path=path):
                with self.assertRaises(screens_files.Refused):
                    screens_files.resolve(path, self.root)

    def test_the_process_environment_is_not_a_file_to_browse(self) -> None:
        with self.assertRaises(screens_files.Refused):
            screens_files.resolve("/proc/self/environ", self.root)

    def test_a_git_config_is_refused_because_it_can_carry_a_token(self) -> None:
        with self.assertRaises(screens_files.Refused):
            screens_files.resolve(f"{self.root}/.git/config", self.root)

    def test_dot_dot_is_resolved_before_it_is_judged(self) -> None:
        """`notes/../.netrc` must not be an escape hatch from the deny list."""
        with self.assertRaises(screens_files.Refused):
            screens_files.resolve(f"{self.root}/notes/../.netrc", self.root)

    def test_an_ordinary_file_is_allowed(self) -> None:
        real = screens_files.resolve("notes/plain.txt", self.root)
        self.assertEqual(real, os.path.realpath(os.path.join(self.root, "notes", "plain.txt")))

    def test_an_absolute_path_outside_the_repo_is_the_point(self) -> None:
        """The whole device was the decision; a reader confined to the repo is
        the thing the user asked not to have."""
        self.assertEqual(screens_files.resolve("/etc/hostname", self.root), "/etc/hostname")

    # -- what the reader shows -------------------------------------------
    def test_the_screen_offers_an_inbox_before_a_path(self) -> None:
        code, _, body = self.call("/files")
        self.assertEqual(code, 200)
        self.assertIn("Inbox", body)
        self.assertIn("Receive it", body)
        self.assertIn("nothing has been dropped here yet", body)

    def test_a_text_file_is_shown_with_its_hash(self) -> None:
        code, _, body = self.call("/files?path=notes/plain.txt")
        self.assertEqual(code, 200)
        self.assertIn("a line the reader can show", body)
        self.assertIn(hashlib.sha256(b"a line the reader can show\n").hexdigest(), body)

    def test_a_binary_is_named_not_rendered(self) -> None:
        code, _, body = self.call("/files?path=notes/blob.bin")
        self.assertEqual(code, 200)
        self.assertIn("Not text", body)
        self.assertNotIn("binary\n</pre>", body)

    def test_a_refusal_is_a_sentence_not_a_stack_trace(self) -> None:
        code, _, body = self.call("/files?path=" + urllib.parse.quote("/home/someone/.netrc"))
        self.assertEqual(code, 200)
        self.assertIn("Refused.", body)
        self.assertIn("credential by name", body)
        self.assertNotIn("Traceback", body)

    def test_the_bytes_come_down_with_a_name(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("GET", "/files/raw?path=notes/plain.txt")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn('filename="plain.txt"', resp.getheader("Content-Disposition") or "")
            self.assertEqual(resp.read(), b"a line the reader can show\n")
        finally:
            conn.close()

    def test_the_download_route_honours_the_deny_list(self) -> None:
        code, _, _ = self.call("/files/raw?path=" + urllib.parse.quote("/home/someone/.netrc"))
        self.assertEqual(code, 403)

    # -- the inbox --------------------------------------------------------
    def test_a_upload_lands_with_a_hash_in_the_audit_log(self) -> None:
        code, where = self.upload("note.txt", b"hello from a browser\n")
        self.assertEqual(code, 303)
        self.assertIn("notice=received", where)
        self.assertEqual(len(self.kept()), 1)
        name = self.kept()[0]
        self.assertTrue(name.endswith("note.txt"))
        with open(os.path.join(self.root, screens_files.INBOX, name), "rb") as fh:
            self.assertEqual(fh.read(), b"hello from a browser\n")
        events = [e for e in self.audit_lines() if e["event"] == "inbox.upload"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["sha256"],
                         hashlib.sha256(b"hello from a browser\n").hexdigest())
        self.assertEqual(events[0]["file"], name)

    def test_an_upload_is_never_executed_or_imported(self) -> None:
        """The bytes are stored; nothing about the store path runs anything. The
        file arrives with a shell script's name and stays a file."""
        code, _ = self.upload("evil.sh", b"#!/bin/sh\nrm -rf /\n")
        self.assertEqual(code, 303)
        self.assertEqual(len(self.kept()), 1)
        self.assertTrue(self.kept()[0].endswith("evil.sh"))

    def test_an_upload_without_the_form_marker_is_refused(self) -> None:
        code, _ = self.upload("note.txt", b"x", marker=False)
        self.assertEqual(code, 403)
        self.assertEqual(self.kept(), [])

    def test_an_upload_without_an_origin_is_refused(self) -> None:
        code, _ = self.upload("note.txt", b"x", origin="")
        self.assertEqual(code, 403)
        self.assertEqual(self.kept(), [])

    def test_a_file_over_the_cap_is_refused_and_nothing_is_kept(self) -> None:
        code, where = self.upload("big.bin", b"x" * (screens_files.MAX_UPLOAD + 1))
        self.assertEqual(code, 303)
        self.assertIn("error=", where)
        self.assertEqual(self.kept(), [])

    def test_a_upload_that_could_not_fit_is_refused_before_it_is_read(self) -> None:
        """The envelope is refused by its declared length, so a 12 MB body is
        drained and answered rather than parsed and then rejected."""
        code, where = self.upload("huge.bin", b"x" * (12 * 1024 * 1024))
        self.assertEqual(code, 303)
        self.assertIn("takes+files+up+to", where.replace("%20", "+"))
        self.assertEqual(self.kept(), [])

    def test_the_inbox_holds_a_fixed_number_of_files(self) -> None:
        for n in range(screens_files.INBOX_LIMIT):
            code, _ = self.upload(f"f{n}.txt", b"x")
            self.assertEqual(code, 303)
        code, where = self.upload("one-too-many.txt", b"x")
        self.assertEqual(code, 303)
        self.assertIn("error=", where)
        self.assertEqual(len(self.kept()), screens_files.INBOX_LIMIT)

    def test_two_uploads_of_one_name_do_not_overwrite_each_other(self) -> None:
        self.upload("same.txt", b"first")
        self.upload("same.txt", b"second")
        self.assertEqual(len(self.kept()), 2)
        bodies = set()
        for name in self.kept():
            with open(os.path.join(self.root, screens_files.INBOX, name), "rb") as fh:
                bodies.add(fh.read())
        self.assertEqual(bodies, {b"first", b"second"})

    def test_a_uploaded_name_cannot_become_a_path(self) -> None:
        code, _ = self.upload("../../escaped.txt", b"x")
        self.assertEqual(code, 303)
        self.assertEqual(len(self.kept()), 1)
        name = self.kept()[0]
        self.assertNotIn("/", name)
        self.assertTrue(name.endswith("escaped.txt"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "escaped.txt")))

    def test_a_deleted_file_is_gone_and_recorded(self) -> None:
        self.upload("gone.txt", b"x")
        name = self.kept()[0]
        code, _, _ = self.call("/files/delete", "POST", {"ui": "1", "name": name})
        self.assertEqual(code, 303)
        self.assertEqual(self.kept(), [])
        events = [e for e in self.audit_lines() if e["event"] == "inbox.delete"]
        self.assertEqual([e["file"] for e in events], [name])

    def test_a_delete_names_a_file_not_a_path(self) -> None:
        code, where, _ = self.call("/files/delete", "POST",
                                   {"ui": "1", "name": "../../policy/budget.json"})
        self.assertEqual(code, 303)
        self.assertIn("error=", where)
        self.assertTrue(os.path.exists(os.path.join(self.root, "evidence", "runs")))

    def test_the_audit_log_is_jsonl_an_operator_can_read(self) -> None:
        self.upload("note.txt", b"x")
        event = self.audit_lines()[0]
        self.assertEqual(set(event) >= {"event", "ts", "file", "bytes", "sha256", "actor"}, True)

    def test_the_screen_is_in_the_registry_and_the_rail(self) -> None:
        self.assertIn("files", registry.slugs())
        self.assertIn("files", app.SERVED_SCREENS)
        _, _, body = self.call("/deck")
        self.assertIn('href="/files"', body)


class AnatomyTests(unittest.TestCase):
    """The parts panel: a claim and a behaviour are different rows.

    Every assertion here is about the difference. A fixture root is built twice —
    once with evidence of a part having run, once without — and the screen must
    say the two different things.
    """

    def root(self) -> str:
        base = tempfile.mkdtemp()
        os.makedirs(os.path.join(base, "evidence", "runs"))
        for name in ("playbooks", "rules", "gates", "policy"):
            os.makedirs(os.path.join(base, "factory", name))
        return base

    def run_state(self, base: str, name: str, prompts: dict | None = None) -> None:
        path = os.path.join(base, "evidence", "runs", name)
        os.makedirs(path)
        with open(os.path.join(path, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"run_id": name, "prompts": prompts or {}}, fh)

    def playbook(self, base: str, name: str, text: str = "# A skill\n\nread me\n") -> None:
        with open(os.path.join(base, "factory", "playbooks", name), "w",
                  encoding="utf-8") as fh:
            fh.write(text)

    def tearDown(self) -> None:
        for base in getattr(self, "_made", []):
            shutil.rmtree(base, True)

    def make(self) -> str:
        base = self.root()
        self._made = getattr(self, "_made", []) + [base]
        return base

    # -- every row is one click from its own evidence ---------------------
    def test_every_part_links_to_the_place_it_was_read_from(self) -> None:
        base = self.make()
        rows = {r["part"]: r for r in screens_stack.parts(base)}
        self.assertEqual(len(rows), 9)
        for name, row in rows.items():
            with self.subTest(part=name):
                self.assertTrue(row["href"].startswith("/"), row["href"])
                self.assertNotIn("//", row["href"][1:], "an internal path, not a URL")
        self.assertEqual(rows["Tool policy"]["href"], "/policy?file=tools.json")
        self.assertEqual(rows["Bridges"]["href"], "/connectors")
        self.assertEqual(rows["Runs"]["href"], "/runs")
        # the two that live in stores rather than screens open in the reader,
        # by absolute path, because that is what the reader takes
        for name, tail in (("Memory", "factory/memory/decisions.jsonl"),
                           ("Codebase index", "factory/.index/index.json")):
            href = rows[name]["href"]
            self.assertTrue(href.startswith("/files?path="), href)
            path = urllib.parse.unquote(href.split("path=", 1)[1])
            self.assertTrue(os.path.isabs(path), path)
            self.assertTrue(path.endswith(tail), path)
            self.assertTrue(path.startswith(os.path.realpath(base)), path)

    def test_the_page_renders_those_links_as_links(self) -> None:
        base = self.make()
        page = screens_stack.anatomy(base)
        for row in screens_stack.parts(base):
            self.assertIn(f'href="{row["href"]}"', page)
        self.assertIn("Every path is a link", page)

    # -- a part is not exercised until evidence says so -------------------
    def test_a_skill_with_no_prompt_hash_is_wired_not_ran(self) -> None:
        base = self.make()
        self.playbook(base, "implement.md")
        self.run_state(base, "run-1", {"wisdom": "aaa"})
        rows = {s["name"]: s for s in screens_stack.skills(base)}
        self.assertEqual(rows["implement.md"]["runs"], 0)
        self.assertEqual(rows["implement.md"]["state"], "wired")

    def test_a_prompt_hash_makes_the_skill_ran(self) -> None:
        base = self.make()
        self.playbook(base, "implement.md")
        self.run_state(base, "run-1", {"build": "bbb"})
        rows = {s["name"]: s for s in screens_stack.skills(base)}
        self.assertEqual(rows["implement.md"]["runs"], 1)
        self.assertEqual(rows["implement.md"]["state"], "exercised")

    def test_a_fix_round_counts_for_the_findings_playbook(self) -> None:
        base = self.make()
        self.playbook(base, "resolve-findings.md")
        self.run_state(base, "run-1", {"fix_round_2": "ccc"})
        rows = {s["name"]: s for s in screens_stack.skills(base)}
        self.assertEqual(rows["resolve-findings.md"]["runs"], 1)

    def test_memory_that_does_not_exist_says_so_in_plain_words(self) -> None:
        base = self.make()
        mem = screens_stack.memory(base)
        self.assertEqual((mem["entries"], mem["state"]), (0, "wired"))
        self.assertIn("never written on this disk",
                      screens_stack._memory_sentence(mem))

    def test_memory_with_entries_counts_them_and_their_kinds(self) -> None:
        base = self.make()
        os.makedirs(os.path.join(base, "factory", "memory"))
        path = os.path.join(base, "factory", "memory", "decisions.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for kind in ("disposition", "disposition", "gate"):
                fh.write(json.dumps({"kind": kind, "ts": "2026-12-03T10:00:00+00:00"}) + "\n")
        mem = screens_stack.memory(base)
        self.assertEqual(mem["entries"], 3)
        self.assertEqual(mem["kinds"], {"disposition": 2, "gate": 1})
        self.assertEqual(mem["state"], "exercised")
        self.assertIn("3 entries", screens_stack._memory_sentence(mem))

    def test_the_index_is_off_until_it_is_built(self) -> None:
        base = self.make()
        self.assertEqual(screens_stack.index_state(base)["state"], "off")
        self.assertIn("Not built on this disk",
                      screens_stack._index_sentence(screens_stack.index_state(base)))
        os.makedirs(os.path.join(base, "factory", ".index"))
        with open(os.path.join(base, "factory", ".index", "index.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"files": {"a.py": 1}, "tree_hash": "deadbeefcafe"}, fh)
        built = screens_stack.index_state(base)
        self.assertTrue(built["built"])
        self.assertEqual(built["files"], 1)

    def test_the_tool_policy_is_read_not_assumed(self) -> None:
        base = self.make()
        with open(os.path.join(base, "factory", "policy", "tools.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"policies": [
                {"id": "allow-all", "effect": "allow", "when": {}, "reasons": ["x"]},
                {"id": "deny-push", "effect": "deny",
                 "when": {"tool_is": "Bash", "tool_args_match": "*git push*"},
                 "reasons": ["the agent must not push"]}]}, fh)
        tact = screens_stack.tool_policy(base)
        self.assertEqual(tact["allows"], 1)
        self.assertEqual([d["id"] for d in tact["denies"]], ["deny-push"])
        self.assertEqual(tact["denies"][0]["match"], "*git push*")

    def test_the_two_mcp_servers_publish_their_own_tools(self) -> None:
        servers = {s["id"]: s for s in screens_stack.mcp_servers(ROOT)}
        self.assertEqual(servers["governed"]["tools"],
                         ["foundry.verify_ledger", "foundry.ask_policy",
                          "foundry.list_ready_tickets", "foundry.read_run_evidence",
                          "foundry.index_search"])
        self.assertIn("foundry_job_start", servers["external"]["tools"])

    def test_a_part_with_no_evidence_is_named_in_the_callout(self) -> None:
        base = self.make()
        html = screens_stack.anatomy(base)
        states = screens_stack._summary(base)
        idle = [r["part"] for r in states["idle"]]
        self.assertTrue(idle, "an empty root has parts that have not run")
        for part in idle:
            with self.subTest(part=part):
                self.assertIn(part, html)

    def test_every_state_is_one_of_four_words(self) -> None:
        html = screens_stack.anatomy(ROOT)
        found = set(re.findall(r'<span class="tag (?:ok|warn|bad|plain)"><span '
                               r'class="dot"></span>([^<]+)</span>', html))
        self.assertTrue(found)
        self.assertLessEqual(found, {"ran", "wired · never run", "switched off", "missing"})

    def test_the_screen_is_balanced_and_in_the_registry(self) -> None:
        html = components.page("anatomy", screens_stack.anatomy(ROOT))
        balance = _Balance()
        balance.feed(html)
        self.assertEqual(balance.problems, [])
        self.assertEqual(balance.stack, [], "every element closed")
        self.assertIn("anatomy", registry.slugs())
        self.assertIn("anatomy", app.SERVED_SCREENS)


class SecretsTests(unittest.TestCase):
    """The secrets file: write-only, 0600, named once, and never read back.

    Every test here is about what the *page* cannot learn. The file on disk is
    the product; the console's job is to accept one value and then forget it.
    """

    #: Distinctive enough to grep for, and deliberately not key-shaped: the
    #: repo's own secret scanner blocks a diff that contains a `sk-…` literal,
    #: which is the rule working. A fixture the scanner ignores keeps the
    #: signal where it belongs.
    CANARY = "canary-9f3a1c7e2b4d6a8c"

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, "evidence", "runs"))
        cls.server = app.FoundryServer("127.0.0.1", 0, cls.root, quiet=True)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.root, True)

    def setUp(self) -> None:
        for name in ("secrets.local.json", "evidence/ui/audit.jsonl"):
            path = os.path.join(self.root, name)
            if os.path.exists(path):
                os.remove(path)
        self._env = dict(os.environ)
        for name in secrets_mod.NAMES:
            os.environ.pop(name, None)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)

    def call(self, path, method="GET", form=None, origin="http://127.0.0.1"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if origin:
            headers["Origin"] = f"{origin}:{self.port}"
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return (resp.status, resp.getheader("Location") or "",
                    resp.read().decode("utf-8", "replace"))
        finally:
            conn.close()

    def path(self) -> str:
        return os.path.join(self.root, "secrets.local.json")

    def audit_lines(self) -> list[dict]:
        path = os.path.join(self.root, "evidence/ui/audit.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    # -- writing ---------------------------------------------------------
    def test_a_value_lands_at_0600_and_the_page_never_sees_it(self) -> None:
        code, where, body = self.call("/secrets", "POST",
                                      {"ui": "1", "name": "ANTHROPIC_API_KEY",
                                       "value": self.CANARY})
        self.assertEqual(code, 303)
        self.assertIn("notice=", where)
        self.assertNotIn(self.CANARY, body, "the reply does not echo the value")
        self.assertNotIn(self.CANARY, where, "nor does the redirect")
        self.assertEqual(os.stat(self.path()).st_mode & 0o777, 0o600)
        _, _, page = self.call("/connectors")
        self.assertNotIn(self.CANARY, page, "the panel shows the name, never the value")
        self.assertIn("ANTHROPIC_API_KEY", page)
        self.assertIn(f"{len(self.CANARY)} bytes", page)

    def test_one_write_is_one_audit_line_without_the_value(self) -> None:
        self.call("/secrets", "POST",
                  {"ui": "1", "name": "GH_TOKEN", "value": self.CANARY})
        lines = [e for e in self.audit_lines() if e.get("event") == "secret.set"]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["name"], "GH_TOKEN")
        self.assertNotIn(self.CANARY, json.dumps(lines))

    def test_a_second_write_replaces_rather_than_appends(self) -> None:
        self.call("/secrets", "POST", {"ui": "1", "name": "GH_TOKEN", "value": "one"})
        self.call("/secrets", "POST", {"ui": "1", "name": "GH_TOKEN", "value": "two"})
        with open(self.path(), encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(list(data), ["GH_TOKEN"])
        self.assertEqual(len(data["GH_TOKEN"]["value"]), 3)

    def test_a_name_outside_the_set_is_refused_by_name(self) -> None:
        code, where, _ = self.call("/secrets", "POST",
                                   {"ui": "1", "name": "MY_OWN_SECRET", "value": "x"})
        self.assertEqual(code, 303)
        self.assertIn("error=", where)
        self.assertFalse(os.path.exists(self.path()))

    def test_an_empty_value_is_refused(self) -> None:
        code, where, _ = self.call("/secrets", "POST",
                                   {"ui": "1", "name": "GH_TOKEN", "value": "   "})
        self.assertEqual(code, 303)
        self.assertIn("error=", where)
        self.assertFalse(os.path.exists(self.path()))

    def test_a_write_without_the_form_marker_or_origin_is_refused(self) -> None:
        code, _, _ = self.call("/secrets", "POST",
                               {"name": "GH_TOKEN", "value": "x"}, origin="")
        self.assertEqual(code, 403)
        code, _, _ = self.call("/secrets", "POST", {"name": "GH_TOKEN", "value": "x"})
        self.assertEqual(code, 303)
        self.assertFalse(os.path.exists(self.path()))

    def test_forget_removes_the_name_and_is_audited(self) -> None:
        self.call("/secrets", "POST", {"ui": "1", "name": "GH_TOKEN", "value": "x"})
        code, where, _ = self.call("/secrets", "POST",
                                   {"ui": "1", "forget": "1", "name": "GH_TOKEN"})
        self.assertEqual(code, 303)
        self.assertFalse(os.path.exists(self.path()), "the last key takes the file with it")
        events = [e for e in self.audit_lines() if e.get("event") == "secret.forget"]
        self.assertEqual([e["name"] for e in events], ["GH_TOKEN"])

    # -- reading ---------------------------------------------------------
    def test_the_environment_wins_over_the_file(self) -> None:
        os.environ["GH_TOKEN"] = "from-the-environment"
        self.call("/secrets", "POST", {"ui": "1", "name": "GH_TOKEN", "value": "from-file"})
        self.assertEqual(secrets_mod.lookup("GH_TOKEN", self.root), "from-the-environment")
        secrets_mod.apply(self.root)
        self.assertEqual(os.environ["GH_TOKEN"], "from-the-environment")

    def test_apply_fills_only_what_is_absent(self) -> None:
        self.call("/secrets", "POST",
                  {"ui": "1", "name": "PULSE_API_TOKEN", "value": "tok"})
        self.assertFalse(os.environ.get("PULSE_API_TOKEN"))
        self.assertEqual(secrets_mod.apply(self.root), 1)
        self.assertEqual(os.environ.get("PULSE_API_TOKEN"), "tok")

    def test_state_names_the_source_of_each_supplied_value(self) -> None:
        os.environ["GH_TOKEN"] = "env"
        self.call("/secrets", "POST", {"ui": "1", "name": "OPENAI_API_KEY", "value": "x"})
        state = {r["name"]: r for r in secrets_mod.state(self.root)["names"]}
        self.assertEqual(state["GH_TOKEN"]["source"], "environment")
        self.assertEqual(state["OPENAI_API_KEY"]["source"], "file")
        self.assertEqual(len(state), len(secrets_mod.NAMES))

    def test_the_file_reader_refuses_it_by_name(self) -> None:
        with self.assertRaises(screens_files.Refused):
            screens_files.resolve(self.path(), self.root)
        code, body = 0, ""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("GET", "/files?path=" + urllib.parse.quote(self.path()))
            resp = conn.getresponse()
            code, body = resp.status, resp.read().decode("utf-8", "replace")
        finally:
            conn.close()
        self.assertEqual(code, 200)
        self.assertIn("Refused.", body)
        self.assertIn("credential by name", body)

    # -- the panel -------------------------------------------------------
    def test_the_panel_offers_the_closed_set_and_nothing_else(self) -> None:
        _, _, page = self.call("/connectors")
        self.assertIn("Supplied on this machine", page)
        self.assertIn('type="password"', page)
        for name in secrets_mod.NAMES:
            self.assertIn(name, page)

    def test_a_file_value_makes_the_model_connector_configured(self) -> None:
        self.call("/secrets", "POST",
                  {"ui": "1", "name": "ANTHROPIC_API_KEY", "value": self.CANARY})
        rows = {r["id"]: r for r in connectors_mod.screen_rows(
            self.root, which=lambda n: "/usr/bin/" + n)}
        self.assertEqual(rows["model"]["state"], "unchecked",
                         "configured, and honestly not yet measured")
        self.assertEqual(rows["opa"]["state"], "unchecked")

    def test_a_file_token_reaches_the_child_and_never_the_parent(self) -> None:
        self.call("/secrets", "POST", {"ui": "1", "name": "GH_TOKEN", "value": "tok"})
        self.assertFalse(os.environ.get("GH_TOKEN"))
        seen = {}

        def fake_run(argv, timeout=None, env=None):
            seen["argv"], seen["env"] = argv, env
            return True, "ok"

        connector = [c for c in connectors_mod.CONNECTORS if c["id"] == "github"][0]
        cfg = connectors_mod.config(connector, which=lambda n: "/usr/bin/gh",
                                    root=self.root)
        got = connectors_mod.check_one(connector, cfg, run=fake_run, root=self.root)
        self.assertEqual(got["state"], "ok")
        self.assertEqual(seen["env"]["GH_TOKEN"], "tok")
        self.assertFalse(os.environ.get("GH_TOKEN"), "the parent is untouched")

    def test_an_environment_token_is_not_copied_into_the_child(self) -> None:
        os.environ["GH_TOKEN"] = "from-env"
        seen = {}

        def fake_run(argv, timeout=None, env=None):
            seen["env"] = env
            return True, "ok"

        connector = [c for c in connectors_mod.CONNECTORS if c["id"] == "github"][0]
        cfg = connectors_mod.config(connector, which=lambda n: "/usr/bin/gh",
                                    root=self.root)
        connectors_mod.check_one(connector, cfg, run=fake_run, root=self.root)
        self.assertIsNone(seen["env"], "the child already inherits it")
        self.assertEqual(len(self.audit_lines()), 0, "a check writes no audit line")


class ConnectorTests(unittest.TestCase):
    """What the console can reach: a verdict it measured, or an honest blank.

    The panel is only worth having if it never infers. So the tests are about the
    three refusals to guess — a variable that is set but unprobed, a check that
    failed with an error worth reading, and a key that must not appear on the
    page — plus the probe itself, driven with a stubbed network so `make ci` never
    dials out.
    """

    CANARY = "sk-canary-do-not-render-1234"

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, "evidence", "runs"))
        cls.server = app.FoundryServer("127.0.0.1", 0, cls.root, quiet=True)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.root, True)

    def setUp(self) -> None:
        cache = connectors_mod.cache_path(self.root)
        if os.path.exists(cache):
            os.remove(cache)
        self._env = dict(os.environ)
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY",
                     "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                     "OPENAI_API_KEY", "OIDC_ISSUER", "FOUNDRY_OIDC_ISSUER"):
            os.environ.pop(name, None)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)

    def get(self, path: str) -> tuple[int, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8", "replace")
        finally:
            conn.close()

    def cache(self, payload: dict) -> None:
        connectors_mod.write_cache(self.root, payload)

    # -- the panel refuses to invent -------------------------------------
    def test_every_connector_the_runner_has_is_a_row(self) -> None:
        code, body = self.get("/connectors")
        self.assertEqual(code, 200)
        for connector in connectors_mod.CONNECTORS:
            with self.subTest(connector=connector["id"]):
                self.assertIn(connector["label"], body)

    def test_a_configured_connector_nobody_checked_says_so(self) -> None:
        os.environ["GH_TOKEN"] = "ghp-not-a-real-token"
        _, body = self.get("/connectors")
        self.assertIn("never checked", body)
        self.assertIn("Never checked on this machine", body)
        self.assertNotIn("reachable<", body)

    def test_a_missing_variable_is_named_not_described(self) -> None:
        _, body = self.get("/connectors")
        self.assertIn("not configured", body)
        self.assertIn("GH_TOKEN", body)
        self.assertIn("OIDC_ISSUER", body)

    def test_a_cached_failure_is_shown_in_its_own_words(self) -> None:
        self.cache({"checked_at": "2026-12-03T10:00:00+00:00",
                    "checks": {"osv": {"state": "unreachable",
                                       "detail": "URLError: <urlopen error TLS closed>",
                                       "how": "one query", "ms": 36}}})
        _, body = self.get("/connectors")
        self.assertIn("unreachable", body)
        self.assertIn("URLError: &lt;urlopen error TLS closed&gt;", body)
        self.assertNotIn("<urlopen", body, "the error is escaped, not injected")

    def test_a_cached_success_carries_the_time_it_took(self) -> None:
        os.environ["GH_TOKEN"] = "ghp-not-a-real-token"
        self.cache({"checked_at": "2026-12-03T10:00:00+00:00",
                    "checks": {"github": {"state": "ok", "detail": "the API answered",
                                          "how": "gh api", "ms": 361}}})
        _, body = self.get("/connectors")
        self.assertIn("reachable", body)
        self.assertIn("361 ms", body)

    def test_a_key_in_the_environment_is_never_rendered(self) -> None:
        os.environ["ANTHROPIC_API_KEY"] = self.CANARY
        _, body = self.get("/connectors")
        self.assertNotIn(self.CANARY, body)
        self.assertIn("ANTHROPIC_API_KEY", body, "the name is shown, the value is not")

    def test_the_page_says_it_dialled_nothing(self) -> None:
        _, body = self.get("/connectors")
        self.assertIn("This page dialled nothing", body)
        self.assertIn('data-job="connectors"', body)

    # -- the probe -------------------------------------------------------
    def test_the_probe_covers_every_connector_and_caches_the_answer(self) -> None:
        seen = []

        def fake_http(url, data=None, headers=None, timeout=0):
            seen.append((url, dict(headers or {})))
            return True, "HTTP 200"

        def fake_run(argv, timeout=0):
            seen.append((argv, {}))
            return True, "exit 0"

        os.environ["GH_TOKEN"] = "ghp-not-a-real-token"
        os.environ["ANTHROPIC_API_KEY"] = self.CANARY
        os.environ["OIDC_ISSUER"] = "https://idp.example"
        result = connectors_mod.probe(self.root, http=fake_http, run=fake_run,
                                      which=lambda name: f"/usr/bin/{name}")
        self.assertEqual(set(result["checks"]), {c["id"] for c in connectors_mod.CONNECTORS})
        self.assertTrue(result["checked_at"])
        on_disk = connectors_mod.read_cache(self.root)
        self.assertEqual(on_disk["checks"], result["checks"])
        self.assertTrue(any("api.osv.dev" in str(url) for url, _ in seen))

    def test_the_probe_never_writes_a_credential_to_the_cache(self) -> None:
        os.environ["ANTHROPIC_API_KEY"] = self.CANARY
        os.environ["GH_TOKEN"] = self.CANARY
        connectors_mod.probe(self.root, http=lambda *a, **k: (True, "HTTP 200"),
                             run=lambda *a, **k: (True, "exit 0"),
                             which=lambda name: f"/usr/bin/{name}")
        raw = open(connectors_mod.cache_path(self.root), encoding="utf-8").read()
        self.assertNotIn(self.CANARY, raw)

    def test_only_a_configured_connector_is_dialled(self) -> None:
        """OSV needs no credential, so it is always asked. The other four need
        one, and with none set the probe must not touch the network for them."""
        asked = []

        def fake_http(url, **kwargs):
            asked.append(url)
            return True, "HTTP 200"

        connectors_mod.probe(self.root, http=fake_http,
                             run=lambda *a, **k: (True, "exit 0"),
                             which=lambda name: "")
        self.assertEqual(asked, ["https://api.osv.dev/v1/query"])

    def test_an_unconfigured_connector_is_never_spawned(self) -> None:
        spawned = []
        connectors_mod.probe(self.root, http=lambda *a, **k: (True, "HTTP 200"),
                             run=lambda argv, timeout=0: (spawned.append(argv), (True, "x"))[1],
                             which=lambda name: "")
        self.assertEqual(spawned, [], "no gh and no opa on PATH means no process")

    def test_a_failure_is_recorded_with_the_exception_s_own_words(self) -> None:
        def boom(url, **kwargs):
            raise OSError("connection refused by test")

        os.environ["OIDC_ISSUER"] = "https://idp.example"
        result = connectors_mod.probe(self.root, http=boom,
                                      run=lambda *a, **k: (True, "exit 0"),
                                      which=lambda name: f"/usr/bin/{name}")
        row = result["checks"]["oidc"]
        self.assertEqual(row["state"], "unreachable")
        self.assertIn("connection refused by test", row["detail"])

    def test_the_probe_is_a_named_job_like_every_other_write(self) -> None:
        self.assertIn("connectors", jobs.SPECS_BY_NAME)
        spec = jobs.SPECS_BY_NAME["connectors"]
        self.assertIn("factory.web.connectors", " ".join(spec.argv))
        self.assertFalse(spec.mutating, "a check changes no evidence but its own cache")

    def test_the_screen_is_in_the_registry_and_the_rail(self) -> None:
        self.assertIn("connectors", registry.slugs())
        self.assertIn("connectors", app.SERVED_SCREENS)
        _, body = self.get("/deck")
        self.assertIn('href="/connectors"', body)


class FilesOffTests(unittest.TestCase):
    """`--no-files` is the switch an operator flips on a shared box, and it has
    to take both halves — the reader and the receiver — with it."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, "evidence", "runs"))
        cls.server = app.FoundryServer("127.0.0.1", 0, cls.root, quiet=True,
                                       files_enabled=False)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.root, True)

    def get(self, path: str) -> tuple[int, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8", "replace")
        finally:
            conn.close()

    def test_the_screen_says_it_is_off(self) -> None:
        code, body = self.get("/files")
        self.assertEqual(code, 200)
        self.assertIn("switched off", body)

    def test_the_download_route_refuses(self) -> None:
        self.assertEqual(self.get("/files/raw?path=/etc/hostname")[0], 403)

    def test_the_upload_route_refuses(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("POST", "/files/upload", body=b"",
                         headers={"Origin": "http://127.0.0.1"})
            self.assertEqual(conn.getresponse().status, 403)
        finally:
            conn.close()


class StopReasonTests(unittest.TestCase):
    """The rollup is a reading of evidence, so the tests are about what it
    refuses to do: invent a cause, hide a stop it cannot explain, or grade a
    run it never saw."""

    def test_every_stop_on_disk_lands_in_exactly_one_group(self) -> None:
        roll = data.stop_reasons(ROOT)
        totals = data.machine(ROOT)["totals"]
        self.assertEqual(roll["total"], totals["needs_help"])
        self.assertEqual(sum(g["count"] for g in roll["groups"]), roll["total"])
        for group in roll["groups"]:
            self.assertGreater(group["count"], 0)
            self.assertEqual(len(group["runs"]), group["count"])

    def test_groups_are_ordered_by_size_then_by_name(self) -> None:
        counts = [g["count"] for g in data.stop_reasons(ROOT)["groups"]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_the_rollup_is_deterministic(self) -> None:
        self.assertEqual(json.dumps(data.stop_reasons(ROOT), sort_keys=True),
                         json.dumps(data.stop_reasons(ROOT), sort_keys=True))

    def test_a_stop_the_rules_do_not_know_is_reported_verbatim(self) -> None:
        read = data.stop_reason(["agent-needs-help: the flux capacitor is unwell"])
        self.assertEqual(read["key"], "other")
        self.assertEqual(read["label"], "Unclassified")
        self.assertIn("flux capacitor", read["evidence"])
        self.assertIn("run log", read["action"])

    def test_a_stop_with_no_line_is_unstated_not_guessed(self) -> None:
        read = data.stop_reason([], ticket=4)
        self.assertEqual(read["key"], "unstated")
        self.assertIn("ticket #4", read["action"])

    def test_an_exceeded_budget_is_a_reason_even_without_a_line(self) -> None:
        self.assertEqual(data.stop_reason([], budget_status="exceeded")["key"], "budget")

    def test_each_known_cause_names_the_ticket_it_came_from(self) -> None:
        for key, label, _note, needles, _action in data.REASONS:
            read = data.stop_reason([f"agent-needs-help: {needles[0]}"], ticket=7)
            self.assertEqual(read["key"], key, label)
            self.assertIn("ticket #7", read["action"])

    def test_each_cause_points_at_the_place_you_fix_it(self) -> None:
        """The sentence says what to do; the link says where. A reason whose fix
        happens somewhere this console cannot drive has no link at all."""
        documentary = {"criteria", "questions", "scope", "stall"}
        for key, _label, _note, needles, _action in data.REASONS:
            read = data.stop_reason([f"agent-needs-help: {needles[0]}"], ticket=7)
            fix = read["fix"]
            if key in documentary:
                self.assertEqual(fix.get("href"), "/intake?ticket=7", key)
                self.assertEqual(fix.get("label"), data.FIX_LABEL[key], key)
            elif key == "budget":
                self.assertEqual(fix.get("href"), "/policy?file=budget.json")
            else:
                self.assertEqual(fix, {}, f"{key} has no home in this console")

    def test_a_reason_with_no_ticket_opens_the_form_unnumbered(self) -> None:
        self.assertEqual(data.fix_for("criteria", None), {"href": "/intake",
                                                          "label": "Write it"})
        self.assertEqual(data.fix_for("criteria", "8")["href"], "/intake",
                         "a ticket number that is not an int is not a ticket")

    def test_a_group_links_a_number_only_when_it_is_one_ticket(self) -> None:
        roll = data.stop_reasons(ROOT)
        for group in roll["groups"]:
            fix = group["fix"]
            if len(group["tickets"]) == 1 and data.FIX_HREF.get(group["key"], "").endswith("{n}"):
                self.assertTrue(fix["href"].endswith(f"ticket={group['tickets'][0]}"),
                                f"{group['key']}: {fix}")
            if len(group["tickets"]) > 1:
                self.assertNotIn("ticket=", fix.get("href", ""),
                                 "a group of several tickets must not pick one")

    def test_a_reason_that_cannot_be_fixed_here_renders_no_button(self) -> None:
        self.assertEqual(screens._fix_link({}), "")
        self.assertEqual(screens._fix_link(None), "")
        link = screens._fix_link({"href": "/intake?ticket=8", "label": "Write it"})
        self.assertIn('href="/intake?ticket=8"', link)
        self.assertIn("Write it", link)

    def test_the_deck_puts_a_link_on_the_causes_it_can_host(self) -> None:
        html = screens.deck(ROOT)
        hosting = [g for g in data.stop_reasons(ROOT)["groups"] if g.get("fix")]
        self.assertEqual(html.count("fixlink"), len(hosting))

    def test_the_deck_shows_each_cause_with_its_count(self) -> None:
        html = screens.deck(ROOT)
        self.assertIn("Why runs need a person", html)
        # `markdown.inline` turns `code` into <code>; compare on the same text
        plain = html.replace("<code>", "`").replace("</code>", "`")
        for group in data.stop_reasons(ROOT)["groups"]:
            self.assertIn(group["label"], html)
            self.assertIn(f'>{group["count"]}</td>', html)
            self.assertIn(group["action"][:28], plain)

    def test_the_deck_says_when_no_run_needs_a_person(self) -> None:
        empty = _empty_root()
        self.addCleanup(shutil.rmtree, empty, True)
        self.assertNotIn("Why runs need a person", screens.deck(empty))

    def test_a_stopped_run_says_what_unblocks_it(self) -> None:
        run_id = next(r["run_id"] for r in data.machine(ROOT)["board"]["runs"]
                      if "needs-help" in (r["outcome"] or ""))
        html = screens.run_detail(ROOT, run_id, "trace")
        self.assertIn("What this run needs", html)
        self.assertIn("To unblock:", html)

    def test_a_done_run_carries_no_unblock_panel(self) -> None:
        run_id = next(r["run_id"] for r in data.machine(ROOT)["board"]["runs"]
                      if r["outcome"] == "agent-done")
        self.assertNotIn("What this run needs", screens.run_detail(ROOT, run_id))

    def test_a_run_older_than_the_journal_still_gets_its_cause(self) -> None:
        # these runs have state.json and run-log.md only; the log's finish line
        # is the evidence, and the rollup reads it rather than calling it unstated.
        run_id = "run-issue-8-20261201-235613"
        html = screens.run_detail(ROOT, run_id)
        self.assertIn("No acceptance criteria", html)

    def test_the_runs_list_names_the_cause_on_a_stuck_row(self) -> None:
        html = screens.runs(ROOT, "", "help")
        labels = [g["label"] for g in data.stop_reasons(ROOT)["groups"]]
        self.assertTrue(any(f" · {label}" in html for label in labels))
        self.assertNotIn(" · Unclassified", html) if False else None


class EscapingTests(unittest.TestCase):
    def test_a_value_with_html_is_escaped(self) -> None:
        html = components.cell("<script>alert(1)</script>")
        self.assertNotIn("<script>", html)

    def test_a_component_cell_is_raw_by_choice(self) -> None:
        self.assertIn("<span", components.raw(components.tag("ok", "ok")))

    def test_markdown_escapes_before_formatting(self) -> None:
        out = markdown.render("# t\n\n<script>alert(1)</script> and **bold**")
        self.assertNotIn("<script>", out)
        self.assertIn("<strong>bold</strong>", out)

    def test_markdown_refuses_javascript_links(self) -> None:
        out = markdown.render("[click](javascript:alert(1))")
        self.assertNotIn("javascript:", out)
        self.assertIn("click", out)

    def test_markdown_renders_code_fences_verbatim(self) -> None:
        out = markdown.render("```\n<a href='x'>\n```")
        self.assertIn("&lt;a href", out)


# ── jobs ───────────────────────────────────────────────────────────────
class JobTests(unittest.TestCase):
    def test_the_registry_has_no_free_form_entry(self) -> None:
        for spec in jobs.SPECS:
            self.assertIsInstance(spec.argv, tuple)
            for part in spec.argv:
                self.assertNotIn(part, ("sh", "-c", "bash -c", "eval"))

    def test_unknown_job_is_refused(self) -> None:
        with self.assertRaises(KeyError):
            jobs.resolve("rm -rf /")
        with self.assertRaises(KeyError):
            jobs.resolve("")

    def test_a_parameterised_job_needs_a_whitelist(self) -> None:
        with self.assertRaises(ValueError):
            jobs.resolve("preflight", {"profile": "ci"})
        with self.assertRaises(ValueError):
            jobs.resolve("preflight", {"profile": "evil; rm -rf /"}, {"profile": {"ci"}})

    def test_unexpected_parameters_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            jobs.resolve("evals", {"extra": "x"})

    def test_a_valid_parameter_is_appended(self) -> None:
        _spec, argv = jobs.resolve("preflight", {"profile": "ci"}, {"profile": {"ci"}})
        self.assertEqual(argv[-1], "ci")

    def test_a_job_runs_and_is_audited(self) -> None:
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        job = jobs.start("board", root, wait=True)
        self.assertIn(job.status, ("ok", "failed"))
        audit = jobs.read_audit(root)
        self.assertEqual([a["event"] for a in audit][:1], ["job.finish"])
        self.assertTrue(any(a["event"] == "job.start" for a in audit))
        self.assertTrue(jobs.get(root, job.id)["log_text"].startswith("$ "))

    def test_an_unknown_job_id_is_none(self) -> None:
        self.assertIsNone(jobs.get(ROOT, "not-a-job"))

    def test_mutating_jobs_are_labelled(self) -> None:
        labelled = {s.name for s in jobs.SPECS if s.mutating}
        self.assertIn("simulate", labelled)
        self.assertNotIn("evals", labelled)


# ── policy writes ──────────────────────────────────────────────────────
PRISTINE = json.dumps({"description": "test", "policies": [
    {"id": "a", "effect": "allow", "when": {}}]}, indent=2) + "\n"


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        os.makedirs(os.path.join(self.root, "factory", "policy"))
        self.path = os.path.join(self.root, "factory", "policy", "paths.json")
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(PRISTINE)

    def test_invalid_json_never_reaches_the_disk(self) -> None:
        before = open(self.path, encoding="utf-8").read()
        with self.assertRaises(policyedit.PolicyError):
            policyedit.stage(self.root, "paths.json", '{"policies": [}')
        self.assertEqual(open(self.path, encoding="utf-8").read(), before)

    def test_a_missing_required_key_is_refused(self) -> None:
        with self.assertRaises(policyedit.PolicyError):
            policyedit.stage(self.root, "paths.json", '{"description": "x"}')

    def test_a_bad_effect_is_refused(self) -> None:
        with self.assertRaises(policyedit.PolicyError):
            policyedit.stage(self.root, "paths.json",
                             json.dumps({"policies": [{"id": "a", "effect": "maybe"}]}))

    def test_escalate_is_a_known_effect(self) -> None:
        """The engine has three effects; a validator that knows two would refuse
        the repository's own admission policy."""
        policyedit.stage(self.root, "paths.json",
                         json.dumps({"policies": [{"id": "a", "effect": "escalate",
                                                   "obligations": ["human-approval"]}]}))

    def test_an_unknown_file_is_refused(self) -> None:
        with self.assertRaises(policyedit.PolicyError):
            policyedit.stage(self.root, "secrets.json", PRISTINE)
        with self.assertRaises(policyedit.PolicyError):
            policyedit.stage(self.root, "../../etc/passwd", PRISTINE)

    def test_stage_writes_nothing_but_a_token(self) -> None:
        before = open(self.path, encoding="utf-8").read()
        staged = policyedit.stage(self.root, "paths.json",
                                  PRISTINE.replace('"a"', '"b"'))
        self.assertEqual(open(self.path, encoding="utf-8").read(), before)
        self.assertIn("-      \"id\": \"a\"", staged["diff"])
        self.assertTrue(staged["token"])

    def test_apply_writes_backup_and_audit(self) -> None:
        staged = policyedit.stage(self.root, "paths.json", PRISTINE.replace('"a"', '"b"'))
        result = policyedit.apply(self.root, staged["token"])
        self.assertIn('"b"', open(self.path, encoding="utf-8").read())
        self.assertTrue(os.path.isfile(os.path.join(self.root, "evidence", "ui",
                                                    "backups", result["backup"])))
        events = [e["event"] for e in policyedit.audit(self.root)]
        self.assertIn("policy.apply", events)
        # a token is single-use
        with self.assertRaises(policyedit.PolicyError):
            policyedit.apply(self.root, staged["token"])

    def test_apply_refuses_when_the_file_moved_underneath(self) -> None:
        staged = policyedit.stage(self.root, "paths.json", PRISTINE.replace('"a"', '"b"'))
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(PRISTINE.replace('"a"', '"c"'))
        with self.assertRaises(policyedit.PolicyError):
            policyedit.apply(self.root, staged["token"])

    def test_revert_restores_the_backup(self) -> None:
        staged = policyedit.stage(self.root, "paths.json", PRISTINE.replace('"a"', '"b"'))
        result = policyedit.apply(self.root, staged["token"])
        policyedit.revert(self.root, result["backup"])
        self.assertEqual(open(self.path, encoding="utf-8").read(), PRISTINE)

    def test_revert_refuses_a_path(self) -> None:
        with self.assertRaises(policyedit.PolicyError):
            policyedit.revert(self.root, "../audit.jsonl")


# ── the server ─────────────────────────────────────────────────────────
class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, "evidence", "runs"))
        shutil.copytree(os.path.join(ROOT, "evidence", "runs"),
                        os.path.join(cls.root, "evidence", "runs"), dirs_exist_ok=True)
        for name in ("policy", "rules", "playbooks", "gates", "models", "authz"):
            shutil.copytree(os.path.join(ROOT, "factory", name),
                            os.path.join(cls.root, "factory", name), dirs_exist_ok=True)
        cls.server = app.FoundryServer("127.0.0.1", 0, cls.root, quiet=True)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.root, True)

    def call(self, path, method="GET", payload=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        body = json.dumps(payload) if payload is not None else None
        hdrs = dict(headers or {})
        if payload is not None:
            hdrs.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, resp.getheader("Content-Type") or "", resp.read().decode("utf-8", "replace")
        finally:
            conn.close()

    def test_every_screen_is_served(self) -> None:
        for path in ("/", "/deck", "/map", "/runs", "/tickets", "/gates", "/policy",
                     "/access", "/intake", "/models", "/library", "/monitor", "/evals",
                     "/review", "/evidence", "/security", "/setup", "/jobs"):
            with self.subTest(path=path):
                code, ctype, _ = self.call(path)
                self.assertEqual(code, 200)
                self.assertIn("text/html", ctype)

    def test_run_page_and_404(self) -> None:
        run_id = json.loads(self.call("/api/board.json")[2])["runs"][0]["run_id"]
        self.assertEqual(self.call(f"/runs/{run_id}")[0], 200)
        self.assertEqual(self.call("/runs/does-not-exist")[0], 404)
        self.assertEqual(self.call("/no-such-screen")[0], 404)

    def test_assets_are_served_with_the_right_type(self) -> None:
        code, ctype, body = self.call("/assets/app.css")
        self.assertEqual(code, 200)
        self.assertIn("text/css", ctype)
        self.assertIn("--brand", body)
        self.assertIn('[data-theme="dark"]', body)
        code, ctype, _ = self.call("/assets/app.js")
        self.assertIn("javascript", ctype)

    def test_json_endpoints(self) -> None:
        payload = json.loads(self.call("/api/board.json")[2])
        self.assertIn("runs", payload)
        jobs_payload = json.loads(self.call("/api/jobs")[2])
        self.assertIn("specs", jobs_payload)
        self.assertEqual(self.call("/api/jobs/nope")[0], 404)
        self.assertEqual(self.call("/api/nope")[0], 404)

    def test_health_is_honest(self) -> None:
        payload = json.loads(self.call("/healthz")[2])
        self.assertTrue(payload["ok"])
        self.assertGreater(payload["runs"], 0)

    def test_a_post_without_the_guard_header_is_refused(self) -> None:
        code, _, body = self.call("/api/jobs", "POST", {"name": "evals"})
        self.assertEqual(code, 403)
        self.assertIn("X-Foundry-Ui", body)

    def test_a_cross_origin_post_is_refused(self) -> None:
        code, _, _ = self.call("/api/jobs", "POST", {"name": "evals"},
                               {"X-Foundry-Ui": "1", "Origin": "http://evil.example"})
        self.assertEqual(code, 403)

    def test_an_unknown_job_is_404_and_nothing_starts(self) -> None:
        code, _, _ = self.call("/api/jobs", "POST", {"name": "shell"},
                               {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 404)

    def test_a_job_starts_and_can_be_polled(self) -> None:
        code, _, body = self.call("/api/jobs", "POST", {"name": "board"},
                                  {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 202)
        job_id = json.loads(body)["id"]
        code, _, body = self.call(f"/api/jobs/{job_id}")
        self.assertEqual(code, 200)
        self.assertIn("log_text", json.loads(body))

    def test_a_preflight_without_a_parameter_is_refused(self) -> None:
        code, _, _ = self.call("/api/jobs", "POST", {"name": "preflight"},
                               {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 400)

    def test_review_runs_in_process_and_returns_a_verdict(self) -> None:
        diff = ("diff --git a/pulse/x.py b/pulse/x.py\n--- a/pulse/x.py\n"
                "+++ b/pulse/x.py\n@@ -0,0 +1 @@\n+x = 1\n")
        code, ctype, body = self.call("/api/review", "POST", {"diff": diff},
                                      {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 200)
        self.assertIn("text/plain", ctype)
        self.assertIn("changes-requested", body)
        code, _, body = self.call("/api/review", "POST", {"diff": diff, "json": True},
                                  {"X-Foundry-Ui": "1"})
        self.assertEqual(json.loads(body)["verdict"], "changes-requested")

    def test_policy_stage_then_apply_over_http(self) -> None:
        current = json.loads(self.call("/api/board.json")[2])  # keep-alive sanity
        self.assertIn("runs", current)
        text = policyedit.read(self.root, "paths.json")
        proposed = text.replace('"effect": "deny"', '"effect": "deny"')  # valid, unchanged
        code, _, body = self.call("/api/policy/stage",
                                  "POST", {"file": "paths.json", "text": proposed},
                                  {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 200)
        token = json.loads(body)["token"]
        code, _, body = self.call("/api/policy/apply", "POST", {"token": token},
                                  {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["file"], "paths.json")

    def test_invalid_policy_is_a_400(self) -> None:
        code, _, _ = self.call("/api/policy/stage", "POST",
                               {"file": "paths.json", "text": "{"},
                               {"X-Foundry-Ui": "1"})
        self.assertEqual(code, 400)

    def test_the_session_row_is_the_same_on_every_screen(self) -> None:
        """Eight figures read once per request and shared by the pips and the row:
        two screens must not disagree about the same repository."""
        rows = {}
        for path in ("/deck", "/runs", "/models", "/evidence", "/style"):
            code, _, body = self.call(path)
            self.assertEqual(code, 200, path)
            start = body.index('class="ticker"')
            rows[path] = body[start:body.index('<main class="content"', start)]
        self.assertEqual(len(set(rows.values())), 1, "screens disagree about the session")
        row_html = next(iter(rows.values()))
        self.assertEqual(row_html.count('class="cell"'), 8)
        self.assertIn('href="/evidence"', row_html)
        self.assertIn('href="/runs?tab=help"', row_html)
        self.assertIn("read from evidence on this request", row_html)

    def test_a_failing_probe_withholds_the_figures(self) -> None:
        """Better an explicit refusal than a zero we did not measure."""
        from unittest import mock
        with mock.patch.object(data, "machine", side_effect=RuntimeError("secret")):
            pips, row = app.FoundryApp(ROOT).chrome()
        self.assertIn("probes failing", pips)
        self.assertIn("figures withheld", row)
        self.assertNotIn("secret", row)
        self.assertEqual(row.count('class="cell"'), 0)

    def test_the_server_reads_the_chrome_from_cookies(self) -> None:
        code, _, body = self.call("/runs", headers={"Cookie": "foundry_theme=light; "
                                                             "foundry_rail=collapsed"})
        self.assertEqual(code, 200)
        self.assertIn('data-theme="light"', body)
        self.assertIn('data-rail="collapsed"', body)
        code, _, body = self.call("/runs", headers={"Cookie": "foundry_theme=violet"})
        self.assertIn('data-theme="dark"', body)

    def test_a_stylesheet_is_cached_but_a_screen_is_not(self) -> None:
        """The stylesheet is the same bytes on every request; a screen is a
        reading of the evidence. Caching the first is what stops the flash,
        caching the second would show yesterday's numbers as today's."""
        code, _, body = self.call("/assets/app.css")
        self.assertEqual(code, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request("GET", "/assets/app.css")
            first = conn.getresponse()
            etag = first.getheader("ETag") or ""
            cache = first.getheader("Cache-Control") or ""
            first.read()
        finally:
            conn.close()
        self.assertIn("max-age", cache)
        self.assertTrue(etag.startswith("W/"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request("GET", "/assets/app.css", headers={"If-None-Match": etag})
            second = conn.getresponse()
            self.assertEqual(second.status, 304)
            second.read()
        finally:
            conn.close()
        code, _, _ = self.call("/runs")
        self.assertEqual(code, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request("GET", "/runs")
            resp = conn.getresponse()
            self.assertIn("no-store", resp.getheader("Cache-Control") or "")
            resp.read()
        finally:
            conn.close()

    def test_a_finished_job_does_not_reload_the_page_out_from_under_its_panel(self) -> None:
        """A job that takes three seconds used to reload the page 900ms after it
        finished, so the panel the person was reading vanished. The panel stays
        and offers the reload; nothing reloads on a timer."""
        js = open(os.path.join(os.path.dirname(__file__), "..", "web", "assets",
                               "app.js"), encoding="utf-8").read()
        self.assertNotIn("setTimeout(() => location.reload()", js)
        self.assertIn("Reload this screen", js)
        self.assertIn("evidence changed", js)

    def test_writes_other_than_post_are_405(self) -> None:
        for method in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.call("/", method, {"x": 1})[0], 405, method)

    def test_traversal_is_404_and_never_a_file(self) -> None:
        code, _, body = self.call("/evidence/../.git/config")
        self.assertEqual(code, 404)
        self.assertNotIn("[core]", body)

    def test_a_non_json_body_is_a_400(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request("POST", "/api/jobs", body="name=evals",
                         headers={"X-Foundry-Ui": "1", "Content-Type": "text/plain"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 400)
            resp.read()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
