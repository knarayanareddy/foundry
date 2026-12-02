# The machine room

The UI layer for the whole factory. `make ui` → <http://localhost:8770>.

It is not a dashboard bolted onto a CLI. It is the surface a person uses to
*operate* the factory — see what ran, read the trace, change policy, score the
evals, review a diff, verify evidence, and set the thing up — while every write
goes through a named, audited path.

## Why it looks like this

The build is an instrument, so the UI is an instrument panel: graphite ground,
one monospace stack, phosphor amber for anything that needs a human, signal
cyan for anything that is settled, red only for broken things.

What that rules out, deliberately:

- **no purple, no gradients, no glass, no blur.** Colour is state, not mood.
- **no decorative icons.** A tag, a hairline, a corner tick. If a mark does not
  carry information it is not on the screen.
- **no entrance animations.** Motion means *live*: one breathing pip on an
  unfinished queue, a clock, a log that grows. Nothing else moves.
- **no cards floating in a void.** Panels are plates with corner ticks and a
  numbered header (`01.3`), so a sentence in a review can say "01.3 is wrong"
  and everyone knows where to look.
- **density over airiness.** Tabular numerals, right-aligned counts, uppercase
  9.5px labels at 0.18em. This is read at a glance, not scrolled like a blog.

The identity is one decision applied everywhere: *a control room, not a
website*. That is also why there are no stock photos, no illustrations and no
"Welcome back, Alex" greeting — this tool does not know your name and has
nothing to say about your day.

## The fifteen screens

| # | screen | the question it answers |
|---|---|---|
| 01 | **Deck** | what is happening now: throughput, spend, gate pass rate, integrity, eval health, readiness |
| 02 | **Runs** | every run on disk, filterable; one run opens its verified trace, budget, artifacts, ledger tail |
| 03 | **Tickets** | which tickets have evidence, and why this is *not* the forge queue |
| 04 | **Quality gate** | the contract: what blocks "done", what is flagged, which dispositions clear a finding |
| 05 | **Policy** | admission, budget, paths, stages, tools — read, stage, diff, apply, revert |
| 06 | **Access** | members, roles, teams, OIDC presence, the files governance protects |
| 07 | **Models & cost** | stage → model routing, rates, tokens by stage, measured vs estimated dollars |
| 08 | **Rules & playbooks** | the 25 rules, the playbooks handed to an agent, the gate contracts — readable in place |
| 09 | **Monitoring** | synthetic checks, and an honest empty state when they have never run |
| 10 | **Evals** | the frozen cases scored now, baseline drift, and what is *not* scored |
| 11 | **Review** | run the first-party pass on the branch, or paste any diff |
| 12 | **Evidence** | every chain, verified before shown; sealed exports; G4 artifacts |
| 13 | **Security** | secret patterns, the entropy rule, the allowlist, scan artifacts |
| 14 | **Setup** | nine steps from clone to working loop, each state checked on this request |
| 15 | **Job log** | the registry of things a button may do, and the audit trail of what it did |

## The write model

The evidence server (`make dashboard`, port 8765) is read-only by construction.
The machine room is not — because "set up all the features" is not a read-only
task. So writes are narrowed to two shapes:

**1. Jobs.** Every button is a name in one registry (`factory/web/jobs.py`) with
a fixed argv, a timeout, a stated reason, and a `mutating` flag. Parameters
exist in exactly two places — the preflight profile and the run id — and both
are validated against whitelists *read from disk* before spawn. There is no
endpoint that accepts a command, and no `shell=True` anywhere. Every start and
finish is appended to `evidence/ui/audit.jsonl` with the argv, actor, exit code
and duration; the log lands in `evidence/ui/jobs/<id>/`.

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

What the UI will never do: merge, push, close a ticket, delete evidence, or run
an arbitrary command. Those stay human acts with human evidence.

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
  treat the port like a shell on that host — which is why it defaults to
  `127.0.0.1`... see below.

Binding: the server binds `0.0.0.0` by default because the preview environment
requires it. On a real host, pass `--host 127.0.0.1` unless the edge is in
front.

## Testing

`factory/test/test_web.py` — 46 tests, and most of them are about refusal:

- every screen is balanced HTML, non-trivial, and never double-escapes a component;
- unknown job → 404 and nothing starts; parameter without a whitelist → 400;
  `sh -c` is not in any registry entry;
- POST without the guard header → 403; cross-origin POST → 403;
- unknown policy file, invalid JSON, missing keys, bad effect → 400 and the file
  on disk is byte-identical afterwards;
- apply writes a backup + audit line, a token is single-use, an edit that moved
  under you is refused, revert restores the original bytes;
- traversal → 404; PUT/DELETE/PATCH → 405; `javascript:` links neutralised.

## What is not here yet

- **No live forge view.** The queue screen reads evidence, not GitHub labels,
  because a token is still the open item. With a token, this is where a real
  queue belongs.
- **No auth.** See above.
- **No time series.** Spend and pass-rate are current-window numbers; a trend
  line needs history the evidence does not yet keep per day.
- **No browser e2e.** The screens are tested at HTTP level and for structure,
  not in a real browser; that gap is named rather than hidden.
