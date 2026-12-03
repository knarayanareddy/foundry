# The console

The UI layer for the whole factory. `make ui` → <http://localhost:8770>.

It is not a dashboard bolted onto a CLI. It is the surface a person uses to
*operate* the factory, see what ran, read the trace, change policy, score the
evals, review a diff, verify evidence, and set the thing up, while every write
goes through a named, audited path.

## What it is modelled on, and what was taken from each

The layout is not invented. Five products that people operate all day were read
first, and each contributed one structural decision. Nothing was copied
visually, no logo, colour or copy, but the *arrangement* is theirs.

| Product | What was studied | What the console took |
|---|---|---|
| **Salesforce Lightning** | `slds` navigation guidelines, the tabs component, global navigation | Two-tier chrome: a global bar, then a page header with breadcrumbs, a title, and **scoped tabs** that never hide the active one. Detail pages put related records in tabs, not in a long column. |
| **Databricks** | the workspace navigation redesign, the Jobs & Pipelines page | One **left rail**: `+ New`, pinned universal destinations, then grouped product areas. Page = big title → underline tab row (`Jobs & pipelines \| Runs`) → filter strip → dense table with two-line cells. |
| **Datadog** | the navigation redesign, the `druids` component set | A dark high-contrast rail with a **search pill** ("Go to… ⌘K") and the account block pinned at the bottom; `ProductHeader` = title + tabs + right-aligned controls; **SidePanel** sliding in from the right for a running thing. |
| **PagerDuty** | the incident detail page | Detail tabs that split one object into several honest views, `Alerts \| Status Updates \| Timeline \| …`, with a secondary strip for filters and paging, and a lifecycle badge instead of a boolean. |
| **Kong Konnect** | the design-system write-up, `@kong/design-tokens`, `page-layout` | Deep-navy rail with **one filled pill** for the current area; the section title carries an icon and a primary split action on the right; tables have muted semibold headers, two-line name cells, inline chips, and a `1–8 of 42` footer. Tokens are semantic first, component overrides second. |

Two more references were studied for the *feel* rather than the structure:

| Reference | What was taken |
|---|---|
| **A live timing tower** (the F1 dashboard the request pointed at) | the ink canvas with hairline panels, a page header that carries breadcrumb, title, chips and a row of stat pills, sub-navigation as **filled pills on a recessed track** so the active one is unmistakable, dense tables with small-capital heads, tabular numerals, and a colour that belongs to a section rather than to a decoration |
| **OpenUI** (`thesysdev/openui`, `@openuidev/react-ui`) | the token taxonomy the theme is named after (`interactiveAccentDefault`, `background`, `textNeutralPrimary`, … is the same idea as `--accent`, `--bg`, `--text`), and the component inventory a console is allowed to have: Card, Tabs, Tag, Callout, Steps, Separator. That list is why this stylesheet has exactly those primitives and no more |

Three things follow from that reading and are the reason the page looks the way
it does:

1. **Navigation state is a place, not a menu.** Every screen lives at a URL, the
   rail marks exactly one item `aria-current="page"`, and the command palette is
   a search over the same destinations, not a second, drifting source of truth.
2. **Tabs structure a page; segments refine it.** Tabs change *which view of the
   object* you are reading (Trace / Artifacts / Ledger / Budget). Segmented
   controls narrow the rows inside it (All runs / Agent-done / Needs a human /
   No chain). Mixing the two is what makes enterprise UIs feel arbitrary; keeping
   them distinct is what makes them learnable.
3. **Density is a preference, not a stance.** Comfortable by default, compact on
   one click, and both light and dark ship, Databricks and Datadog both do this,
   and operators sit in front of this thing for hours.

## The shell

```
┌ rail ────────────┐ ┌ top bar ───────────────────────────────────────┐
│ ▣ Foundry     ⇤  │ │ ☰  ⌘K  Search or jump to a screen…   ● ok  ◐  ⤢ │
│                  │ ├────────────────────────────────────────────────┤
│ + New run        │ │ ● evidence session runs 42 done 16 help 26 …  │
│                  │ ├────────────────────────────────────────────────┤
│ Observe        ⌄ │ │ Factory / Observe / Runs                       │
│                  │ │ Runs                            [Simulate]     │
│ Observe        ⌄ │ │ 36 run directories, 0 unreadable.              │
│   Overview       │ │ All runs 36 │ Agent-done 14 │ Needs a human 22│
│   Runs        36 │ ├────────────────────────────────────────────────┤
│   Tickets     22 │ │ [filter box]                         36 of 36  │
│ Govern         ⌄ │ │ table …                                        │
│   Quality gate   │ │                                                │
│   Policy         │ │                                                │
│   Access         │ │                                                │
│ Prove          ⌄ │ │                                                │
│   Evidence       │ │                                                │
│   Security       │ │                                                │
│   Review         │ │                                                │
│ Configure      ⌄ │ │                                                │
│   Models & cost  │ │                                                │
│   Evals          │ │                                                │
│   Setup          │ │                                                │
│ ─────────────    │ │                                                │
│ 22 need help     │ │                                                │
│ abc12345         │ │                                                │
└──────────────────┘ └────────────────────────────────────────────────┘
```

- **The rail collapses, and never hides itself.** The `⇤` button in the rail
  head (and `[` on the keyboard) toggles between 244px and a 68px icon rail. The
  choice is stored in `localStorage.foundry.rail`, and nothing collapses by
  viewport width: a rail that folded itself on a 1100px window showed a column
  of unlabelled glyphs, which is what "the tabs window is dark and I cannot see
  any options" looked like in practice.
- **A collapsed rail peeks.** Hover or keyboard focus expands it back to full
  width over the canvas (`app[data-rail-peek]`), labels and counts restored. No
  destination is ever an icon with no name: every link also carries a `title`.
- **Every group ships open.** The five verbs (Observe, Govern, Operate, Prove,
  Configure) are native `<details>` elements, so they fold without JavaScript.
  They arrive open, because a first-time visitor has to be able to read every
  destination without guessing which of five words hides them; the
  script then folds only the groups a person folded, and never the one holding
  the current screen.
- **The top bar is utility, not navigation.** Search (the command palette),
  health pips, theme and density. Nothing here is a destination.
- **The page header is one `head()` call**: breadcrumb, `h1`, description,
  right-aligned actions, tab row. The rail's `::before` rule draws a 2px brand
  letterhead at the top of the content column so the eye lands on the title.
- **The session row sits under the top bar and never changes shape.** Eight
  figures (runs, done, needs help, gate pass, chains, spend, tokens, evals), each
  one a link to the evidence behind it, plus one line saying where they came
  from. It is rendered once per request by `fmt.session` from the same read the
  top-bar pips use (`FoundryApp.chrome`), so the two cannot disagree; it carries
  no animation, because a figure that moves makes a reader wait for it. When a
  probe fails the row keeps its eight cells and the figure becomes a hyphen — a
  zero we did not measure is the one thing it will not print.
- **Scrolling happens inside `main.content`**, not on the page body, so the rail,
  the top bar and the session row never move. That is one sticky surface, not
  three.
- **A document is never cached; the stylesheet always is.** Every screen is a
  reading of the evidence, so HTML is `Cache-Control: no-store`. `app.css` and
  `app.js` are the same bytes on every request, so they go out with an ETag and
  `max-age=600, must-revalidate` and revalidate to a 304. Re-fetching 51KB of CSS
  on every rail click was half of why moving between screens felt blank.
- **The canvas is painted by the document itself.** `page()` writes the current
  theme's background as an inline `<style>` ahead of the stylesheet link, so the
  first frame is ink rather than white. That colour is a deliberate duplicate of
  `--bg`; a test fails if a theme is retuned without updating it.
- **The page body cross-fades instead of cutting.** `@view-transition { navigation:
  auto }` opts hard loads into cross-document view transitions, and a soft
  navigation calls `startViewTransition` on the same `main.content` name, so the
  rail and the session row (identical on both sides) do not animate.
  Progressive enhancement: a browser without support ignores the block, and
  reduced motion silences the transition pseudo-elements explicitly, which the
  global `*` rule cannot reach.
- **The drawer and the collapsed rail are state on the shell**, not classes
  added by script: `app[data-rail="collapsed"]`, `app[data-drawer="open"]`. With
  JavaScript off you get the full rail and no drawer, which is the readable
  fallback.

## Why the tabs are across the top, not down the left

The question came up directly, so it is answered directly, with the evidence.

Databricks was read as a screenshot (`image-search/databricks-workspace-ui-screenshot-left--2.png`):
a dark left column holding **New**, Workspace, Recents, Catalog, Jobs & Pipelines,
Compute, and then the page itself, where `Jobs & pipelines | Runs` sits as a
**horizontal underline tab row under the title**, above a bordered filter strip
and a dense table. The left column there is workspace navigation, not the page's
tabs. Salesforce Lightning, Datadog, PagerDuty and Kong Konnect all do the same
thing: left = where you are in the product, top = which view of this object you
are reading.

So the console keeps both, and they mean different things:

| Layer | Control | What it changes |
|---|---|---|
| Where am I in the product | the rail (collapsible) | the screen |
| Which view of this object | underline tabs under the title | Trace / Artifacts / Ledger / Budget |
| Which rows in this view | the segmented control in the strip | All runs / Agent-done / Needs a human / No chain |

What was added for the request behind the question is the affordance the left
column actually offers in those products: a rail that collapses to icons and
gets out of the way. That is the "collapsible left side" the answer is, and it
is real, not a visual impression.

## The visual language

The console is a control room, not a marketing page and not a notebook. The
reference for the feel is a live timing tower: an ink canvas, dense tabular
numbers, hairline panels, one accent that means something.

- **Ink first.** The default theme is dark. Surfaces are `--bg → --surface →
  --surface-2 → --surface-3 → --surface-4`, each one step up from the last, and
  nothing is pure black or pure grey. The light theme is not an inversion: it is
  the same structure with the five section hues darkened until they hold 4.5:1
  on white.
- **Five verbs, five temperatures.** Observe is teal, Govern amber, Operate
  blue, Prove green, Configure rose. One attribute on `<body>`
  (`data-group`) sets `--accent`, and the accent is allowed to touch exactly
  three things: the current item in the rail, the 3px tick beside the page
  title, and the tab you are in. Everything else is neutral. Moving from Runs to
  Policy changes the temperature of the chrome without changing a single
  component.
- **Hairlines, not shadows.** Panels are separated by 1px borders. Shadow is
  reserved for things that actually float (the palette, the job drawer, the
  toast).
- **Numbers are tabular everywhere.** `font-variant-numeric: tabular-nums` is
  set on the body, so a column of costs does not shiver as it updates.
- **Micro labels are small capitals.** Table heads, metric labels and rail
  group names are 11px capitals with 0.04em tracking; everything that is read
  as a sentence stays sentence case. This is a recorded exception to Hallmark's
  gate 67, and the reason is the idiom: a timing tower labels its columns, and
  the capitals are what makes a dense table scannable at a glance.

## Two levels of navigation, two different shapes

The reported problem was that sub-tabs were indistinguishable: you could not
tell which one you were in. The cause was a real bug, and the fix is structural
as well as cosmetic.

**The bug (two of them).** `tabs()` and `segmented()` emit `aria-current="true"` (correct:
`aria-current="page"` belongs to the rail). The stylesheet still selected
`[aria-current="page"]`, so the active tab and the active facet had **no
styling at all** in either theme. Every tab row looked like four or five equal
grey words. And the default view of a tabbed screen passed an empty active key,
so `/runs` arrived with four tabs and none marked; the active key is now
normalised, and a test asserts that every tabbed screen marks exactly one tab on
its default URL.

**The fix, and the rule that keeps it fixed:**

| Level | Control | Shape | Active state |
|---|---|---|---|
| Which view of this object | **tab** (`tabs()`) | a pill in a recessed track, under the title | filled with the section accent, accent-coloured text, 1px accent ring |
| Which rows inside that view | **facet** (`segmented()`) | a smaller neutral track, one step down in size | raised neutral (`--surface-4`), no accent at all |
| Where you are in the product | **rail** | full-width item | accent tint, 3px accent tick on the left edge |

Because a tab can never look like a facet, and a facet never takes the accent,
the three levels are distinguishable at a glance and in a photograph. The
breadcrumb (`Factory / Observe / Runs`) states the same thing in words, which is
the third channel for anyone who does not see colour.

## Table manners

A dense table is the main artefact of this console, so it follows one set of
rules wherever it appears.

- **The head pins, the rows move.** A table longer than the screen is wrapped in
  `.table-wrap.scroll`, which owns the scrollport; the `th` row is `position:
  sticky` at its top. This is the only way sticky works — inside a wrapper that
  never scrolls, a sticky head has nothing to stick to, which is why the wrapper
  scrolls rather than the page. Databricks and Datadog both do this: the columns
  stay named while you read the fortieth row.
- **Rows keep your place.** The runs table and the ledger-chain table are marked
  `data-select`, and every row carries its own `data-row` identity. Clicking a
  row marks it; the mark lives in `sessionStorage` (`foundry.rows`), so the row
  you opened is still marked when you come back from its detail page. Clicking
  it again clears the mark. Clicks on a link or a button inside the row are left
  alone.
- **The mark is a bookmark, not a selection.** It is a `data-selected` attribute
  and a background tint, not `aria-selected`: the console does nothing with it,
  so announcing it as a selection would tell a screen reader the table is
  something it is not.
- **Numbers are right-aligned and tabular**, a missing value is a hyphen, and a
  long table never grows a second scrollbar inside a panel.

## Tokens

**One block is the only place a colour or a font family appears.** `:root` holds
the semantic layer (`--surface`, `--border`, `--text-3`, `--ok-bg`, `--brand`,
the rail's own palette, the swatches); `[data-theme="dark"]` overrides that layer
and nothing else; `[data-density="compact"]` changes `--row` from 42px to 34px.
A component that reaches past the semantic layer is a bug.

- **Spacing is a 4px scale.** 2, 4, 8, 12, 16, 20, 24, 28, 32, 40. Nothing else
  appears in a `padding`, `margin`, `gap` or `inset`, which is why the rhythm
  survives new panels being added.
- **Type ramp** `--fs-11 … --fs-27`, body 13px at 1.55, prose 13px at 1.72 with
  a 72ch measure. Nothing functional is below 11px; 11px is reserved for meta.
- **Contrast** is checked, not eyeballed: every text/background pair used in the
  console clears 4.5:1 in both themes (`--text-4` is `#64738a` at 4.82:1, the
  wordmark glyph is white on `#0b7f6c` at 4.92:1).
- **Three radii** (10, 7, pill), **two shadows**, **two durations**
  (130ms, 190ms) on one easing curve, and `prefers-reduced-motion` sets both to
  zero and removes every transition.
- **Labels are sentence case.** Table heads, metric labels and nav group labels
  are the body face one step smaller, not tracked capitals. The single exception
  is the FOUNDRY wordmark, which is a brand mark.

## The three skills, and which rule drove which decision

Each rule below was applied, not cited. The gate numbers are Hallmark's own.

| Rule | From | Where it landed |
|---|---|---|
| One token block; no colour literal in a component | Hallmark gate 48 | the `:root` sweep: rail hover/active/badge states, status swatches, the scrim and the sheen are tokens now (285 literals removed) |
| Spacing on a 4px scale | Hallmark gate 24b, UI UX Pro Max priority 6 | every `padding`/`margin`/`gap` normalised; 1290 declarations moved onto the scale |
| Eight states per interactive component | Hallmark | `.btn` carries default, hover, `:focus-visible`, active, `disabled`, `is-loading`, `is-ok`, `is-error` |
| Never animate `grid-template-columns`; a focus ring does not fade in | Hallmark gates 10a and 15 | the rail snap is instant, the input transition is `border-color` only |
| No glass over a dialog, no blockquote side stripe | Hallmark gates 29 and 3 | the palette is opaque over a scrim, the quote is a hairline box |
| Prose measure 45 to 75 characters | Hallmark gate 25, Impeccable | `.prose` and `.doc` are 72ch |
| No eyebrow label above a heading, no `01/02/03` when order is meaningless | Impeccable hard bans | the old numbered panels are gone; the header band is title first |
| No cards inside cards; no grey text on a coloured field | Impeccable | `.panel` bodies hold rows and prose, never another panel |
| Body text 4.5:1, 44px targets, 375/768/1024/1440 | UI UX Pro Max priorities 1, 2, 5 | the responsive block, and the contrast pass measured at 4.82:1 minimum |
| Motion 150 to 300ms, reduced motion respected | UI UX Pro Max priority 7 | 130/190ms on one curve, plus the reduced-motion block |
| Meta strings use hairlines, not middle dots | Hallmark gate 63 | `vsep()` in `components.py` draws a 1px rule between facts |
| Emphasis by size and position, not by accent colour in a heading | Hallmark gate 38iii | the title is one colour; the description sits below at `--text-3` |

Audited with the tools themselves, on 16 rendered screens with the stylesheet
inlined, in **both themes**: **Impeccable `detect`** reports 0 non-advisory
findings; what remains is advisory (em dashes inside policy documents the console
quotes verbatim, and one em-dash-overuse note). **Hallmark `sloplint`** went from
883 fails / 1305 reflex to 115 fails, and every one of those is a recorded
exception: 98 small-capital labels (gate 67, the section above explains why), 13
status dots and a glued arrow (gate 63, the dot carries state), and 4 em dashes
inside rendered policy and gate documents. The reflex survivors are deliberate: description lines sit
under a title, which the gate reads as a heading.

A redesign of this console arrived as a React prototype (see
`redesign-review.md`). Three of its ideas are now in the build — the session row,
the pinned table head, the remembered row — and its Formula 1 livery, its racing
vocabulary and its client-side platform were declined, with the reasons recorded
in that review. Two thirds of it already existed here, which is the useful part
of the answer.

## The screens

The table below is prose; the truth is `factory/web/registry.py`, one row per
destination with the label, the rail verb, the icon and the one question the
screen answers. The rail, the command palette, the page title, the breadcrumb
and `<body data-group>` (which picks the section accent) are all renderings of
that file, and `test_web` fails if a screen is served without a row, or a row
exists with no screen behind it. Adding a screen is: write it, add a row, add it
to `SIMPLE_SCREENS` or `SPECIAL_SCREENS` in `app.py`.

| # | screen | the question it answers | tabs |
|---|---|---|---|
| 01 | **Overview** | what is happening now: throughput, spend, gate pass rate, integrity, eval health, readiness — and **why runs stopped**, grouped by cause with the next step for each | - |
| 02 | **Map** | the machine in the order it runs: seven gates, three endings, four rules in force throughout | - |
| 03 | **Runs** | every run on disk | All runs / Agent-done / Needs a human / No chain |
| 03·1 | **Run detail** | one run, verified | Trace / Artifacts / Ledger / Budget |
| 04 | **Tickets** | which tickets have evidence, and why this is *not* the forge queue | - |
| 05 | **Anatomy** | what the loop is made of — skills, rules, tool policy, memory, index, bridges, gates, evals — and which of those have actually run | - |
| 06 | **Quality gate** | the contract: what blocks "done", what is flagged, which dispositions clear a finding | - |
| 07 | **Policy** | admission, budget, paths, stages, tools, read, stage, diff, apply, revert | file switcher on the editor |
| 08 | **Access** | members, roles, teams, OIDC presence, the files governance protects | - |
| 09 | **Open a ticket** | a ticket the gate will accept, written here and held to its rule before it lands | - |
| 10 | **Files** | what is actually on this machine, and what has been dropped into the inbox to receive | - |
| 11 | **Connectors** | what this console can actually reach — five rows, a measured verdict or an honest blank — and, in one form, the keys it needs | - |
| 12 | **Models & cost** | stage → model routing, rates, tokens by stage, measured vs estimated dollars | - |
| 13 | **Rules & playbooks** | the 25 rules, the playbooks handed to an agent, the gate contracts | Rules / Playbooks / Gate contracts |
| 14 | **Monitoring** | synthetic checks, and an honest empty state when they have never run | - |
| 15 | **Evals** | the frozen cases scored now, baseline drift, and what is *not* scored | - |
| 16 | **Review** | run the first-party pass on the branch, or paste any diff | - |
| 17 | **Evidence** | every chain, verified before shown; sealed exports; G4 artifacts | Chains / Sealed & live / Decisions |
| 18 | **Security** | secret patterns, the entropy rule, the allowlist, scan artifacts | Patterns / Allowlist / Scans |
| 19 | **Setup** | nine steps from clone to working loop, each state checked on this request | - |
| 20 | **Job log** | the registry of things a button may do, and the audit trail of what it did | - |

| 21 | **Design system** | every component in every state, drawn by the same functions the screens call | tabs / facets / buttons / chips, as samples |
## Why a run stopped, and what unblocks it

The overview's second panel is not a chart of outcomes; it is a reading of the
runs' own stop lines. `data.stop_reasons()` takes the `attention` line the
runner wrote (journal first, the `**finish**` line in `run-log.md` for runs
older than the journal), matches it against an ordered list of causes in
`data.REASONS`, and returns one row per cause with a count, the tickets
involved, and the next step. The next step is stored beside the rule that
recognises the cause, so the two cannot drift.

Two refusals make it trustworthy:

- **A line no rule matches is `other`, printed in its own words** — never folded
  into a neighbouring cause, never dropped. A rollup that hides what it cannot
  explain is worse than none.
- **A run with no stop line is `unstated`**, not guessed, and it says so.

The same reading appears three times, always from one function: the overview's
table, the cause on each row of `Runs → Needs a human`, and the
`What this run needs` panel at the top of a stopped run's page. The MCP board
tool returns it too, so an assistant and the screen cannot disagree about why
the factory is stuck.

## The map

`/map` is the only screen that draws rather than tabulates, and it is built to
the same rules as the rest: server-rendered, no dependency, no second copy of
the truth.

- **The model is a Python file.** `factory/web/mapdata.py` holds 17 nodes — seven
  gates, four lanes of work, four rules in force throughout, and the three
  endings — with, for each, *when it runs, what it does, what it writes, what
  stops there, and where the contract lives*. `problems()` refuses a node with an
  empty field, a gate with no number, an edge naming a node that is not there, an
  orphan, or a "read it here" link to a screen the server does not serve.
- **The routing is code, the layout is data.** Four columns in the order a run
  meets them, a band underneath for what is true the whole time. `_route()` is
  the only place an edge becomes a line, and `test_web` uses it to assert
  something a hand-drawn diagram always loses: no route crosses a box that is not
  its own, no two boxes overlap, every edge starts and ends on the node it joins,
  and nothing sticks out of the `viewBox`.
- **A node is a link first.** With the script, a click clones the node's
  server-rendered panel into a `<dialog>` and puts `?node=` in the address;
  closing gives the address back. Without it, the click is an ordinary
  navigation and the server renders the same panel under the map — one rendering,
  two placements, so they cannot disagree.
- **Search and kind filter are URL state**, like every other filter here:
  `?kind=gate&q=sealed` dims the other nodes instead of removing them, so the
  picture never reflows while you are reading it, and a filtered view is a link
  you can send someone.
- **The numbers are two facts, and only two.** How many runs reached a step
  (quiet, at the foot of the box) and how many stopped there (amber, at the head,
  where the "can stop a run" dot would otherwise be). Both are read from what the
  runner already writes — the stage names in `state.json` and the stop reason the
  overview groups by — so the map cannot disagree with the overview, and
  `test_web` asserts it does not: per-node stop counts have to equal the reason
  groups, and every stage name in evidence has to be either a place on the map or
  a named exception in `OFF_MAP`. A new stage name is a test failure, not a number
  that silently disappears.
- **A step the console cannot see says so.** A merge is a person's act, a job is
  an audit line, policy is read rather than run: those four nodes carry no
  number, and their panel says why instead of drawing a zero.
- **`?live=0` gives you the machine without the state**, for the times the picture
  is the point. It is URL state like everything else here, so it survives a click
  on a node and a filtered view can be sent to someone.
- **Unreadable evidence is a floor, not a total.** If any run on disk cannot be
  read, the line above the drawing says the counts are a floor — the same rule the
  rest of the console applies to a broken chain.

The drawing is 904×496 CSS pixels and is never scaled — a narrow window scrolls
it rather than shrinking 13px labels below the readable floor. What it showed on
the box it was built on:

| column | step | reached | stopped |
|---|---|---|---|
| Intake | a ticket (gate 0) | 54 | **13** — no acceptance criteria |
| Intake | claim (gate 0b) | 41 | - |
| Intake | investigation (gate 1) | 41 | **13** — open design questions |
| Build | the change (gate 2) | 24 | - |
| Build | scope (gate 2) | 24 | - |
| Build | local checks (gate 3) | 20 | **4** — checks failed |
| Build | sealed acceptance (gate 3c) | 20 | - |
| Land | push · PR (gate 3b) | 20 | - |
| Land | review on the head (gate 4) | 20 | - |
| Land | fix rounds (gate 5) | 17 | - |
| Anywhere | budget | 4 | **4** — budget exhausted |
| End | agent-done | 20 | - |
| End | needs help | 34 | - |

which is the funnel the overview describes in prose: 54 runs, 20 finished, 34
stopped, and the four causes are the four amber numbers. Reading it that way is
the point of the screen: the biggest single loss on this factory is not the build
— it is 26 runs that never got a ticket worth building.

## Writing a ticket

`/intake` is the one form that writes a document, and it exists because of a
number this console now draws: on the factory it was built against, 13 of 54 runs
stopped for want of acceptance criteria and 13 more for unanswered design
questions. Two thirds of everything that needed a person needed a **better
ticket**, and the console had no way to make one.

- **It is a form, not a JSON API.** `POST /intake` is
  `application/x-www-form-urlencoded`, which is what a `<form>` sends with the
  script switched off — the one write in this console that a person may
  reasonably want to do on a page that has not run a line of JavaScript. The
  refusal path re-renders the form with everything they typed, because a form
  that eats your work when it says no is worse than no form.
- **The rule is imported, not retyped.** `runner.ticket_problems` is the gate's
  own documentary rule; the form calls it. The form is *stricter* in one place
  and says so: the gate only checks that `## Acceptance criteria` appears, while
  the form will not save that heading with nothing checkable under it. Being
  stricter cannot make the form disagree with the gate; it can only stop a run
  that the gate would have stopped later, at the price of a whole run.
- **Nothing is written on the first click.** It stages — the markdown, the
  verdict, the diff, and one token — and the second click writes. Same machinery
  as the policy editor: the token is single-use, the file is created with
  `O_EXCL` so a name that appears in between is refused rather than overwritten,
  and the write is one line in `evidence/ui/audit.jsonl`.
- **The number comes from the directory.** `max(ticket-NN on disk) + 1`, so a
  ticket written by hand in an editor takes part in the same sequence; the slug
  comes from the title and is stripped to `[a-z0-9-]`, so a title cannot escape
  `tickets/`.
- **It does not call the forge.** Your issue tracker will not hear about the file
  until you open the issue there. That is deliberate: the console has no forge
  credentials (R-005 in spirit), and a second write path into the queue would
  drift from the one that owns the labels.
- **The stop and the fix are one click apart.** Every cause in the overview's
  "Why runs need a person" table, and the "What this run needs" panel on a
  stopped run, ends in a link: `Write it →` for a missing acceptance criterion,
  `Answer them →` for an open design question, `Widen it →` for a file list,
  `Say what it should be →` for a stalled round, `Open budget.json →` for a
  budget. The ticket links carry the number: `/intake?ticket=8` opens the form on
  that ticket — prefilled from the copy in this repo if there is one, or as a
  draft for the issue if there is not. A cause whose fix happens somewhere this
  console cannot drive (a red check in the branch, a review on the forge) gets a
  sentence and no button, because a button that lands on a page which cannot help
  is worse than a sentence.
- **Prefilling is not rewriting.** Opening a ticket in the form and saving it
  untouched produces the identical file — `test_web` asserts that for every
  ticket this repo ships. The form owns four sections; anything else in the file
  (`## Context`, a private checklist) is carried through as written, and wrapped
  criteria keep their continuation lines instead of being mistaken for new items.
- **The same editor now edits, with a diff and a backup.** A whitelisted path
  that already exists is staged against its bytes on disk, applied with a copy in
  `evidence/ui/backups/`, and restorable — the backup carries the path it came
  from, so a revert knows where to put the bytes back. Today the whitelist is
  `factory/policy/*.json` and `tickets/ticket-*.md`; the next two entries are the
  provider profile and a local secrets file, write-only.

## Anatomy: the parts, and which of them have run

The question a console cannot bluff: *is this hollow?* Every serious factory has
the same organs — skills the agent reads, a tool layer it cannot bypass, memory
that outlives a run, an index so it does not read the tree blind, bridges to the
outside, an MCP seam, a gate, evals. `/anatomy` lists them and, for each, says
where it lives, what the evidence says, and whether that is a **claim** or
**behaviour**.

The distinction is the design. A part that exists in `factory/` and has never
appeared in `evidence/` is wired; a part whose events are in the ledgers has run.
So the page is built from evidence rather than from the module list:

- **Skills** — every playbook in `factory/playbooks/`, with the stage that reads
  it and how many runs hashed *that stage's prompt*. The hash in
  `state.json.prompts` is the proof the text was in the prompt, because the digest
  changes with the text. `implement.md` ran in 26 runs, `investigate.md` in 44,
  `resolve-findings.md` in 18; `ci-failure.md` and `security.md` are read by
  nothing on this disk, and say so.
- **Tool policy** — the denies in `factory/policy/tools.json`, how many tool calls
  were evaluated, and how many went through the governed server. Four denials;
  the calls are real events because a simulated run now drives the tool layer
  (below).
- **Memory** — the cross-run store at `factory/memory/decisions.jsonl`, its entries
  by kind, and how many `research` events recalled it with `source: memory`.
  When the store is empty the panel says "wired, and never written", names the
  switch (`--org-memory`), and refuses to imply otherwise; when it has entries it
  shows them counted, kinds and all. The store is gitignored: what a run learned
  on this machine is the machine's, and a simulated disposition is not a fact
  about the repository.
- **Codebase index** — built or not, its tree hash, file count, and how many
  `research` events with `source: index` consulted it. "Switched off" is a state.
- **Bridges** — the five connectors, with how many answered the last check.
- **MCP** — two seams, each with the tools it actually publishes: the governed
  server the agent CLI is pointed at (`factory/runner/mcp.py`, five read-only or
  policy-gated tools, every call audited) and the Foundry server a desktop
  assistant talks to (`factory/mcp.py`, nine tools, one of which starts a named
  job).

Every path in that table is a **link to the place the claim was read from**: the
policy row opens `factory/policy/tools.json` in the policy screen, memory and the
index open their stores in the file reader by absolute path, and the rest open
the screen that counts them. A row that says `ran` is therefore one click from
the run that made it so — the difference between an inventory and an assertion.

Four state words and no others: `ran`, `wired · never run`, `switched off`,
`missing`. The header counts them, and the callout names whatever has not run,
because a dashboard that turns "not measured" into a green tick is the thing this
page was built to replace.

### What a simulated run now exercises

The first version of this page was uncomfortable reading: 6 of 9 parts had run.
Tool policy, memory and the index were wired and unexercised, because the
simulator's agent made no tool calls, wrote no memory and built no index — the
loop's organs existed and nothing in the loop touched them.

`simulate` now drives all three, and the point is that **only the agent's intent
is scripted**:

- **The tool-call guard.** A fixed stream-json sequence goes through the real
  `guard_stream`, the real `LoopDetector` and the real policy engine — `Read`,
  `Bash pytest` (allowed), `Bash git push` (denied by
  `tools-deny-agent-push`) — and stops there, exactly as a live stream would.
  Each call lands in the ledger as a `tool` event with its argument digest and
  the rule that allowed or refused it.
- **The governed MCP server.** `serve_stdio` is driven in-process with four
  JSON-RPC messages: `initialize`, `ask_policy`, `list_ready_tickets`, and a tool
  that does not exist (refused as an unknown name, never audited — the set is
  closed). The server writes its own hash-chained `mcp-audit.jsonl`, and
  `_finish` folds it into the ledger as `mcp_call` events, so the run's head hash
  covers every governed call.
- **Memory.** `--org-memory`-equivalent config on: the disposition is written at
  finish with the run's ledger head, and the next run's wisdom stage recalls it
  and injects it through `wrap_untrusted`. A test proves a poisoned summary stays
  inside the markers.
- **The index.** Built on first use, consulted by the wisdom stage: the shortlist
  is named in a `research` event with `source: index` and the tree hash.

The runs themselves are committed — `evidence/runs/` is in git — so a fresh clone
opens `/anatomy` and reads **8 of 9**, with counts instead of promises: 30 tool
calls evaluated, 20 governed calls, 276 files in the index. The ninth is **Memory**,
and it is `wired · never run` for a reason that is not a bug: the store it writes
(`factory/memory/decisions.jsonl`) is gitignored, so a checkout has the runs that
*recalled* memory and not the memory they recalled. `make simulate` on the machine
writes the store, and the row turns over: **9 of 9**. That difference is the page
working. It would be easy to commit a store and show 9 of 9 in a fresh clone; the
number would then be a fact about a file rather than about a run.

The run log says which half was scripted — "scripted stream: this run has no live
agent" — because the agent is the part that is simulated and nothing else is.

## Reading files, and receiving them

The console could open a run and not a single byte of the machine that ran it.
Eleven job buttons, five policy files and one ticket form were its whole input
surface, and every one of them took text this project already knew how to shape.
`/files` is the medium it was missing, in two halves.

**The reader.** A path bar. Type any path on the device, `/` or `~` included, and
the screen reads it: a directory becomes a listing (directories first, sizes,
modification times, a filter that is just a GET), a text file becomes its bytes
with a sha256 and a mode, and a binary becomes a named fact — type, size, hash, a
download — rather than a page of replacement characters. Nothing is rendered from
a file except its own text, escaped; nothing is executed, imported, or handed to a
job. The only way a file reaches the factory is still a job that names it, and
every job's argv is fixed.

The scope is the whole device, which was a deliberate choice and not a default:
a reader confined to the repository cannot open the log you are trying to read.
What the reader refuses is refused **by name, before it asks whether the file
exists** — a reader that answers "not found" for `~/.netrc` still tells you
whether the file is there. `DENY` covers private keys and certificates
(`*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_ed25519`), `.netrc`,
`.git-credentials`, `.env` and `.env.*`, `secrets.local.json` (the file the
console writes, below), `.ssh`, `.aws`, `.gnupg`,
`.kube`, gcloud config, `.git/config`, and `/proc/<pid>/environ|mem|maps`. The
refusal is a sentence that says what it was and why, and `..` is resolved to a
realpath *before* the list is consulted, so `notes/../.netrc` is not an escape.

**The inbox.** A real `<input type="file">` in a real multipart form, because a
browser upload is the one thing an HTTP-only console cannot fake. What lands is
bytes in `evidence/ui/inbox/`, capped at 8 MB per file and 20 files, named with a
UTC stamp so two uploads of `note.txt` cannot overwrite each other, stored with
`xb` (never truncating), given a mode with no execute bit, and recorded in
`evidence/ui/audit.jsonl` with its size and sha256. A name cannot become a path:
`../../escaped.txt` is stored as `…-escaped.txt` in the inbox and nowhere else. A
file over the cap is refused with the count and the limit, and the inbox at its
limit says which file to remove. Deleting is by name from the inbox, never by
path, and it too is audited — the one delete this console performs is of a file
it received today.

Both halves disappear with `--no-files`: a console that cannot read a device must
not quietly keep receiving from a browser either. The startup line says, on the
first frame of the log, that `/files` reads this device and that there is no
login, so the default `0.0.0.0` bind is a decision an operator has been told
about rather than one they discover.

The path bar is a GET form, so it goes through the same soft-navigation path as a
filter: the page you were reading stays on screen while the next one arrives. A
Download is the one link marked `data-hard`, because fetching a binary through the
soft path would parse bytes as HTML and fall back to a reload.

## What it can reach

`/connectors` is the other half of the answer to "you cannot connect to anything
if you cannot read a file": the reader says what is on the disk, this says what
the disk can reach. Five rows — `github`, `model`, `osv`, `oidc`, `opa` — each
with what it powers, what it needs (the CLI, the variables, by name), and the
verdict of the last check.

**The page dials nothing.** Every other screen in this console is a reading of
local evidence; a screen that quietly opened a socket would take four seconds on
a plane and fail on an air-gapped host. So the check is a **named job**
(`connectors`), pressable from the page, with 2.5 s per connector, its own log
under `/jobs`, and one line in the audit trail like every other write. The result
is cached in `evidence/ui/connectors.json` with the time it was taken, and the
page renders the cache.

**Three states, and an admission.** Configured and reached (the row carries when
and how many milliseconds), configured and not reached (the row carries the real
error — `HTTP 401`, `URLError: <urlopen error …>`, the `gh` message — verbatim and
escaped), and not configured (the row names the variable or binary that is
missing, because "set an environment variable" is not an instruction). A
connector nobody has checked says **never checked**. That fourth fact is the
point: a panel that inferred "reachable" from a variable that happens to be set
would be exactly the black box this screen exists to answer.

**Nothing is checked that could not be.** A connector with no credential is not
dialled at all — `test_web` asserts the list of URLs touched, so a missing
`GH_TOKEN` means no `gh` process and no request. The one check that costs
anything uses `GET /v1/models`, a listing rather than a completion, so a health
check bills nothing.

**The key is named, and now it can be supplied.** The panel renders whether
`ANTHROPIC_API_KEY` is set and never its value; a key written through the console
lands in `secrets.local.json` (below), and the probe sends a key only to the
endpoint that key belongs to. The cached record holds the connector, the verdict,
the error and the timing — no header, no credential, no request body. A test puts
a canary key in the environment *and* writes one through the form, then asserts
the value appears in neither the page, the redirect, the audit line nor the
cache.

## The write model

The evidence server (`make dashboard`, port 8765) is read-only by construction.
The console is not, because "set up all the features" is not a read-only task.
So writes are narrowed to three shapes:

**1. Jobs.** Every button is a name in one registry (`factory/web/jobs.py`) with
a fixed argv, a timeout, a stated reason, and a `mutating` flag. Parameters
exist in exactly two places, the preflight profile and the run id, and both
are validated against whitelists *read from disk* before spawn. There is no
endpoint that accepts a command, and no `shell=True` anywhere. Every start and
finish is appended to `evidence/ui/audit.jsonl` with the argv, actor, exit code
and duration; the log lands in `evidence/ui/jobs/<id>/`. The client streams that
log into a right-hand side panel and offers the full page when it is done.

**2. One named credential, write-only.** `factory/secrets.py` is the third
write and the only one that stores a secret. The panel on `/connectors` offers a
closed set of eight variable names — a name outside that set is refused with the
set printed, so the file cannot become a general key-value store — and a
`POST /secrets` writes the value to `secrets.local.json`, mode `0600`, atomically
(`os.replace` on a temp file), gitignored, and refused by the file reader by
name. It is the one write that is **not** read back:

- the page shows the name, the source (environment or file), the size in bytes
  and when it was set — never the value, because the server never puts it in a
  template;
- the audit line carries the name, the byte count and the time, not a digest: a
  hash of a candidate key is an offline oracle for guessing it;
- **environment wins over the file**, so an orchestrator that injects a key is
  never overridden by something on disk, and `apply()` only fills what is absent;
- the runner calls `apply(".")` at startup, printing how many credentials it took
  from the file, so a run gets the same keys a click would use;
- a connector probe hands the token to the one child process that needs it
  (`gh`, through an explicit `env=`) and to nothing else in the process;
- **Forget** removes the name, and the last name takes the file with it. Both the
  set and the forget are audited once, with the name and the byte count.

**3. Policy edits.** `factory/policy/*.json` is the constitution, so it takes
three steps, not one:

1. **validate**, parse, check required keys per file, check every entry has an
   `id` and an effect in the engine's own vocabulary (`allow`, `deny`,
   `escalate`). A file that does not parse cannot be staged.
2. **stage**, a token is issued with a unified diff; nothing is written.
3. **apply**, the token is single-use, the file must not have moved since
   staging, the previous bytes are copied to `evidence/ui/backups/`, the file is
   written, and both hashes are audited. Any backup can be reverted, also
   audited.

The console makes exactly one kind of outbound request, and only when a person
presses **Check now** on `/connectors`: a named job, 2.5 s per connector, cached.
Rendering a page never opens a socket.

What the console will never do: merge, push, close a ticket, delete evidence,
read a secret back out of the file it wrote, or run an arbitrary command. (It can delete a file it received into its own inbox —
that is bytes the console put there today, not evidence.) Those stay human acts
with human evidence.

What this console does not yet show is the machine itself — the gates, lanes and
evidence in the order they run. `super-board.md` is the assessment of the one
project that does that well, and the short list of what is worth taking from it.

The same registry is the only write surface an assistant gets. `python3 -m
factory.mcp` publishes the console's reads and its named jobs over the Model
Context Protocol, so a desktop agent can ask what is blocking the gate or start a
simulation — through the same `resolve()` whitelist and into the same audit trail
as a click. There is no tool that takes a command, a path or an argv, and policy
edits are not exposed at all. See `mcp.md`.

## The client

`assets/app.js` is the whole client, ~450 lines, no framework: theme, density and
rail preferences, the command palette, the job side panel, the policy
stage → apply flow, pasted-diff review, and the row bookmarks described above.
Every behaviour degrades to a readable page if the script never runs, the palette
is server-rendered, the tables are server rendered, and a disabled button is
still a labelled button.

Three things about it were learned by using it, not by testing it:

- **A finished job does not reload the page.** It used to reload 900ms after a job
  exited cleanly, to pick up the new evidence. A three-second job therefore looked
  like a panel that appeared and then vanished, taking its log with it. The panel
  now stays, says the page behind it is a reading from before the job, and offers
  the reload as a button. The same fix removed the timed reload after a policy
  apply — the editor already holds exactly the bytes on disk, so there is nothing
  to reload. A revert still reloads, immediately and deliberately, because the
  file under the editor changed and the restored file is the confirmation.
- **Preferences are cookies as well as `localStorage`.** `localStorage` is what the
  script reads; the cookie is what the *server* reads, so `page()` renders
  `data-theme`, `data-density` and `data-rail` in the first painted frame. Before
  that, every navigation painted dark-and-open and then corrected itself in front
  of you, which read as the shell flickering.
- **No timer calls `location.reload()`.** Both remaining calls are the result of a
  person clicking something.
- **A rail click is not a page load.** The shell stays mounted and the client
  swaps the two regions that actually differ — `main.content` and the session row
  — from a document it fetched in the background. The rail never blinks, the
  address bar moves, the back button works, and the job panel survives a trip to
  another screen instead of being destroyed by a document swap. Hovering a
  destination starts the read, so a click is usually already answered (a warmed
  page is 15 seconds of freshness, and it is still a read of the evidence).
  Every step has a real-navigation fallback: an unsupported call, an unexpected
  document shape, or a non-200 response, and it does what the browser would have
  done. Filter forms take the same path, so narrowing a run list does not blank
  the screen either.
- **The client has its own end-to-end check.** `make e2e` drives the server over
  HTTP and cannot see a click, so `scripts/softnav.mjs` runs the client in jsdom
  against this console's own documents: 61 checks covering the swap, the
  re-binding of page hooks after it, the warmed destination, the filter form, the
  fallback, modified clicks, and the map — a node click filling the dialog,
  the address following it, closing giving the address back, and a `?node=` link
  opening the same panel with the script and without it, and `/files` — the rail click, the
  multipart form arriving with the swap, the path bar going through the soft path
  like a filter, and the download link marked so it never does. It is not in `make ci` because the build stays
  dependency-free — run it with `npm i --no-save jsdom && node scripts/softnav.mjs`.

No CDN, no web fonts, no icon package: the icons are 20 inline `<svg>` paths in
`components.py`, so the console works on an air-gapped host.

## Security posture

- **Same-origin writes only.** Every POST must carry `X-Foundry-Ui: 1` and, when
  a browser sends an `Origin`, it must match `Host`. That defeats the simplest
  cross-site write from another tab without pretending to be an auth system.
- **Traversal is refused** for `/evidence/…` (resolved realpath must stay under
  the evidence root) and for run ids (matched against the run list before any
  path is built).
- **The file reader reads the device and refuses credentials by name** — see
  above. It never executes or imports what it opens, it caps a download at 16 MB,
  and `--no-files` removes both the reader and the receiver. Unlike every other
  screen this one is a map of the machine: on a host you do not control, bind to
  `127.0.0.1`.
- **Escaping is the default.** All values go through `html.escape`; the few
  places that emit a component use `raw()`, so every one is a visible decision.
  The markdown reader escapes before formatting and refuses `javascript:` links.
- **No auth beyond the host**, exactly like the evidence server: bind it for a
  trusted network or behind the edge (governance §10). It is read-write, so
  treat the port like a shell on that host.

Binding: the server binds `0.0.0.0` by default because the preview environment
requires it. On a real host, pass `--host 127.0.0.1` unless the edge is in front.

## Testing

`factory/test/test_web.py`, 196 tests, and most of them are about refusal:

- every screen is balanced HTML, non-trivial, never double-escapes a component,
  and lights up exactly one rail item;
- every page tab marks exactly one active tab, and every run-detail tab renders;
- the run list's tabs partition the set (a filtered view is never larger than
  the full one);
- unknown job → 404 and nothing starts; parameter without a whitelist → 400;
  `sh -c` is not in any registry entry;
- POST without the guard header → 403; cross-origin POST → 403;
- unknown policy file, invalid JSON, missing keys, bad effect → 400 and the file
  on disk is byte-identical afterwards;
- apply writes a backup + audit line, a token is single-use, an edit that moved
  under you is refused, revert restores the original bytes;
- traversal → 404; PUT/DELETE/PATCH → 405; `javascript:` links neutralised;
- every class the screens emit has a rule in `app.css` (checked by hand with a
  class-set diff; a class that renders unstyled is how a theme rots).

## The end-to-end pass

`make e2e` (against a running console) drives the whole surface over HTTP the
way a browser does, and it exists because two of the bugs below were invisible
to the unit tests:

```
make ui                       # one terminal
PORT=8770 make e2e            # another
```

It walks every screen, every page tab, every run detail and its four tabs, every
policy file, then **follows every `href` it rendered** and requires a 200. It
starts a real job and follows it to `ok`, checks the audit trail, stages →
applies → reverts a policy edit and requires the file to be byte-identical
afterwards, and then proves the refusals still refuse: 403 without the guard
header, 403 cross-origin, 404 for an unknown screen, run, policy file or job,
405 for PUT/DELETE/PATCH, 400 for an unlisted job parameter, 404 for traversal
under `/evidence/` and in `?file=`. It also asserts that screens and the API
agree on how many runs exist. Every page is also required to carry the same session row between the top bar and the page, and the runs table to pin its head and name each row. Current score: **2696 checks, 0 failures.**

What it found, and what changed because of it:

| Symptom | Cause | Fix |
|---|---|---|
| The rail looked like a dark window with no options | only the current group shipped `open`, so four groups arrived folded and 12 destinations were hidden behind four words | every group ships open; only an explicit fold closes one |
| The rail auto-collapsed on a normal laptop window and showed bare icons | a width rule collapsed it under 1180px | no width rule; collapsed rail peeks open on hover or focus |
| The job panel vanished 3–5s after Simulate, Score evals or Review | the client called `location.reload()` 900ms after a job exited, throwing away the panel and its log | the panel stays and offers the reload; no timer reloads the page |
| Moving between screens flashed blank for about half a second | every response was `no-store`, so each navigation re-fetched 51KB of CSS, and the document had no background of its own until it arrived | static assets cached with an ETag, documents still `no-store`, canvas painted inline, page body cross-faded |
| The blank persisted even with the stylesheet cached and the canvas inline | the navigation itself: a full document load throws the shell away and waits for a new one, which a preview proxy makes visible | in-app links and filter forms swap `main.content` and the session row in place; hover prefetches; anything unexpected falls back to a real navigation |
| The policy round-trip left `budget.json` modified | the harness reverted whichever backup sorted last by filename (a name built from a hash), so it restored a different policy file | revert the backup the apply *reported*; the backups list is now ordered by modification time |
| `/library/R-005-…` was a dead link from the library table | the router lowercases the path, the slug match did not | case-insensitive slug match, with a test |
| "Raw ledger" 404'd on the legacy runs | the button rendered whether or not `ledger.jsonl` exists | the link only renders when the file does |
| `budget.json` could never be saved from the policy editor | the validator demanded a `"policies"` list from a file that is one number and a fraction | per-file required keys; `default_token_budget` treated as a scalar |
| `?file=` with a path in it silently rendered the first file | the screen fell back instead of refusing | the router 404s an unknown policy file |
| A run page claimed two `aria-current="page"` | tabs used the same value as the rail | tabs are `aria-current="true"`; `page` belongs to the rail alone |
| `GET /api/jobs` published `/home/<user>/…` paths | the job projection returned a host path | `log_url` is a console path; the host path stays in `job.json` |

## What is not here yet

- **No live forge view.** The queue screen reads evidence, not GitHub labels,
  because a token is still the open item. With a token, this is where a real
  queue belongs.
- **No auth.** See above.
- **No time series.** Spend and pass-rate are current-window numbers; a trend
  line needs history the evidence does not yet keep per day.
- **No browser e2e.** The screens are tested at HTTP level and for structure,
  not in a real browser; that gap is named rather than hidden. Every layout
  claim here was verified by reading the emitted HTML and the class contract, not
  by looking at pixels.
- **No saved views.** Databricks and Datadog both let an operator pin a filter;
  here the filter lives in the URL, which is the honest minimum.