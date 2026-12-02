# R-022 — Operator login is one command, the token cache never leaks, and the gate names its fix
- **Source:** gap-closure plan 06 (gap 1): R-018 verifies tokens; the
  operators still hand-rolled curl pipelines. OpenJCockpit's control
  service owns the session; Foundry owns no daemon — so acquisition is a
  CLI grant + cache, and ergonomics without a session service (§7).
  Adopted 2026-12-02.
- **Rule:** token acquisition is a first-class, offline-testable command:
  `python3 -m factory.runner.oidc login` performs client-credentials or
  RFC 8628 device flow (plain urllib POSTs), caches the token `0600` with
  tmp+replace atomicity, refreshes via the refresh grant, and falls through
  to a full login when rotation invalidated the refresh (`invalid_grant`).
  The token, the client secret, and IdP error bodies are NEVER printed or
  written anywhere but the cache; OIDC error codes (`authorization_pending`,
  `slow_down`, …) are control flow, not errors. The production profiles
  (ci/vm/k8s) carry `require_operator_token: true` — a tick without a
  verified cache is refused with a message naming the login command;
  preflight refuses a profile that demands identity without
  `token_file`/`oidc_jwks`. The live-IdP proof (`deploy/keycloak/
  e2e-oidc.sh`) is WRITTEN, not run, until an operator executes it on a
  Docker machine — the honesty note is in the script header and the README.
- **Enforcement:** `factory/runner/oidc_login.py` (grants with injected
  `post`/`sleep`/`clock` seams, cache read/write, `acquire_token` order:
  fresh cache → refresh → grant; CLI `login` with `--profile`) +
  `oidc.py` dispatch + `runner._operator_token_check` (cache JSON or bare
  JWT; refusal → ledger event + needs-help) + `deploy/profiles/{ci,vm,k8s}.json`
  gate keys + `.gitignore` (`.factory/`).
- **Adoption test:** `factory/runner/test/test_oidc_login.py` (38 tests:
  endpoint convention; HTTP-error → OidcLoginError code mapping; grant
  forms incl. public client without secret; device flow pending/slow_down/
  expired/denied/ceiling with fake clock; cache 0600 + atomic + bare-JWT
  read; freshness leeway boundary; acquire order incl. invalid_grant
  fall-through and force; CLI exit codes and metadata-never-token output;
  runner gate end-to-end with REAL minted tokens — operator allowed,
  viewer/approver/expired refused with ledger events, missing cache names
  `oidc login`, gate-off unchanged) + `test_profiles.py` (gate keys,
  identity-first validation).
- **Status:** adopted
- **Review:** 2026-12-02
