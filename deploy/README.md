# Deploy — what can ship where, honestly

## What ships today: the status page (static, zero risk)

`deploy/vercel.json` regenerates `evidence/final/status.html` at build time
(`make status-page` equivalent) and serves `evidence/final/` as the site root.
Self-contained HTML (inline CSS, zero external refs), so it renders identically
on Vercel, in the repo viewer, and offline. Every PR gets a preview deploy —
which also gives the synthetic monitor (`factory/monitor.py`) a real remote
target via `PULSE_MONITOR_URL` once a deploy exists.

**Activate (owner, ~3 min):** Vercel dashboard → New Project → import the repo →
Framework preset "Other" → Root Directory stays at repo root (vercel.json is
picked up automatically) → Deploy. Or CLI: `vercel --prod` from the repo root
(the file is read from there; this directory documents it and holds future
adapters).

**Troubleshooting — connector token denied (hit 2026-12-01):** an AI-assistant
deploy attempt via the connected Vercel app authenticated fine but every
project-level call returned `Access denied … lacks permission for this action
or scope` (the account shows a `limited` flag). Nothing was created. Fix:
Vercel dashboard → Settings → Tokens → regenerate/re-scope the connector token
with project + deployment permissions (and check team scope), then retry — or
just use the dashboard/CLI path above, which needs no token at all.

## What does NOT ship today: the Pulse API (named blockers)

Pulse is a **long-running stdlib server with SQLite state**. Vercel's Python
functions are request-scoped and the filesystem is ephemeral — SQLite writes do
not persist between invocations. Shipping the API as-is would be a fake deploy.
Honest options, in order of effort:

| Option | What changes | Verdict for the hackathon |
|---|---|---|
| A. Static status page only | nothing | **shipped path** (above) |
| B. Hosted container (Fly.io / Railway) | nothing — `pulse.server` runs as-is with `PULSE_DB` on a volume | best effort/reward if a live API demo is wanted; owner decision |
| C. Vercel function adapter + managed DB (Turso/Neon) | rewrite `store.py` behind the same interface, wrap handler | a real ticket — file it as one; not during the hackathon window |

If B or C is chosen, the monitor's remote mode already works against it
(`PULSE_MONITOR_URL` + `PULSE_MONITOR_TOKEN` secret) — no code change needed
for observation.

## Deploy safety

- Deploys are **environments** in governance terms: required reviewers on any
  production environment (`governance.md` §5 item 3).
- `deploy/**` is guarded-path material (CI/trust-root adjacent) → human review
  even when the quality gate is met.
- No deploy config in this repo touches secrets; the monitor token lives in the
  forge secret store, referenced by the `monitor` workflow only.

## Runner deployment profiles (`deploy/profiles/`)

The platform transform (§7, `docs/factory/platform-transform.md`) adds
OpenJCockpit-style deployment profiles for the **factory runner** — one JSON
file per deployment shape, validated loudly at load (unknown key or profile →
`ProfileError`, never a silent default):

| Profile | Agent | Forge | Budget | For |
|---|---|---|---|---|
| `local` | stub | stub | off | `make simulate`, offline demos — must never need credentials |
| `ci` | claude | gh | 120k tokens | GitHub Actions (`factory-*.yml`) |
| `vm` | claude | gh | 120k tokens | systemd/cron on a VM/VPS |
| `k8s` | claude | gh | 120k tokens | job-per-ticket; cluster owns resource limits |

```bash
python3 -m factory.runner.runner profiles            # list what ships
python3 -m factory.runner.runner preflight --profile ci   # is this host ready?
python3 -m factory.runner.runner tick --profile vm --repo owner/name
```

The 120k ceiling is the OpenJCockpit+ simulation's `BUDGET` constant (R-014):
the documented failure it prevents is an agent burning 412k tokens against a
timeout with no meter. `deploy/**` is guarded-path material — profile changes
need human review like any deploy config.
