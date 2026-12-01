# evidence/ — the metadata exhaust

Every claim in a submission links an artifact here.

- `runs/<run-id>/` — one folder per factory run: `run-log.md` (timestamped stages),
  `state.json` (run state, supplementary — labels on the ticket are the source of truth),
  redacted transcripts, review findings + dispositions.
- `security/` — Arnica scan records + dispositions (Stage 2).
- `decisions/` — Agent Session Review exports (Stage 2).
- `final/` — final-run evidence + submission proof (Stage 3).

Redaction rule: no tokens, webhook URLs, private hostnames, or unredacted portal
screenshots ever land here or in public posts.
