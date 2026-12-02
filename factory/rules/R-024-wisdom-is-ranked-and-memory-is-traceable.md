# R-024 — Wisdom gets a ranked shortlist; organizational memory is data, wrapped and traceable
- **Source:** gap-closure plan 06 (gap 4): the wisdom stage read the repo
  blind and every run started amnesic. Stdlib-only means keyword + AST
  retrieval, not embeddings — the quality ceiling is named HERE so nobody
  oversells a shortlist ranker as semantic search, and the `rank_fn` seam
  is the documented upgrade path when a real model is wired. Org memory
  beyond the repo (Slack/Jira/Notion) is org-scale, §7. Adopted 2026-12-02.
- **Rule:** (a) The codebase index is stdlib-only: per-file path/LOC/content
  hash/last-touched commit (injectable `git log` seam — unknown, never
  guessed), an `ast` import graph resolved to in-repo paths, and a keyword
  inverted index over identifiers, comments, AND path segments. Staleness
  is the tree hash: an unchanged tree is served from cache, a changed one
  rebuilds, a corrupt cache rebuilds instead of failing. (b) The wisdom
  shortlist ranks by keyword IDF plus a capped import-adjacency bonus, ties
  break on path — same tree, same query, same order, always — and the
  ranking used is recorded in provenance (tree hash + selected paths on
  the ledger). (c) Cross-run memory (`factory/memory/decisions.jsonl`) is
  append-only and hash-chained with the journal discipline; every entry
  carries `run_id` + `ledger_head` so injected memory is traceable to its
  evidence; entries are previous runs' model-generated prose, so rendering
  into a prompt MUST pass `wrap_untrusted` — one run's memory is not an
  injection vector into the next. (d) Both features are opt-in
  (`codebase_index`, `org_memory` profile keys, default off — the house
  rule: defaults preserve) and a broken index or memory degrades to a NAMED
  journal event, never a dead run.
- **Enforcement:** `factory/runner/index.py` (build_index, IndexStore,
  scan_tree/tree_hash, shortlist/default_rank with the injectable `rank_fn`,
  render_shortlist) + `factory/runner/memory.py` (MemoryLog append/read/
  recall/render, kind schema, memory_digest) + `runner._research_context`
  (wrapped injection + research provenance events) + `runner._finish`
  (disposition append, redacted, with the ledger head) + `agent.
  build_wisdom_prompt(context=)` + profile keys.
- **Adoption test:** `factory/runner/test/test_index.py` (24 tests:
  tokenizer; per-file entries; import graph incl. submodule + relative
  imports; skip dirs/binary/unparsable-python; injected and real-git last
  commit; keywords cover identifiers/comments/paths; staleness — cached,
  content-change, add/remove, corrupt, version, atomic save, explicit path)
  + `factory/runner/test/test_memory.py` (24 tests: chain verifies strict;
  resume; torn tail; kind/run_id/reserved-field validation; recall
  recency + query ranking determinism + kind filter; render provenance
  incl. unanchored; digest stability; the poisoned-summary injection
  posture — payload stays between the markers; runner integration —
  disposition with the finish ledger head, wrapped memory in the wisdom
  context, index shortlist + research provenance, defaults unchanged,
  broken memory/index degrade to named events, refusal runs still
  disposition) + `factory/runner/test/test_mcp.py` (`foundry.index_search`
  over a fixture repo: relevance, adjacency, cache reuse, honest errors) +
  `test_profiles.py` (key validation + passthrough; shipped profiles keep
  the pre-G2d defaults).
- **Status:** adopted
- **Review:** 2026-12-02
