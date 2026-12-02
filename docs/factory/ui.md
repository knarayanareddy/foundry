# The console

The UI layer for the whole factory. `make ui` → <http://localhost:8770>.

It is not a dashboard bolted onto a CLI. It is the surface a person uses to
*operate* the factory — see what ran, read the trace, change policy, score the
evals, review a diff, verify evidence, and set the thing up — while every write
goes through a named, audited path.

## What it is modelled on, and what was taken from each

The layout is not invented. Five products that people operate all day were read
first, and each contributed one structural decision. Nothing was copied
visually — no logo, colour or copy — but the *arrangement* is theirs.

| Product | What was studied | What the console took |
|---|---|---|
| **Salesforce Lightning** | `slds` navigation guidelines, the tabs component, global navigation | Two-tier chrome: a global bar, then a page header with breadcrumbs, a title, and **scoped tabs** that never hide the active one. Detail pages put related records in tabs, not in a long column. |
| **Databricks** | the workspace navigation redesign, the Jobs & Pipelines page | One **left rail**: `+ New`, pinned universal destinations, then grouped product areas. Page = big title → underline tab row (`Jobs & pipelines \| Runs`) → filter strip → dense table with two-line cells. |
| **Datadog** | the navigation redesign, the `druids` component set | A dark high-contrast rail with a **search pill** ("Go to… ⌘K") and the account block pinned at the bottom; `ProductHeader` = title + tabs + right-aligned controls; **SidePanel** sliding in from the right for a running thing. |
| **PagerDuty** | the incident detail page | Detail tabs that split one object into several honest views — `Alerts \| Status Updates \| Timeline \| …` — with a secondary strip for filters and paging, and a lifecycle badge instead of a boolean. |
| **Kong Konnect** | the design-system write-up, `@kong/design-tokens`, `page-layout` | Deep-navy rail with **one filled pill** for the current area; the section title carries an icon and a primary split action on the right; tables have muted semibold headers, two-line name cells, inline chips, and a `1–8 of 42` footer. Tokens are semantic first, component overrides second. |

Three things follow from that reading and are the reason the page looks the way
it does:

1. **Navigation state is a place, not a menu.** Every screen lives at a URL, the
   rail marks exactly one item `aria-current="page"`, and the command palette is
   a search over the same destinations — not a second, drifting source of truth.
2. **Tabs structure a page; segments refine it.** Tabs change *which view of the
   object* you are reading (Trace / Artifacts / Ledger / Budget). Segmented
   controls narrow the rows inside it (All runs / Agent-done / Needs a human /
   No chain). Mixing the two is what makes enterprise UIs feel arbitrary; keeping
   them distinct is what makes them learnable.
3. **Density is a preference, not a stance.** Comfortable by default, compact on
   one click, and both light and dark ship — Databricks and Datadog both do this,
   and operators sit in front of this thing for hours.

## Tokens

Two tiers, as Kong describes it: **semantic** tokens in `:root`
(`--surface`, `--border`, `--text-3`, `--ok-bg`, `--brand`), then components
built only from those. `[data-theme="dark"]` overrides the semantic layer and
nothing else; `[data-density="compact"]` changes `--row` from 44px to 34px and
one table padding. A new component that reaches past the semantic layer is a
bug, because that is the only thing keeping dark mode honest.

The rail is the one place with its own palette (`--rail`, `--rail-2`,
`--rail-text`, `--rail-muted`), since it is inverted in both themes.

## The shell

```
┌ rail ────────────┐ ┌ page header band ─────────────────────────────┐
│ mark             │ │ Factory / Observe / Runs                      │
│ ⌘K search pill   │ │ Runs                    [Simulate]  (actions)  │
│ Observe          │ │ 36 run directories, 0 unreadable.            │
│  · Overview      │ │ All runs 36 │ Agent-done 14 │ Needs a human 22│
│  · Runs          │ ├───────────────────────────────────────────────┤
│  · Tickets       │ │ [filter box]                           36 of 36│
│ Govern …         │ │ table …                                       │
│ Operate …        │ │                                               │
│ Prove …          │ │                                               │
│ Configure …      │ │                                               │
│ ● chains ok      │ │                                               │
│ health chips     │ │                                               │
│ [theme][density] │ │                                               │
└──────────────────┘ └───────────────────────────────────────────────┘
```

- The **rail** is fixed and grouped into five verbs — Observe, Govern, Operate,
  Prove, Configure — so the nav explains the model instead of listing files.
- The **header band** is one `head()` call: breadcrumb, `h1`, description,
  right-aligned actions, tab row. It is sticky and bleeds to the content edges,
  so it reads as a band and not as a floating heading.
- The **rail footer** states the factory's own health in words
  (`22 need help`, `chains verified`, `evals 10/10`) plus the build stamp. If a
  probe throws, the chip says `probes failing` — the chrome never blanks.

## The fifteen screens

| # | screen | the question it answers | tabs |
|---|---|---|---|
| 01 | **Overview** | what is happening now: throughput, spend, gate pass rate, integrity, eval health, readiness | — |
| 02 | **Runs** | every run on disk | All runs / Agent-done / Needs a human / No chain |
| 02·1 | **Run detail** | one run, verified | Trace / Artifacts / Ledger / Budget |
| 03 | **Tickets** | which tickets have evidence, and why this is *not* the forge queue | — |
| 04 | **Quality gate** | the contract: what blocks "done", what is flagged, which dispositions clear a finding | — |
| 05 | **Policy** | admission, budget, paths, stages, tools — read, stage, diff, apply, revert | file switcher on the editor |
| 06 | **Access** | members, roles, teams, OIDC presence, the files governance protects | — |
| 07 | **Models & cost** | stage → model routing, rates, tokens by stage, measured vs estimated dollars | — |
| 08 | **Rules & playbooks** | the 25 rules, the playbooks handed to an agent, the gate contracts | Rules / Playbooks / Gate contracts |
| 09 | **Monitoring** | synthetic checks, and an honest empty state when they have never run | — |
| 10 | **Evals** | the frozen cases scored now, baseline drift, and what is *not* scored | — |
| 11 | **Review** | run the first-party pass on the branch, or paste any diff | — |
| 12 | **Evidence** | every chain, verified before shown; sealed exports; G4 artifacts | Chains / Sealed & live / Decisions |
| 13 | **Security** | secret patterns, the entropy rule, the allowlist, scan artifacts | Patterns / Allowlist / Scans |
| 14 | **Setup** | nine steps from clone to working loop, each state checked on this request | — |
| 15 | **Job log** | the registry of things a button may do, and the audit trail of what it did | — |

## The write model

The evidence server (`make dashboard`, port 8765) is read-only by construction.
The console is not — because "set up all the features" is not a read-only task.
So writes are narrowed to two shapes:

**1. Jobs.** Every button is a name in one registry (`factory/web/jobs.py`) with
a fixed argv, a timeout, a stated reason, and a `mutating` flag. Parameters
exist in exactly two places — the preflight profile and the run id — and both
are validated against whitelists *read from disk* before spawn. There is no
endpoint that accepts a command, and no `shell=True` anywhere. Every start and
finish is appended to `evidence/ui/audit.jsonl` with the argv, actor, exit code
and duration; the log lands in `evidence/ui/jobs/<id>/`. The client streams that
log into a right-hand side panel and offers the full page when it is done.

**2. Policy edits.** `factory/policy/*.json` is the constitution, so it takes
three steps, not one:

1. **validate** — parse, check required keys per file, check every entry has an
   `id` and an effect in the engine's own vocabulary (`allow`, `deny`,
   `escalate`). A file that does not parse cannot be staged.
2. **stage** — a token is issued with a unified diff; nothing is written.
3. **apply** — the token is single-use, the file must not have moved since
   staging, the previous bytes are copied to `evidence/ui/backups/`, the file is
   written, and both hashes are audited. Any backup can be reverted, also
   audited.

What the console will never do: merge, push, close a ticket, delete evidence, or
run an arbitrary command. Those stay human acts with human evidence.

## The client

`assets/app.js` is the whole client, ~250 lines, no framework: theme and density
preferences, the command palette, the job side panel, the policy stage → apply
flow, and pasted-diff review. Every behaviour degrades to a readable page if the
script never runs — the palette is server-rendered, the tables are server
rendered, and a disabled button is still a labelled button.

No CDN, no web fonts, no icon package: the icons are 20 inline `<svg>` paths in
`components.py`, so the console works on an air-gapped host.

## Security posture

- **Same-origin writes only.** Every POST must carry `X-Foundry-Ui: 1` and, when
  a browser sends an `Origin`, it must match `Host`. That defeats the simplest
  cross-site write from another tab without pretending to be an auth system.
- **Traversal is refused** for `/evidence/…` (resolved realpath must stay under
  the evidence root) and for run ids (matched against the run list before any
  path is built).
- **Escaping is the default.** All values go through `html.escape`; the few
  places that emit a component use `raw()`, so every one is a visible decision.
  The markdown reader escapes before formatting and refuses `javascript:` links.
- **No auth beyond the host**, exactly like the evidence server: bind it for a
  trusted network or behind the edge (governance §10). It is read-write, so
  treat the port like a shell on that host.

Binding: the server binds `0.0.0.0` by default because the preview environment
requires it. On a real host, pass `--host 127.0.0.1` unless the edge is in front.

## Testing

`factory/test/test_web.py` — 50 tests, and most of them are about refusal:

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
