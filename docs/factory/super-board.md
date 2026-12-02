# super-board, and what is worth taking from it

**Question:** what is [EricTechPro/super-board](https://github.com/EricTechPro/super-board),
the thing that was pointed at as "a meticulously planned software factory with
top-notch workflow visualisation", and which of its parts belong here?

**Short answer:** it is not a program that runs a factory — it is a **skills pack
plus a board** that makes an agent loop behave like one, and its visual layer is
the best-argued part of it. Foundry is already ahead of it on the things that
matter for correctness (a written gate contract, hash-chained evidence, a human
merge). What Foundry does not have is super-board's *legibility*: a picture of
the machine you can click, reasons for a card being stuck rolled up by cause, and
one exact next command per stuck thing. Those three are worth borrowing. Its
auto-merge, its job-queue throttle and its dependency on other people's skill
packs are not.

One caveat stated up front: this is a **reading** of the repository (358 files,
13 MB, MIT), not a run of it. It needs Claude Code, an authenticated `gh` and a
GitHub Project, none of which exist in this workspace. Where a claim rests on a
comment or a test rather than on something I executed, it is worded as such.

---

## 1. What it actually is

| | |
|---|---|
| Shape | 9 Claude Code **skills**, 9 slash commands, 6 guard **hooks**, 2 dynamic **workflows**, ~30 shell/Python dispatch scripts, a static site of generated pages |
| Code | ~8.3k lines of scripts, ~10.4k lines of tests, ~8.6k lines of skill documentation, 0 lines of application runtime |
| The "factory" | a **GitHub Project (v2)** with seven fixed columns: Backlog · Ready · Building · QA · Review · Blocked · Done |
| The workers | agent sessions. Build, QA and Review are *prompts* (`SKILL.md` + `run.md`), not services |
| State | the board and the repo. Nothing lives in a worker's context |
| Distance from here | it orchestrates `claude -p` / in-session workflow agents against GitHub; Foundry's runner owns its own run loop and evidence directory |

So it is not "a software factory" in the sense this repo means it. It is a
**protocol for making an agent behave like one**, and the protocol is enforced by
prose plus a handful of very opinionated scripts. That matters for what is
transferable: the scripts' ideas travel, the skills do not.

---

## 2. How a card moves

One diagram carries the whole design, and they put it in the README as a
GitHub-rendered mermaid graph — no JS, no build step:

```
Backlog → Ready → Building → QA → Review → [merge gate] → Done
                      ↑        |        |         |
                      └────────┴────────┴─────────┘   fail / bounce / stale base
                                        Blocked ← human gate or needs-you
```

The decisions behind it, in their own words, are the interesting part:

- **The board is the only state.** Every lane re-reads it, so a run survives
  Ctrl-C, a restart and a rate-limit pause, and `run` simply resumes each card
  from whatever column it is in. There is no run object to corrupt.
- **Waves are sized by the dependency graph, not by a worker count.** Before each
  wave the planner reads every queued card's `## Blocked by` section and
  dispatches every Ready card whose blockers have closed — "3 on a chained board,
  19 on a wide one". A dependency line it cannot read confidently is **never**
  treated as free; it is flagged for a human. That one sentence is the best
  safety rule in the repository.
- **The wave-start sweep.** A card parked on an issue that has since closed comes
  back to Ready on its own. Stuck work is not a ticket for a person; it is a
  condition re-evaluated each tick.
- **Builder pre-flight.** Before any Ready card is built, a cheap agent asks:
  already merged? already being built? same files as an open PR? unclear? If it
  cannot answer, the card is *skipped*, never built unchecked. Sequencing uses
  `blocked-by: #<lower>` so the same sweep frees it later.
- **The merge gate is a script, and it is the only merge path.** It takes an
  atomic `mkdir` lock, **inside** the lock merges the current base into a scratch
  worktree, runs the project's `verify_commands`, and only then squash-merges with
  `--match-head-commit <the head the reviewer actually reviewed>`. A push after
  review voids the evidence and the card gets a fresh review. Exit 7 = policy says
  a human merges; exit 8 = a human-only step is declared; exit 9 = the config has
  no usable checks, so nothing runs.
- **Merge serialised, review parallel.** Their own note explains why the mutex
  moved out of the orchestrator's promise chain and down into the gate: a JS
  promise cannot be seen by another process or another machine, and serialising
  the whole Review lane made review the throughput ceiling for work that never
  touches the base.

That is a factory whose *ordering* is right. Foundry's gate contract
(`factory/gates/quality-gate.md`) is deeper — findings, dispositions, sealed acceptance,
stall rule, commit-claim rule — but Foundry has no merge gate, because it has no
merge path at all, which is stronger. The transferable half is the **dependency-
aware dispatch plus sweep**, not the merge.

---

## 3. Why it feels good to use

Ease of use here is not decoration. It is four decisions, and each is cheap:

1. **One status command that tells the truth in one screen.** `super-board status`
   is read-only and prints four blocks: a kanban, the live workers with lane, card,
   attempt and duration, **block reasons grouped by cause** (`×7 ❓ unclear AC
   #12, #19 …`), the last five events with relative times ("4m ago"), and a health
   line. No dashboard, no web app — one screen that answers "what is going on and
   what is stuck, and why".
2. **Every stuck thing carries its own unblock.** The Blocked template is a fixed
   shape (cause glyph, what was tried, what is needed, `To unblock` with the exact
   command, `blocked-by:` line). The console prints the same commands; a human
   comments `done` and the next wave merges. Nothing is stuck *vaguely*.
3. **One page per concept, generated, and the build fails when it drifts.** The
   site nav, the landing page's cards and the skill tables in the README are all
   generated from a registry (`maps.json`, `SKILL.md` frontmatter) and
   `build_skillmap.py` / `sync_explore.py --check` **exit non-zero** if a page has
   no registry entry or a card is stale. Documentation rot is a build failure, not
   a chore.
4. **A writing standard with a test.** Commit, PR body, ticket, comment and PR-note
   formats live in one file; their `test_writing_format.py` checks the templates
   still match it, and "change the standard first, then the templates" is written
   down. That is the same instinct as `factory/gates/quality-gate.md` being the source of
   truth for `factory/runner/gates.py`: the document wins and the code is the bug.

---

## 4. How the visualisations are actually built

This is the part worth copying in some form, and it is much simpler than it looks.

**The stack is one HTML file per page, produced by a stdlib Python builder.** No
framework, no bundler, no runtime dependency, no CDN at page level. CSS and JS
are *inlined* by string substitution into a shipped template
(`_shared/shell.html`), and the build script prints the output path. Their build:

```
python3 diagrams/_shared/build_skillmap.py <map>   → diagrams/<map>/index.html
```

- **A shared shell** owns the frame: site nav, title + version pill, subtitle, the
  toolbar (search, filter segments, full screen, canvas), the scroll region, the
  order strip and the footer. Every map page therefore behaves identically.
- **Two ways to describe a map.** Either `map.py` returning a dict with raw inline
  SVG, or a **data-only** `map.json` rendered through a shared layout
  (`layout_sdlc.py`: six SDLC stage columns, categories side by side, each a chain
  of skills in trigger order, an "Anytime" band, empty stages greyed). The busy
  maps (117 nodes, 210 KB of JSON) are data; the layout is code once.
- **Every clickable thing carries `data-id`.** The page supplies two functions and
  one dictionary:

  ```js
  SMPAGE = { model: id => ({ accent, title, tags, blocks }), label: id => "…" }
  SMDATA = { search: { id: "text to match" }, filt: { id: ["value", …] } }
  ```

  `blocks` is `[{label, key, type, v, note}]` over ten types — `p`, `ul`, `ol`,
  `when` ("situation → action" rows), `flows` (chip sequences), `example`
  (label/content pairs, monospace when the content is a prompt), `chips`, `note`,
  `node` (arbitrary render function), plus collapsed `details`. A minimal
  markdown dialect (`**bold**`, `==mark==`, `` `code` ``, `[[id]]` for a tappable
  cross-reference) keeps the content compact.
- **Collapsed sections that summarise themselves.** A closed `details` still shows
  a one-line peek computed from its own content — "6 steps", "4 situations",
  "calls 12", or the first 70 characters. That single trick is why a 10-section
  node is readable: you scan peeks, open two.
- **Search dims, it does not filter.** Matching nodes stay lit, the rest go to
  `opacity` and a pill says "Showing design skills · 34 greyed out · Show all".
  The map never reflows while you type, so your mental picture survives.
- **Deep links open the thing, not the page.** `#<node-id>` opens that node's
  dialog, and a chip inside a dialog is `<button data-go>` that swaps the dialog
  in place. Every explanation is a URL away.
- **Canvas mode is a camera on the viewBox.** Pan, wheel/pinch zoom, +/−/Fit,
  and dragging a group or a node — all by writing `viewBox`. Collapsing a group
  shrinks its box, reflows the rows below it, redraws every edge that touched it as
  an elbow, and hides the shared trunks that no longer apply. Layout and collapse
  state persist per page in `localStorage`. ~130 lines, no library.
- **The page checks itself.** Separate headless-Chrome tests assert crossings,
  label overlap, lane containment, focus, drill-down and reduced motion; the pages
  workflow stamps the version from `VERSION` at publish so a page never carries a
  typed release number.

The `visual` skill (`visual.py`, ~900 lines, stdlib) is the general-purpose
version of the same idea: a JSON model of nodes/edges/views in, one self-contained
HTML page out, with a minimap, a node panel (what / when / how / source / upstream /
downstream), double-click drill-down with breadcrumbs, `#view=` deep links, search,
animated flow, SVG/PNG export and a headless-Chrome self-check. It is the same
trade Foundry already made: **a page is a build artifact, not an application.**

---

## 5. What Foundry does better, or should keep doing differently

Said plainly, because the borrowing list below is short and this list is not:

| Super-board | Foundry |
|---|---|
| Merges by itself (with size, money, auth and destructive-schema gates) | **no merge path at all**; merging is a human act, enforced server-side |
| Gate is a merge-time script plus prose in `run.md` | gate is a **written contract** (`factory/gates/quality-gate.md`) that a module must implement and a test must keep honest |
| Evidence = comments on an issue and a PR | evidence = a **hash-chained** run directory: journal + ledger verified before a run is displayed |
| Writes happen inside an agent's shell, screened by hooks | every write is a **named, audited job** in a registry, reachable from a button or from MCP |
| Depends on other people's skill packs by name (`mattpocock/skills`, `ponytail`, `impeccable`) | stdlib only, no new dependencies |
| Auto-merge needs `Bash(gh pr merge:*)` in an allowlist | the console cannot merge, push, close or delete — by construction |

Their own "Limits" section is honest about the first row's cost: "Missing,
unreadable or stale evidence is a hold for a person, never a pass." Foundry
already encodes that; it needs super-board's *front end*, not its *autonomy*.

---

## 6. What is worth taking

Four things, in the order I would do them.

### 6.1 A `/map` screen: the factory's own machine, clickable

The console can show 36 runs, 22 tickets, a gate, five policy files — and nowhere
can you see *the machine that produces them*. Today that shape exists only as
ASCII in `pipeline.md`, which is the right place for the contract and the wrong
place for the operator.

Borrow the mechanism, not the code:

- one new module, `mapdata.py`, beside `factory/web/data.py`, holding the model as data: nodes for every gate
  (0–7), every playbook, every job in the jobs registry, every evidence artifact,
  every terminal state; edges for the real order (`intake → gate 1 → build → gate
  3 → push → review → gate 5 → done`), with the failure edge to `needs-help`;
- one screen rendering it as inline SVG from the console's own tokens — no new
  CSS vocabulary, no new dependency, same first paint;
- **one dialog per node** answering five questions: *when* it runs, *what it
  checks*, *what it writes* (evidence path), *what sends work back*, and *where the
  contract lives* (`factory/gates/quality-gate.md`), with the naive version of the
  map's headline sentence on top;
- search that dims, filter segments for the five section hues the console already
  has, `#<node>` deep links that open a node, and a "Contract" chip on nodes whose
  rule is load-bearing.

Scope discipline: **no canvas mode, no drag, no export** in the first cut. Those
are the parts that cost weeks and are worth days only after people ask for zoom.
And the map must be generated from the same registry the job buttons come from, or
it becomes the doc that lies.

Cost: a data module plus ~250 lines of screen and ~80 of CSS. Risk: it is a
picture of a contract that changes — mitigated by the next item.

### 6.2 Stop-reason rollup on the Deck

The board's headline today is `runs 54 · done 20 · needs_help 34 · gate pass rate
0.37`. Thirty-four is a number, not information. Super-board's status prints:

```
▎Block reasons
   ❓ ×7   unclear AC        #12, #19, #23, #24, #26, #28, #31
   🙋 ×3   needs-you         #14, #16, #17
```

Forty lines of rendering turn "a third of my board is stuck" into "seven are
unclear, three need a reviewer, two are code". Foundry already has the raw
material — dispositions, stop rules, `agent-needs-help` reasons in the run
journal — so this is a grouping and one filtered link per group, not new data.

Cost: a function in `factory/web/data.py` and a block in the deck. Highest
information-per-line of anything on this list.

### 6.3 "To unblock" with the exact command, on the run

Every stuck run should say what a person does next, in the imperative, with
something copyable: the label to change, the job to run (`simulate`, `evals`,
`preflight`), `python3 -m factory.runner.runner replay <run-id>` for the trace, or
"open PR #34 and merge it" — quoted from the component that refused, never
retyped by whoever wrote the ticket. Super-board's Blocked template
exists for exactly this and their exit-8 path prints `needs-you: <command>` lines
from the gate itself — the command comes from the component that refused, never
from the person writing the ticket.

This is also the cheap fix for the blank-page class of complaint: a stuck screen
that names the next action is never mistaken for a broken one.

### 6.4 A screens registry, so the chrome cannot drift

Rail, command palette and any landing cards should read one table of destinations
(name, path, section, blurb, icon), and a test should fail when a screen exists
without an entry, or an entry without a screen. Super-board makes this a build
failure for its site; the console deserves the same, because the rail, `⌘K` and
breadcrumbs are already three renderings of one fact.

Cost: small, mechanical, and it makes 6.1 safe.

**Two cheaper things while we are here:** the pipeline page can carry a GitHub-
rendered mermaid graph (no JS, no CDN, no build — GitHub draws it), and the docs
link check that `make lint` already runs is the same "stale docs fail the build"
instinct, so it only needs to be pointed at the map's node ids.

---

## 7. What not to take

- **Auto-merge.** Their gate is careful and their policy file is good, and it is
  still the wrong shape here: the run would be grading its own homework and then
  landing it. Foundry's rule — no merge path, human merges — is a feature to
  protect, and the MCP server was built to keep it that way.
- **The throttle stack.** Six gates before a spawn (orphan scan, lockfile,
  assignee claim, worker cap, GraphQL budget, tick floor) exist because their
  workers all share one GitHub quota and one board. Foundry's runs are local
  processes with per-run evidence; the equivalent guard is budget and concurrency
  in `jobs.py`, not GitHub etiquette.
- **The skill-pack dependency.** Their lanes fail when `mattpocock/skills` is
  absent; a factory that cannot run without a third-party prompt pack is a
  factory with an unpinned dependency. Foundry's prompts and rules live here.
- **The canvas, minimap and drag.** Beautiful, and the last thing a console with
  17 screens needs. Zoom is a feature request, not a foundation.
- **Their fonts.** The design-audit page loads Google Fonts. This console ships
  none, and that stays true.

---

## 8. If you want it

The plan I would defend, smallest first:

1. **6.2 + 6.3 together** — **done.** `data.stop_reasons()` groups the stopped
   runs by cause; the overview rolls them up with a next step per cause; the runs
   list names the cause on each stuck row; a stopped run's page opens with
   `What this run needs` and the exact thing that unblocks it. The reading also
   rides on the MCP board call. On this evidence directory: 34 stuck runs, four
   causes — 13 no acceptance criteria, 13 open design questions, 4 failed checks,
   4 exhausted budgets.
2. **6.4** — **done.** `factory/web/registry.py` is one row per destination
   (label, rail verb, icon, and the question the screen answers). The rail, the
   palette, the title, the breadcrumb and `<body data-group>` read it, and the
   tests hold it against the router in both directions: a screen served without a
   row fails, and so does a row with no screen.
3. **6.1** — **done.** `/map`: 17 nodes (seven gates, four lanes, four rules,
   three endings) over four columns, with a dialog per node answering *when /
   what / what it writes / what stops here / where the contract lives*. Search and
   a kind filter dim rather than remove, `?node=` deep links open the same panel
   with or without the script, and the geometry is tested: no route crosses a box
   that is not its own. Canvas, drag and zoom are not in it — as agreed.
4. **Done** — the counts are on the map, and they are not a dashboard. Each node
   carries two numbers read on the request: runs that reached it, and runs that
   stopped there (amber, at the head of the box). They come from what the runner
   already writes, so the node counts and the overview's reason groups are the
   same numbers, and a test holds them equal. On this factory the picture reads:
   54 runs in, 41 claimed, 24 built, 20 reviewed, 20 done — and the four amber
   numbers are the four causes. The biggest loss is at the ticket, not the build.
   A step the console cannot see (a merge, a job, a policy read) carries no
   number and says why. `?live=0` shows the machine without the state.

Say the word on 1 and I will do it; 3 is the one worth signing off on separately,
because it adds a screen and a data module that the rest of the console does not
depend on.
