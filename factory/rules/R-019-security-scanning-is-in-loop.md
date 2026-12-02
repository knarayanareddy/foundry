# R-019 — Security scanning runs in-loop, and a scan that cannot run says so
- **Source:** gap-closure plan 06 (factory-research/06-gap-closure-plan.md,
  gap 9): the platform transform had no dependency/CVE scanning in the run
  loop; the OpenJCockpit research sweep showed their scanner is a CI-time
  afterthought. Foundry puts it where the diff is. Adopted 2026-12-02.
- **Rule:** every run scans the branch diff for security-relevant changes
  (dependency manifests, crypto/API sinks, dangerous patterns) BEFORE the
  review gate, using a stdlib-only scanner with a justifiable allow-list as
  data. A scan that cannot run (missing tool, unreadable diff, provider
  gap) is a NAMED skip event in the run log — never a silent pass, never a
  crash: the run continues with the gap on the record. Findings are
  dispositions (R-011), not prose.
- **Enforcement:** `factory/runner/scan.py` (scan_diff, allow-list loader,
  finding shapes) + `runner._scan_gate` in the tick flow +
  `factory/scan-allowlist.json` (the data) + `diff_provider` config seam
  (an adapter without git.diff degrades to the named skip, R-019's whole
  point).
- **Adoption test:** `factory/runner/test/test_scan.py` (manifest diffs
  flagged; allow-listed paths skipped WITH a reason; the skip event when no
  diff provider exists; finding disposition round-trip) + runner tests
  asserting the gate runs between build and review.
- **Status:** adopted
- **Review:** 2026-12-02
