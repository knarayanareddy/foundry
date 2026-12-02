# R-018 — Operator identity is verified, not assumed
- **Source:** OpenJCockpit's authorization model (docs/readme/governance/
  authorization-model.md): Keycloak realm roles decide every API call; the
  OpenJCockpit+ deploy reference (`deploy/keycloak/openjcockpit-realm.json`).
  Foundry's runner has no server, but "who is running the factory, and may
  they?" is the same question governance §1 asks. Adopted 2026-12-02.
- **Rule:** a factory operator's token is cryptographically verified before
  any factory action is authorized on its basis. The verifier is stdlib-only
  (no OIDC library): RS256 signature checked with pure-Python PKCS#1 v1.5
  (strict padding, constant-time digest compare), algorithm allow-list is
  RS256 alone — `none` and HMAC variants are refused, not "handled"; `exp` is
  required (missing exp refuses); `iss`/`aud` checked when configured; clock
  skew is an explicit, injectable leeway (tests inject `now`, so the decision
  path reads no wall clock beyond it). Keycloak realm roles named
  `foundry-{admin,operator,approver,viewer}` map onto the R-015 role set
  one-for-one; built-in realm roles and anything else grant nothing (the
  OpenJCockpit discipline). The mapped roles feed a `RoleRegistry`, so
  `can(login, action)` — including merge-to-nobody (AG1) — is the same
  enforcement point as the file-backed registry: identity is pluggable,
  authorization is not. This layer gates *operators*; the forge login remains
  the boundary that admits *tickets* (R-015). One token per invocation — no
  session/refresh layer, by design.
- **Enforcement:** `factory/runner/oidc.py` (verify_token, verify_rs256,
  load_jwks, realm_roles, registry_from_claims, check_operator, CLI
  `python3 -m factory.runner.oidc verify|roles`) + `deploy/keycloak/`
  (realm export, compose reference, README with the wiring procedure).
- **Adoption test:** `factory/runner/test/test_oidc.py` (round-trip;
  signature actually checked — forged with a different key and byte-flipped;
  alg allow-list refuses none/HS256/RS512; missing exp refuses; expiry with
  leeway; nbf; iss/aud mismatch incl. list aud; unknown kid; malformed
  tokens; verify_rs256 unit incl. flipped bytes; JWK refusals; JWKS file
  load + missing/empty/malformed source; realm-role mapping incl. built-ins
  grant nothing and the owner shortcut does not apply to tokens;
  check_operator chain incl. approver-cannot-run-tick and
  admin-cannot-merge; CLI exit codes 0/1/2) + `factory/runner/test/oidc_keys.py`
  (test-only RSA keygen + RS256 minter, stdlib-only, keys never deployed).
- **Status:** adopted
- **Review:** 2026-12-02
