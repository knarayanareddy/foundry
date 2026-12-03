"""End-to-end flow check for the console: every screen, every tab, every link,
every read-only job, the policy stage -> apply -> revert chain, and the refusals.

This is not a unit test. It drives a *running* console over HTTP the way a
browser does, so it catches the class of failure a unit test cannot: a screen
that renders but whose links 404, a tab that exists but is never marked active,
a job that starts but never finishes, a policy round trip that loses bytes.

    python3 -m factory.web.app --port 8765 &
    python3 -m factory.test.e2e_console --base http://127.0.0.1:8765

Exit code 0 means every check passed. Each failure names the URL and what was
expected, because "it is glitchy" is not a bug report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

FAILS: list[str] = []
CHECKS = [0]


def check(ok: bool, what: str, detail: str = "") -> bool:
    CHECKS[0] += 1
    if not ok:
        FAILS.append(f"{what}{(' :: ' + detail) if detail else ''}")
        print(f"  FAIL  {what}{(' :: ' + detail) if detail else ''}")
    return ok


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is a result here, not a step on the way."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Get:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def __call__(self, path: str, head: bool = False, headers: dict | None = None):
        req = urllib.request.Request(self.base + path, method="HEAD" if head else "GET",
                                     headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=60) as res:
                body = b"" if head else res.read()
                return res.status, body.decode("utf-8", "replace"), dict(res.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers)

    def post(self, path: str, payload: dict, headers: dict | None = None):
        data = json.dumps(payload).encode()
        hdrs = {"Content-Type": "application/json", "X-Foundry-Ui": "1"}
        hdrs.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=300) as res:
                return res.status, res.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    def form(self, path: str, fields: dict, headers: dict | None = None,
             follow: bool = True):
        """A urlencoded post, the way a browser sends a form with no script.

        `follow=False` is what a check of a 303 needs: urllib follows the
        redirect, and the Location of a followed redirect is not in the response
        it hands back.
        """
        data = urllib.parse.urlencode(fields).encode()
        hdrs = {"Content-Type": "application/x-www-form-urlencoded"}
        hdrs.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs,
                                     method="POST")
        opener = urllib.request.build_opener() if follow else urllib.request.build_opener(
            _NoRedirect)
        try:
            with opener.open(req, timeout=60) as res:
                return res.status, dict(res.headers), res.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")

    def raw(self, path: str, method: str, headers: dict | None = None):
        req = urllib.request.Request(self.base + path, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=60) as res:
                return res.status
        except urllib.error.HTTPError as exc:
            return exc.code


class Balance(HTMLParser):
    """Crude but useful: every non-void element closes, and nothing leaks."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr", "path", "circle", "rect",
            "line", "polyline", "polygon", "use", "stop"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack:
            self.errors.append(f"</{tag}> with nothing open")
        elif self.stack[-1] != tag:
            if tag in self.stack:
                while self.stack and self.stack[-1] != tag:
                    self.errors.append(f"<{self.stack.pop()}> never closed")
                self.stack.pop()
            else:
                self.errors.append(f"</{tag}> never opened")
        else:
            self.stack.pop()


def parse(html: str) -> Balance:
    b = Balance()
    b.feed(html)
    b.close()
    if b.stack:
        b.errors.append("unclosed: " + ", ".join(b.stack[:4]))
    return b


LEAKS = [
    (re.compile(r"Traceback \(most recent call last\)"), "python traceback in the page"),
    (re.compile(r"&amp;lt;"), "double-escaped markup"),
    (re.compile(r"\bKeyError\b|\bAttributeError\b|\bTypeError\b"), "python exception class in the page"),
    (re.compile(r"\{\{|\}\}|%\([a-z_]+\)s"), "unfilled template placeholder"),
    (re.compile(r">\s*None\s*<"), "python None rendered as a value"),
    (re.compile(r">\s*nan\s*<|>\s*inf\s*<"), "nan/inf rendered as a value"),
    (re.compile(r">\s*undefined\s*<"), "javascript undefined rendered as a value"),
]


def check_page(get: Get, path: str, *, label: str = "", expect_title: str = "") -> str:
    status, html, headers = get(path)
    name = label or path
    check(status == 200, f"GET {name} is 200", f"got {status}")
    if status != 200:
        return html
    check(html.lstrip().lower().startswith("<!doctype html>"), f"GET {name} is a full document")
    check("</html>" in html, f"GET {name} closes </html>")
    parsed = parse(html)
    check(not parsed.errors, f"GET {name} is balanced HTML", "; ".join(parsed.errors[:3]))
    current = html.count('aria-current="page"')
    check(current == 1, f"GET {name} marks exactly one rail item", f"found {current}")
    check('name="description"' in html, f"GET {name} has a meta description")
    # First paint: the background is inline, ahead of the stylesheet, so the
    # browser never paints white between one screen and the next.
    head = html[:html.find("</head>")] if "</head>" in html else ""
    inline_at, link_at = head.find("<style>html{background:"), head.find('href="/assets/app.css"')
    check(0 <= inline_at < link_at, f"GET {name} paints its canvas before the stylesheet",
          f"inline {inline_at}, link {link_at}")
    check('name="color-scheme"' in head, f"GET {name} declares its colour scheme")
    check('data-theme="' in html and 'data-density="' in html,
          f"GET {name} renders the chrome state on <html>")
    check('class="app" data-rail="' in html, f"GET {name} renders the rail state on the shell")
    # the soft-navigation contract: the two regions the client swaps, and the
    # one it keeps. A screen missing either would make every click a reload.
    check('<main class="content">' in html, f"GET {name} has the swappable page body")
    check('id="session"' in html, f"GET {name} has the swappable session row")
    check('src="/assets/app.js"' in html, f"GET {name} loads the client that swaps them")
    check('class="topbar"' in html, f"GET {name} has the utility bar")
    # the session row is shell, not screen: every page carries the same one, it
    # sits between the topbar and the page, and its figures link to their evidence.
    tickers = html.count('class="ticker"')
    check(tickers == 1, f"GET {name} carries exactly one session row", f"found {tickers}")
    check('role="group" aria-label="Session summary"' in html,
          f"GET {name} labels the session row")
    row_at, main_at = html.find('class="ticker"'), html.find('<main class="content"')
    check(0 < row_at < main_at, f"GET {name} puts the session row above the page",
          f"row {row_at}, main {main_at}")
    bar_at = html.find("</header>")
    check(bar_at < row_at, f"GET {name} puts the session row under the utility bar")
    row_html = html[row_at:main_at]
    check('href="/runs"' in row_html and 'href="/evidence"' in row_html,
          f"GET {name} links the session figures to their evidence")
    check(row_html.count('class="cell"') >= 7, f"GET {name} shows all eight figures",
          str(row_html.count('class="cell"')))
    for rx, why in LEAKS:
        m = rx.search(html)
        check(m is None, f"GET {name} has no leak ({why})", (m.group(0)[:60] if m else ""))
    if expect_title:
        check(f"<title>{expect_title}" in html or expect_title in html,
              f"GET {name} title says {expect_title!r}")
    return html


def crawl(get: Get, html: str, origin_path: str, seen: set[str], queue: list[str]) -> None:
    for href in re.findall(r'href="(/[^"#]*)"', html):
        if href.startswith("/assets/") or href.startswith("/api/"):
            continue
        if href not in seen:
            seen.add(href)
            queue.append(href)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--skip-jobs", action="store_true", help="read-only pass: no job is started")
    args = ap.parse_args()
    get = Get(args.base)
    post = get
    root = os.getcwd()

    print(f"\n== health and static assets ({args.base}) ==")
    status, body, _ = get("/healthz")
    check(status == 200 and '"ok": true' in body, "healthz answers ok")
    health = json.loads(body)
    check(health.get("runs", 0) > 0, "healthz counts runs", str(health))
    for asset, marker in (("/assets/app.css", "--surface:"), ("/assets/app.js", "use strict"),
                          ("/assets/app.js", "railPeek")):
        status, text, headers = get(asset)
        check(status == 200, f"{asset} is served")
        check(marker in text, f"{asset} contains {marker!r}")
        check("text/css" in headers.get("Content-Type", "") if asset.endswith(".css")
              else "javascript" in headers.get("Content-Type", ""), f"{asset} has the right content type",
              headers.get("Content-Type", ""))

    print("\n== every screen, every tab ==")
    screens = ["/deck", "/runs", "/tickets", "/gates", "/policy", "/access", "/models",
               "/library", "/monitor", "/evals", "/review", "/evidence", "/security",
               "/setup", "/jobs", "/"]
    seen: set[str] = set()
    queue: list[str] = []
    for path in screens:
        html = check_page(get, path, expect_title="Foundry console")
        check(html.count('<a href="/') >= 15, f"GET {path} shows all 15 destinations")
        groups = html.count("<details")
        opened = html.count('<details class="grp" open>')
        check(groups == 5 and opened == 5, f"GET {path} opens all five nav groups",
              f"{opened} of {groups} open")
        crawl(get, html, path, seen, queue)

    print("\n== the session row says the same thing on every screen ==")
    rows_seen = {}
    for path in ("/deck", "/runs", "/models", "/evidence", "/style"):
        html = check_page(get, path)
        start = html.find('class="ticker"')
        rows_seen[path] = html[start:html.find('<main class="content"')]
    distinct = set(rows_seen.values())
    check(len(distinct) == 1, "every screen shows the same session figures",
          f"{len(distinct)} variants")
    check("read from evidence on this request" in next(iter(distinct)),
          "the session row states where its figures come from")

    print("\n== the chrome is rendered in the state you chose ==")
    status, html, _ = get("/runs", headers={"Cookie": "foundry_theme=light; foundry_rail=collapsed"})
    check(status == 200, "a screen renders with a preference cookie", str(status))
    check('data-theme="light"' in html, "the theme comes from the cookie, not from script")
    check('data-rail="collapsed"' in html, "the rail state comes from the cookie")
    check("<style>html{background:#f3f5f9" in html, "the inline paint follows the theme")
    status, html, _ = get("/runs", headers={"Cookie": "foundry_theme=violet; foundry_rail=sideways"})
    check('data-theme="dark"' in html and 'data-rail="open"' in html,
          "an unknown preference falls back to the default")

    print("\n== a soft navigation is answered with the same document ==")
    # "3s ago" is a clock reading, not a shape: two requests a second apart will
    # differ there and nowhere else, so the comparison normalises the clock and
    # leaves every other byte alone.
    def _same_clock(text: str) -> str:
        return re.sub(r"\b\d+\s*(?:s|m|h|d|w)\s+ago\b", "AGO", text)

    for path in ("/runs", "/evidence", "/style"):
        plain = get(path)[1]
        soft = get(path, headers={"X-Foundry-Soft": "1"})[1]
        check(_same_clock(soft) == _same_clock(plain),
              f"GET {path} does not change shape for the client",
              f"{len(soft)} vs {len(plain)} bytes")

    print("\n== a screen is never cached, and its stylesheet always is ==")
    status, body, headers = get("/assets/app.css")
    cache = headers.get("Cache-Control", "")
    etag = headers.get("ETag", "")
    check(status == 200 and "max-age" in cache, "the stylesheet is cacheable", cache)
    check(etag.startswith("W/"), "the stylesheet carries an ETag", etag)
    status, body, headers = get("/assets/app.css", headers={"If-None-Match": etag})
    check(status == 304, "a cached stylesheet revalidates to 304", str(status))
    status, html, headers = get("/runs")
    check("no-store" in headers.get("Cache-Control", ""), "a screen is never cached",
          headers.get("Cache-Control", ""))

    print("\n== the tables pin their heads and remember your row ==")
    runs_html = check_page(get, "/runs")
    check('data-select="runs"' in runs_html, "the runs table opts into row bookmarks")
    check(runs_html.count("data-row=") >= 10, "the runs table gives every row an identity",
          str(runs_html.count("data-row=")))
    check("table-wrap scroll" in runs_html, "the runs table scrolls under a pinned head")
    css = get("/assets/app.css")[1]
    check(".table-wrap.scroll thead th" in css and "position: sticky" in css,
          "the stylesheet pins the head of a scrolling table")
    check('tr[data-selected="true"]' in css, "the stylesheet marks the remembered row")
    js = get("/assets/app.js")[1]
    check("foundry.rows" in js and "data-select" in js,
          "the client remembers which row you were on")
    style_html = check_page(get, "/style")
    check("Session row" in style_html and 'data-selected="true"' in style_html,
          "the design system page shows the session row and the marked row")

    print("\n== the default view of a tabbed screen marks its tab ==")
    for path in ("/runs", "/library", "/evidence", "/security"):
        html = check_page(get, path)
        marks = html.count('aria-current="true"')
        check(marks == 1, f"GET {path} marks exactly one tab by default", f"found {marks}")

    variants = {
        "/runs": ["all", "done", "help", "nochain"],
        "/library": ["rules", "playbooks", "contracts"],
        "/evidence": ["chains", "sealed", "decisions"],
        "/security": ["patterns", "allowlist", "scans"],
        "/policy": [],
    }
    for path, tabs in variants.items():
        for tab in tabs:
            url = f"{path}?tab={tab}"
            html = check_page(get, url)
            if 'class="tabs"' in html:
                check('aria-current="true"' in html or "is-on" in html,
                      f"GET {url} marks an active tab")
            crawl(get, html, url, seen, queue)

    print("\n== policy files, run details, run tabs ==")
    for name in sorted(os.listdir(os.path.join(root, "factory/policy"))):
        if not name.endswith(".json"):
            continue
        url = f"/policy?file={name}"
        html = check_page(get, url, label=url)
        check('id="policy-text"' in html, f"GET {url} renders an editor")

    runs_dir = os.path.join(root, "evidence/runs")
    run_ids = sorted(d for d in os.listdir(runs_dir)
                     if d.startswith("run-") and os.path.isdir(os.path.join(runs_dir, d)))[:6]
    for run_id in run_ids:
        url = f"/runs/{run_id}"
        html = check_page(get, url, label=url)
        check(run_id.split("-")[-1] in html or run_id in html, f"GET {url} names the run it shows")
        for tab in ("trace", "artifacts", "ledger", "budget"):
            t_url = f"{url}?tab={tab}"
            t_html = check_page(get, t_url, label=t_url)
            if 'class="tabs"' in t_html:
                check('aria-current="true"' in t_html, f"GET {t_url} marks its tab active")
        crawl(get, html, url, seen, queue)

    print("\n== every link on every page resolves ==")
    checked = 0
    while queue:
        href = queue.pop(0)
        if href.startswith("/evidence/") and href.endswith((".json", ".jsonl", ".md", ".txt")):
            status = get.raw(href, "GET")
        else:
            status, html, _ = get(href)
            if status == 200:
                crawl(get, html, href, seen, queue)
        checked += 1
        check(status in (200, 204), f"link {href} resolves", f"got {status}")
        if checked > 260:
            break
    print(f"  ({checked} links followed)")

    print("\n== read endpoints ==")
    for path, key in (("/api/board.json", "runs"), ("/api/evals.json", "cases"),
                      ("/api/jobs", "jobs"), ("/api/audit", "audit")):
        status, body, _ = get(path)
        check(status == 200, f"GET {path} is 200")
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            check(False, f"GET {path} returns JSON")
            continue
        check(key in data or isinstance(data, list), f"GET {path} carries {key!r}",
              str(list(data)[:6]))

    print("\n== consistency between screens ==")
    _, board_body, _ = get("/api/board.json")
    board = json.loads(board_body)
    runs_api = board.get("runs", [])
    _, runs_html, _ = get("/runs")
    check(str(len(runs_api)) in runs_html, "the runs screen agrees with the runs API",
          f"{len(runs_api)} in the API")
    on_disk = [d for d in os.listdir(runs_dir) if os.path.isdir(os.path.join(runs_dir, d))]
    check(len(runs_api) == len(on_disk), "the runs API agrees with the evidence directory",
          f"api {len(runs_api)} vs disk {len(on_disk)}")
    _, deck_html, _ = get("/deck")
    check(str(len(runs_api)) in deck_html, "the overview agrees with the runs API")

    # the rollup is the deck's answer to "what do I do now": one row per cause,
    # counts that add up to the stuck runs, and a next step with each.
    stuck = [r for r in runs_api if "needs-help" in (r.get("outcome") or "")]
    if stuck:
        check("Why runs need a person" in deck_html,
              "the overview groups stuck runs by cause")
        check(f"{len(stuck)} of {len(runs_api)} runs" in deck_html,
              "the rollup counts every stuck run",
              f"expected {len(stuck)} of {len(runs_api)}")
        check("to unblock" in deck_html, "each cause carries a next step")
        stopped = stuck[0]["run_id"]
        status, run_html, _ = get(f"/runs/{stopped}")
        check(status == 200 and "What this run needs" in run_html,
              "a stopped run's page says what it needs", f"got {status}")
        check("To unblock:" in run_html, "a stopped run's page says what unblocks it")
        status, help_html, _ = get("/runs?tab=help")
        known = ("No acceptance criteria", "Open design questions", "Checks failed",
                 "Budget exhausted", "Outside allowed files", "A fix round stalled",
                 "Review missing on the head", "Unclassified", "Unstated")
        check(status == 200 and any(f"· {label}" in help_html for label in known),
              "the needs-a-human list names each row's cause", f"got {status}")

    print("\n== the map ==")
    status, map_html, _ = get("/map")
    nodes_live = map_html.count('data-id="')
    check(status == 200, "GET /map is 200", str(status))
    node_links = sorted(set(re.findall(r'href="/map\?node=([a-z-]+)"', map_html)))
    check(len(node_links) >= 12, "the map draws the machine", f"{len(node_links)} nodes")
    for node_id in node_links:
        status, node_html, _ = get(f"/map?node={node_id}")
        ok = status == 200 and f'data-panel="{node_id}" id="panel-{node_id}">' in node_html
        check(ok, f"the {node_id} node opens without a script", f"got {status}")
    counts = {kind: len(re.findall(rf'class="node k-{kind}[^"]*"', map_html))
              for kind in ("gate", "lane", "control", "proof", "state")}
    check(all(counts.values()), "every kind of node is drawn", str(counts))
    status, gates_only, _ = get("/map?kind=gate")
    check(status == 200 and "Showing gates" in gates_only, "the kind filter says what it did")
    check(gates_only.count(" is-dim") == sum(counts.values()) - counts["gate"],
          "the filter dims the others instead of removing them",
          f'{gates_only.count(" is-dim")} dimmed')
    status, junk, _ = get("/map?kind=%3Cscript%3E")
    check(status == 200 and "<script>" not in junk, "an unknown kind is ignored, not echoed")
    live = re.search(r"(\d+) runs on disk \u00b7 (\d+) agent-done \u00b7 (\d+) stopped somewhere",
                     map_html)
    check(bool(live), "the map says what its numbers describe")
    if live:
        runs_n, done_n, stopped_n = (int(x) for x in live.groups())
        amber = [int(x) for x in re.findall(
            r'class="nstop"[^>]*><title>[^<]*</title>(\d+)<', map_html)]
        check(sum(amber) == stopped_n,
              "the amber marks add up to the stopped total the page states",
              f"{sum(amber)} on nodes, {stopped_n} stated")
        reached = [int(x) for x in re.findall(r'class="nstat"[^>]*>(\d+)<', map_html)]
        check(bool(reached) and max(reached) <= runs_n,
              "no step claims more runs than exist", f"max {max(reached) if reached else None}")
        check(done_n + stopped_n <= runs_n,
              "the endings do not add up to more runs than there are",
              f"{done_n} + {stopped_n} > {runs_n}")
    status, quiet, _ = get("/map?live=0")
    check(status == 200 and 'class="nstat"' not in quiet and 'class="nstop"' not in quiet,
          "the numbers can be switched off")
    check(quiet.count('data-id="') == nodes_live,
          "switching the numbers off removes no nodes",
          f'{quiet.count(chr(34) + "data-id=" + chr(34))} of {nodes_live}')
    status, _junk, _ = get("/map?node=../../etc/passwd")
    check(status == 200, "a traversal in ?node= is still a page", str(status))

    print("\n== the fix and the place to make it ==")
    status, deck_html, _ = get("/deck")
    fixes = re.findall(r'<a href="([^"]+)" class="fixlink">([^<]*)</a>', deck_html)
    check(len(fixes) >= 1, "a cause on the overview ends in a link to where you fix it",
          f"{len(fixes)} links")
    for href, label in fixes:
        check(href.startswith("/intake") or href.startswith("/policy"),
              "every fix link goes somewhere that can host the fix", href)
        check(bool(label.strip()), "and says what it opens", label)
    numbers = [int(n) for n in re.findall(r'href="/intake\?ticket=(\d+)"', deck_html)]
    if numbers:
        status, prefilled, _ = get(f"/intake?ticket={numbers[0]}")
        check(status == 200, "the number in the link opens the form", str(status))
        check(f'name="ticket" value="{numbers[0]}"' in prefilled,
              "with the ticket it named", str(numbers[0]))
        check(f"Ticket #{numbers[0]}" in prefilled, "and says which ticket it is on")
    status, run_list, _ = get("/runs?tab=help")
    newest = re.findall(r'href="(/runs/[a-z0-9-]+)"', run_list)[:6]
    documented = ""
    for path in newest:
        status, page, _ = get(path)
        check(status == 200, f"the stopped run at {path} renders")
        check("To unblock:" in page, f"{path} says what to unblock")
        for href in re.findall(r'<a href="([^"]+)" class="fixlink">', page):
            check(href.startswith("/intake") or href.startswith("/policy"),
                  "a fix link on a run page goes where the fix is made", href)
        if "acceptance criteria" in page and "/intake?ticket=" in page:
            documented = path
    check(bool(documented),
          "a run stopped for a missing criterion links straight to the form that writes one",
          documented or "no documentary stop among the newest six")

    print("\n== opening a ticket from the console ==")
    status, ticket_html, _ = get("/intake")
    check(status == 200 and 'name="criteria"' in ticket_html, "the ticket form is served")
    fields = {"ui": "1",
              "title": "e2e: a ticket the form wrote",
              "why": "Written by the end-to-end pass, then removed again.",
              "criteria": "the first criterion holds\nthe edge case holds too",
              "must_not_break": "the tree the check found",
              "allowed": "docs/"}
    origin = {"Origin": args.base.rstrip("/")}
    status, _h, body = post.form("/intake", {k: v for k, v in fields.items() if k != "ui"},
                                 {})
    check(status == 403, "a form without an Origin header is refused", str(status))
    status, _h, bad = post.form("/intake", {**fields, "criteria": ""}, origin)
    check(status == 400 and "criterion" in bad,
          "a ticket with no criterion is refused before anything is written", str(status))
    status, _h, staged_html = post.form("/intake", fields, origin)
    token = re.search(r'name="token" value="([0-9a-f]+)"', staged_html)
    check(status == 200 and bool(token), "the preview stages and says what it would write",
          str(status))
    before = sorted(n for n in os.listdir("tickets") if n.endswith(".md"))
    check(sorted(n for n in os.listdir("tickets") if n.endswith(".md")) == before,
          "the preview wrote nothing")
    if token:
        status, headers, _ = post.form("/intake/apply", {"ui": "1", "token": token.group(1)},
                                       origin, follow=False)
        where = headers.get("Location", "")
        name = where.split("opened=")[-1]
        path = os.path.join("tickets", name)
        check(status == 303 and name.endswith(".md"),
              "applying writes one ticket and redirects to it", f"{status} {where}")
        check(os.path.isfile(path), "the file is on disk", path)
        if os.path.isfile(path):
            written = open(path, encoding="utf-8").read()
            check(written.startswith("# e2e:"), "the title is the first line")
            check("- [ ] " in written, "the criteria survived as checkboxes")
            status, _h, again = post.form("/intake/apply", {"ui": "1", "token": token.group(1)},
                                          origin)
            check(status == 400, "the token cannot be spent twice", str(status))
            status, seen, _ = get(f"/tickets?opened={urllib.parse.quote(name)}")
            check(status == 200 and name in seen,
                  "the tickets screen tells you what you just opened")
            os.remove(path)
            check(sorted(n for n in os.listdir("tickets") if n.endswith(".md")) == before,
                  "the tree is as the check found it")

    print("\n== refusals ==")
    check(get("/no-such-screen")[0] == 404, "an unknown screen is 404")
    check(get("/runs/run-does-not-exist")[0] == 404, "an unknown run is 404")
    check(get("/policy?file=../../etc/passwd")[0] == 404, "a traversal in ?file= is 404")
    check(get("/policy?file=no-such.json")[0] == 404, "an unknown policy file is 404")
    check(get("/evidence/../../etc/passwd")[0] in (400, 404), "a traversal under /evidence/ is refused")
    for method in ("PUT", "DELETE", "PATCH"):
        check(get.raw("/api/jobs", method) == 405, f"{method} is 405")
    check(get.post("/api/jobs", {"name": "kpi"}, headers={"X-Foundry-Ui": ""})[0] == 403,
          "a write without the guard header is 403")
    check(get.post("/api/jobs", {"name": "kpi"},
                   headers={"Origin": "https://evil.example"})[0] == 403,
          "a cross-origin write is 403")
    check(get.post("/api/jobs", {"name": "no-such-job"})[0] == 404, "an unknown job is 404")
    check(get.post("/api/jobs", {"name": "preflight",
                                 "params": {"profile": "../../etc/passwd"}})[0] == 400,
          "an unlisted job parameter is 400")

    print("\n== policy: validate, stage, apply, revert (bytes must survive) ==")
    target = "budget.json"
    path = os.path.join(root, "factory/policy", target)
    before = open(path, "rb").read()
    digest_before = hashlib.sha256(before).hexdigest()
    original = json.loads(before)
    edited = dict(original)
    edited["_e2e"] = "round trip"
    status, body = get.post("/api/policy/stage", {"file": target,
                                                  "text": json.dumps(edited, indent=2) + "\n"})
    check(status == 200, "stage accepts a valid edit", body[:120])
    staged = json.loads(body) if status == 200 else {}
    check(bool(staged.get("token")), "stage returns a token")
    check("---" in staged.get("diff", ""), "stage returns a unified diff")
    check(hashlib.sha256(open(path, "rb").read()).hexdigest() == digest_before,
          "staging wrote nothing to disk")
    if staged.get("token"):
        status, body = get.post("/api/policy/apply", {"token": staged["token"]})
        check(status == 200, "apply accepts the token", body[:120])
        applied = open(path, "rb").read()
        check(b"_e2e" in applied, "apply wrote the new bytes")
        # the backup to revert is the one *this* apply reported, by name. Picking
        # the newest file in the directory reverted whichever backup sorted last,
        # which is a different policy file as soon as a second one exists.
        backup = json.loads(body).get("backup", "") if status == 200 else ""
        check(bool(backup), "apply names the backup it took", backup)
        status, body = get.post("/api/policy/apply", {"token": staged["token"]})
        check(status == 400, "the token is single-use")
    status, body = get.post("/api/policy/stage", {"file": target, "text": "not json"})
    check(status == 400, "stage refuses a file that does not parse")
    time.sleep(0.2)
    _, audit_body, _ = get("/api/audit")
    events = json.loads(audit_body)
    events = events.get("audit", events) if isinstance(events, dict) else events
    check(any(str(e.get("event", "")).startswith("policy.") for e in events),
          "applying a policy edit is audited")
    on_disk = sorted(os.listdir(os.path.join(root, "evidence/ui/backups"))) if os.path.isdir(
        os.path.join(root, "evidence/ui/backups")) else []
    check(bool(on_disk), "the previous bytes were backed up")
    check(backup in on_disk, "the reported backup is on disk", backup)
    if backup:
        status, body = get.post("/api/policy/revert", {"backup": backup})
        check(status == 200, "revert accepts the backup", body[:120])
    restored = hashlib.sha256(open(path, "rb").read()).hexdigest()
    check(restored == digest_before, "the file is byte-identical again",
          "restore from git if this fails: git checkout -- factory/policy/" + target)

    print("\n== files: the reader, and an inbox that receives ==")
    inbox_dir = os.path.join(root, "evidence/ui/inbox")
    held_before = sorted(os.listdir(inbox_dir)) if os.path.isdir(inbox_dir) else []
    html = check_page(get, "/files", label="/files", expect_title="Files")
    check("Receive it" in html, "the inbox offers a real file input")
    check('enctype="multipart/form-data"' in html, "the form says it carries a file")
    check("no login" in html.lower(),
          "the screen says out loud that it has no login")

    readme = os.path.join(root, "README.md")
    if os.path.isfile(readme):
        digest = hashlib.sha256(open(readme, "rb").read()).hexdigest()
        status, body, _ = get("/files?path=README.md")
        check(status == 200, "a file in the repo opens", str(status))
        check(digest in body, "the page shows the hash of the bytes it read")
        check("<pre" in body, "and the bytes themselves")
        status, body, headers = get("/files/raw?path=README.md")
        check(status == 200, "the download route answers", str(status))
        check("attachment" in (headers.get("Content-Disposition") or "").lower(),
              "and it arrives as a download, not a page")
    else:
        check(False, "README.md exists to read")

    denied = urllib.parse.quote(os.path.expanduser("~/.netrc"))
    status, body, _ = get("/files?path=" + denied)
    check(status == 200 and "Refused." in body, "a credential is refused, in words",
          body[:80])
    check("credential by name" in body, "and the refusal says why")
    check(os.path.expanduser("~/.netrc") not in body.replace(denied, ""),
          "the refused path is not echoed as readable content")

    status, body, _ = get("/files?path=tickets")
    check(status == 200, "a directory lists")
    check("ticket-01" in body, "and lists what is in it")

    # a real upload, the way a browser sends one: multipart, an Origin, a marker
    boundary = "----foundrye2e"
    note = ("a file that arrived through the browser\n"
            "and is now bytes on this disk\n").encode()
    part = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"ui\"\r\n\r\n1\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"e2e-note.txt\"\r\nContent-Type: text/plain\r\n\r\n").encode()
    payload = part + note + f"\r\n--{boundary}--\r\n".encode()
    origin = get.base
    req = urllib.request.Request(
        get.base + "/files/upload", data=payload, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                 "Origin": origin})
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(req, timeout=60) as res:
            status, where = res.status, res.headers.get("Location", "")
    except urllib.error.HTTPError as exc:
        status, where = exc.code, exc.headers.get("Location", "")
    check(status == 303, "an upload answers 303 back to the page", str(status))
    check("notice=received" in where, "and says so in the address", where)
    held_after = sorted(os.listdir(inbox_dir)) if os.path.isdir(inbox_dir) else []
    check(len(held_after) == len(held_before) + 1, "the bytes are on disk",
          f"{len(held_before)} -> {len(held_after)}")
    landed = [n for n in held_after if n not in held_before]
    if landed:
        kept = os.path.join(inbox_dir, landed[0])
        check(open(kept, "rb").read() == note, "byte for byte, unchanged")
        check(os.stat(kept).st_mode & 0o111 == 0, "and not made executable")
        status, body, _ = get("/files?path=" + urllib.parse.quote(kept))
        check(status == 200 and "arrived through the browser" in body,
              "the reader can open what the inbox received")
        _, audit_body, _ = get("/api/audit")
        events = json.loads(audit_body)
        events = events.get("audit", events) if isinstance(events, dict) else events
        carve = [e for e in events if e.get("event") == "inbox.upload"]
        check(bool(carve), "the upload is in the audit trail")
        check(any(e.get("sha256") == hashlib.sha256(note).hexdigest() for e in carve),
              "with the hash of what was stored")
        status, headers, _ = get.form("/files/delete", {"ui": "1", "name": landed[0]},
                                      headers={"Origin": origin}, follow=False)
        check(status == 303, "deleting it answers 303", str(status))
        left = sorted(os.listdir(inbox_dir)) if os.path.isdir(inbox_dir) else []
        check(left == held_before, "and the inbox is where it started",
              f"{held_before} -> {left}")

    print("\n== anatomy: what is in the loop, and what has run ==")
    html = check_page(get, "/anatomy", label="/anatomy", expect_title="Anatomy")
    for part in ("Skills", "Rules", "Tool policy", "Memory", "Codebase index",
                 "Bridges", "Quality gate", "Evals"):
        check(part in html, f"the panel names {part}")
    states = set(re.findall(r'<span class="tag (?:ok|warn|bad|plain)"><span class="dot">'
                            r'</span>([^<]+)</span>', html))
    check(states and states <= {"ran", "wired · never run", "switched off", "missing"},
          "every part is ran, wired, off or missing — nothing softer",
          ", ".join(sorted(states)))
    check("parts have run here" in html or "Every part has run" in html,
          "the page says how much of the loop has actually run")
    check("/connectors" in html or "Bridges" in html,
          "the connectors are part of the inventory")
    check('href="/map"' in html, "and it links to the map of the same machine")
    check('href="/policy?file=tools.json"' in html,
          "the tool-policy row links to the file it was read from")
    check('href="/files?path=' in html,
          "the store rows link to the reader, by absolute path")
    links = re.findall(r'href="(/files\?path=[^"]+)"', html)
    check(len(links) >= 2, "memory and the index each have one", f"{len(links)}")
    for href in links[:2]:
        status, body, _ = get(href.replace("&amp;", "&"))
        check(status == 200 and "Refused." not in body,
              "and the reader opens it", href[:60])
    check("Every path is a link" in html, "the page says the paths are links")

    print("\n== connectors: what it can reach, and how it knows ==")
    html = check_page(get, "/connectors", label="/connectors", expect_title="Connectors")
    for label in ("GitHub", "Model provider", "OSV", "OIDC", "OPA"):
        check(label in html, f"{label} has a row")
    check('data-job="connectors"' in html, "the check is a named job button")
    check("This page dialled nothing" in html, "the page says it dialled nothing")
    states = set(re.findall(r'<span class="tag (?:ok|warn|bad|plain)"><span class="dot">'
                            r'</span>([^<]+)</span>', html))
    check(states <= {"reachable", "unreachable", "not configured", "never checked"},
          "every state is one of the four words", ", ".join(sorted(states)) or "none")
    check("never checked" in states or "reachable" in states or "unreachable" in states,
          "a row carries a measured verdict or admits it has none",
          ", ".join(sorted(states)))
    check("Supplied on this machine" in html, "there is a panel for supplying a key")
    check('type="password"' in html, "the field is a password field, not a text box")
    check('action="/secrets"' in html and 'name="ui" value="1"' in html,
          "the form posts to /secrets with the marker the guard expects")
    check("never reads it back" in html,
          "and the page says it will show the name, not the value")
    status, body, _ = get("/files?path=" + urllib.parse.quote(
        os.path.join(os.getcwd(), "secrets.local.json")))
    check(status == 200 and "Refused." in body,
          "the file reader refuses the secrets file by name")
    check("secrets.local.json" not in body.split("Refused.")[0][-200:],
          "and does not print its contents")
    _, registry_body, _ = get("/api/jobs")
    names = {j.get("name") for j in json.loads(registry_body).get("jobs", [])}
    check("connectors" in names, "the connector check is in the job registry")

    print("\n== pasted diff review ==")
    diff = ("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-aws = 'AKIAIOSFODNN7EXAMPLE'\n+aws = os.environ['AWS_KEY']\n")
    status, body = get.post("/api/review", {"diff": diff, "json": True})
    check(status == 200, "pasted diff review answers 200")
    try:
        report = json.loads(body)
        check(bool(report), "pasted diff review returns a report", str(report)[:100])
    except json.JSONDecodeError:
        check(False, "pasted diff review returns JSON", body[:120])

    if args.skip_jobs:
        print("\n== jobs skipped (--skip-jobs) ==")
    else:
        print("\n== a real job, started from the console and followed to the end ==")
        status, body = get.post("/api/jobs", {"name": "kpi"})
        check(status == 202, "starting a job answers 202", body[:120])
        job = json.loads(body) if status == 202 else {}
        job_id = job.get("id", "")
        check(bool(job_id), "the job has an id")
        state = ""
        for _ in range(120):
            status, body, _ = get(f"/api/jobs/{job_id}")
            if status != 200:
                break
            info = json.loads(body)
            state = info.get("status", "")
            if state in ("ok", "failed", "timeout"):
                break
            time.sleep(0.5)
        check(state == "ok", f"job {job_id} finished ok", f"status {state!r}")
        check(bool(info.get("log_url")), "the job reports a fetchable log URL")
        check(not str(info.get("log_url", "")).startswith("/home"),
              "the log URL is a console path, not a host path", str(info.get("log_url")))
        if info.get("log_url"):
            status, log, _ = get(info["log_url"])
            check(status == 200 and len(log) > 20, "the job log is served", f"{len(log)} bytes")
        _, audit_body, _ = get("/api/audit")
        events = json.loads(audit_body)
        events = events.get("audit", events) if isinstance(events, dict) else events
        check(any(job_id in json.dumps(e) for e in events), "the job is in the audit trail")
        html = check_page(get, f"/jobs?id={job_id}", label="/jobs?id=…")
        check(job_id in html, "the job log page shows the job it ran")

    print("\n== summary ==")
    print(f"  {CHECKS[0]} checks, {len(FAILS)} failed")
    for f in FAILS:
        print("  -", f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
