# R-006 — A review's findings live in the body *and* the inline comments
- **Source:** independent review 2026-12-01 (F4), `deliveries/2026-12-01-independent-review.md`;
  Qodo posts line findings outside the review body, so a body-only read reports
  green on unfixed issues — a false pass is worse than a loud failure.
- **Rule:** A completed review means every finding the reviewer posted on the
  current head has been read. Findings from `pulls/{n}/reviews` and
  `pulls/{n}/comments` count the same; a comment on an older commit is not
  evidence; an unlabelled comment blocks at `INLINE_DEFAULT_SEVERITY` rather
  than being treated as a nit; and if the comment endpoint cannot be read, the
  review is `failed`, never clean.
- **Enforcement:** `factory/runner/qodo.py::parse_inline_comments` +
  `review_from_gh`; `factory/runner/forge.py::GhForge.review_for` fetches both
  endpoints and fails loud when the second one is unreadable.
- **Adoption test:** `factory/runner/test/test_qodo.py::InlineCommentTests`,
  `factory/runner/test/test_gfforge.py::ReviewEndpointTests`
- **Status:** adopted
- **Review:** 2026-12-01
