# Review: `redesign-foundry-uiux.zip`

**Question asked:** what do we think of adapting this UI/UX to the current build?

**Short answer:** adapt the *composition*, refuse the *costume* and the *platform*. Roughly two thirds of
this redesign is already in the shipped console — it was authored against a snapshot of this repo, so it
is not a new direction, it is our direction taken further in three specific places. Take those three.
Refuse the Formula 1 livery, the racing vocabulary and the React/Vite rewrite.

---

## 1. What actually arrived

| | |
|---|---|
| Files | 38 (0 images, 0 fonts, 0 mockups — all source) |
| Stack | React 19 + Vite 7 + Tailwind 4 (`@import "tailwindcss"`), 512 KB `src/data/foundry.json` snapshot |
| Size | 2,402 lines TSX · 305 lines CSS · 627 lines lib · 512 KB baked data |
| Screens | 6 files → 16 routes (Overview, Runs, Govern, Operate, Prove, Configure) |
| Data path | a small `extract_foundry_data.py` in the archive reads `evidence/` once and writes one JSON file; the SPA reads that file |
| Fonts | Titillium Web + JetBrains Mono, loaded from `fonts.googleapis.com` |
| NAV | byte-for-byte the 16 destinations and five verbs from `factory/web/components.py` |

There are no screenshots in the archive, so this review is a read of the markup, the CSS and the
component code — not a rendered page. No headless browser is available here.

It is a **prototype of our console**, not a proposal for a different product. That matters for how much
of it is worth arguing about.

---

## 2. The convergence: 14 of its 17 interaction ideas already ship here

| Prototype element | In this build | Note |
|---|---|---|
| Collapsible rail, hover-peek, drawer on mobile | ✅ | `app.js` + `.side` |
| Five collapsible nav groups, native `<details>` | ✅ | `nav()` |
| Counts on rail items | ✅ | `nav(counts=…)` |
| ⌘K command palette over server-rendered destinations | ✅ | `palette_list()` |
| Density toggle (`data-density`, `--row: 32px`) | ✅ | same token name, same effect |
| Theme toggle, dark default | ✅ | ours is a rebuilt light theme, theirs is a darkened dark theme |
| Search pill in the topbar | ✅ | `data-palette` |
| Page head: crumb → title → description → actions → tabs | ✅ | `head()` |
| Tabs as accent pill in a recessed track, count badges | ✅ | shipped last pass, same construction |
| Segmented facet control, never accented | ✅ | `segmented()` |
| Panel with head / meta / action / foot, small-caps title | ✅ | `panel()` |
| Stat strip, split bar, mono tabular numerals | ✅ | `strip()`, `metric()`, `split_bar()`, `num()` |
| Named write button that confirms its own effect | ✅ | `button(confirm=…)` → `window.confirm` |
| Markdown prose at a 72ch measure | ✅ | `markdown.py` + `.doc` |
| **Global session ticker (8 figures, every screen)** | ❌ | ours is a per-screen strip only |
| **Sticky column heads, selected row, double-click to open** | ❌ | ours hover-highlights and nothing more |
| **Racing metaphor layer** (tyres, stints, mini-sectors, race control, team bars, gap/interval) | ❌ | deliberate — see §4 |

So the honest reading: it agrees with the last two passes. Where it disagrees, it is specific.

---

## 3. What is worth taking (three things)

**a. The session ticker.** One row under the topbar, eight figures, each a link, plus one line:
"read from evidence on every load · nothing here is a cached promise". Our `strip()` appears at 13 call
sites inside four screen modules but not across screens, so moving between Runs and Models loses the context you just
had. This is the single best idea in the archive and the only one that is a genuine product change, not
a style change. Cheap for us: the rollup already exists in `data.py`.

**b. Table manners.** `position: sticky` heads (`32px`), 40/32px rows, right-aligned mono figures,
`aria-selected` row fill at 9% accent, hover, double-click to open. We have the hover and the mono
figures; sticky heads are ~6 lines of CSS and are worth a lot on a 40-row run table.

**c. Selection over navigation.** Their tower selects a row and renders telemetry beside it instead of
navigating. We navigate to a detail page. A peek drawer for the run table is the one interaction that
would make the console feel faster than a page reload — `app.js` only, no new route.

Two optional extras, judgement calls: a **position column** on the run table (rank by classification,
which their `classify()` does well), and **per-verb rail accents** so all five temperatures are visible
at once instead of only the current one. The second is prettier and slightly noisier; I would try it
behind the density toggle's sibling, not ship it blind.

**Not worth taking:** the primary "Run simulation" button pinned at the top of the rail. A write that is
always one click away, on every screen, is the opposite of "every write behind a named audited job".

---

## 4. What to refuse, and why

**The platform.** React + Vite + Tailwind + a 512 KB baked JSON is a different product: numbers stop
being read from evidence on the request that renders them, the e2e harness that checks 1,383 assertions
over HTTP has nothing to assert against, and a Python repo grows a Node toolchain. Everything the
prototype does *interactively* (palette, density, rail, job panel, policy stage/diff/apply, pasted-diff
review) already exists in 393 lines of framework-free `app.js`. Rewriting that in TSX buys nothing and
costs the two properties that make this console defensible: no build step, and every figure traceable to
the request.

**The fonts.** Titillium Web + JetBrains Mono from Google Fonts is a network dependency on a third
party in an install we describe as offline. Our stack ships zero webfonts on purpose.

**The livery.** `--brand: #e10600`, the checkered flag stripe inside the brand mark, the racing glyph,
the title "Live Timing Console", team colour bars. It is a beautiful demo and a bad fit for a governance
product: an auditor opening Evidence should not be looking at a broadcast package, and red-on-black at
3.79:1 is not usable as text. It also walks into F1 trade dress for no product reason.

**The vocabulary.** Pos · Gap · Int · Tyre · Stint · Mini-sectors · Race control · "Track clear" — 50
references across 8 files. Mapping runs to tyre compounds is clever once and unreadable every time
after; it is exactly the kind of cleverness that lost to legibility in the last two passes. Keep the
*rhythm* (ranked rows, tabular figures, one accent per verb) and drop the *fiction*.

**The type floor.** 9.5px, 10px and 10.5px in nine places. Our scale bottoms out at 11px. Nothing in a
console an operator reads for an hour should be smaller than that.

**The motion.** An infinite pulse ring on the ticker dot, a blinking flag dot in the rail footer, a
blinking status chip in Race Control, and a `grain` radial-gradient overlay on `<main>`. Reduced-motion
is handled, but permanent motion on a dense screen is a distraction, and the grain overlay is the kind of
decoration the slop linters exist to catch.

**`role="tab"` + `aria-selected` on navigational buttons.** Ours are links with `aria-current="true"`,
which is correct for URL-driven views. Do not regress this to ARIA tabs.

---

## 5. Numbers, measured rather than eyeballed

| Check | Prototype | This build |
|---|---|---|
| Smallest type | 9.5px (×2), 10px, 10.5px (×6) | 11px floor |
| `--fg-4` on surface | `#7d8396` on `#111117` = 4.98:1 ✅ | `#7b8da4` on `#0f1620` = 5.35:1 ✅ |
| Brand as text on canvas | `#e10600` on `#111117` = 3.79:1 ❌ | accent ≥4.5:1 in both themes |
| Sticky table head | ✅ | ❌ |
| Selected row | ✅ | ❌ |
| Cross-screen summary | ✅ | ❌ |
| Direct deps | 12 (React, Vite, Tailwind, TypeScript, …) | 0 |
| Build step | required | none |
| Numbers sourced | static snapshot | evidence, per request |

---

## 6. Recommendation

**Harvest P1 — the ticker and the table manners. Do it.**
`components.py` (a `ticker()` built from the existing rollup, wired into `page()`), `app.css` (sticky
`th`, row selection, 40/32 row scale), `app.js` (row select), `test_web.py` (+3 tests), `e2e_console.py`
(+~40 assertions, since the ticker appears on all 16 screens). About a day. No new dependency, no new
route, nothing to un-learn.

**Harvest P2 — the peek drawer. Worth it if the run table is where people actually work.**
`app.js` + a server-rendered `<template>` per row. Half a day. Keeps the URL contract intact.

**Decline everything else.** The livery, the vocabulary, the fonts, the SPA. If the racing identity is
what you liked about it, the honest version is a *motorsport-grade data density* — ranked rows, tabular
figures, one accent per verb, a permanent session row — which is P1 with a different name and none of
the trade dress.

**If you want the prototype itself somewhere:** it is worth keeping as a reference demo next to
`docs/factory/ui.md` — on the shelf, not in the build.
