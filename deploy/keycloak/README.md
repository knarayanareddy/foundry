# Keycloak / OIDC deployment (R-018)

The identity layer for the factory: a Keycloak realm whose roles **are** the
R-015 role set, and a runner-side verifier that checks tokens and feeds the
roles into the same enforcement point as the file-backed registry.

**Honesty note (same standard as the pg-mem shim):** the verification path is
built and tested offline — the runner's OIDC module (`factory/runner/oidc.py`)
verifies RS256 signatures in pure stdlib, and its test suite mints real tokens
with real RSA keys. What was **not** done in the build sandbox: boot an actual
Keycloak and import this realm (no Docker there). `e2e-oidc.sh` is written to
prove it (boot → mint → verify every role, including the AG1 merge-to-nobody
rule through the live path) but has **never been executed** — run it on a
Docker machine and treat the realm as live only when it exits 0.

## Files

| File | What it is |
| --- | --- |
| `foundry-realm.json` | Keycloak realm export: realm roles `foundry-{admin,operator,approver,viewer}`, two service-account clients (`foundry-runner` for the factory, `foundry-dashboard` for humans watching), and two seeded service accounts. |
| `docker-compose.keycloak.yml` | Reference deployment: Keycloak 26, `start-dev --import-realm`, health check. Sets `KC_ADMIN_PASSWORD` before `up`. |
| `e2e-oidc.sh` | The G4a live-IdP proof: boots the stack, mints tokens for each realm role, and asserts through the **runner-side verifier** that operator may tick, approver may approve but not tick, viewer may only view, admin may tick — and that **nobody** (not even admin) may `merge_pr`. Any FAIL exits 1. `bash deploy/keycloak/e2e-oidc.sh` with `KC_ADMIN_PASSWORD` set; needs Docker. |
| `README.md` | This file. |

## Realm → Foundry mapping

The realm roles are not a second permission system — they are the R-015 roles,
named the OpenJCockpit way (`foundry-admin` ≙ `openjcockpit-admin`):

| Realm role | authz role | Can (R-015) | Cannot |
| --- | --- | --- | --- |
| `foundry-admin` | `admin` | everything incl. `change_policy` | `merge_pr` (nobody can — AG1) |
| `foundry-operator` | `operator` | `ready_ticket`, `run_tick` | `approve_gate`, `change_policy` |
| `foundry-approver` | `approver` | `approve_gate` | `run_tick`, `change_policy` |
| `foundry-viewer` | `viewer` | `view_evidence` | everything that acts |

Operator ⊥ approver stays independent: one human, one role. Built-in realm
roles (`default-roles-foundry`, `offline_access`, `uma_authorization`) grant
nothing — only `foundry-*` maps (the OpenJCockpit discipline: client roles and
built-ins are ignored).

## Wiring the runner to the realm

Two ways in, one out — both end at the same token-cache file the runner's
operator gate reads.

**A. `oidc login` (recommended — handles expiry, caching, and refresh for you):**

```bash
export FOUNDRY_OIDC_CLIENT_SECRET='the foundry-runner secret'
python3 -m factory.runner.oidc login \
  --issuer http://localhost:8080/realms/foundry \
  --client-id foundry-runner \
  --out .factory/operator-token.json
```

The cache is written `0600` next to your run state and refreshed on demand;
`--profile vm` reads `oidc_issuer`/`token_file` from `deploy/profiles/vm.json`.
For a human without a client secret (e.g. the `foundry-dashboard` public
client), use `--device`: the CLI prints a user code and polls the IdP while
you approve in a browser (RFC 8628).

**B. The raw curl, when you want to see the token with your own eyes:**

1. Boot Keycloak: `docker compose -f deploy/keycloak/docker-compose.keycloak.yml up -d`
   (with `KC_ADMIN_PASSWORD` set in the environment).
2. Mint a token for a service account (client credentials grant):
   ```bash
   curl -s -X POST http://localhost:8080/realms/foundry/protocol/openid-connect/token \
     -d grant_type=client_credentials \
     -d client_id=foundry-runner \
     -d client_secret=$FOUNDRY_RUNNER_SECRET | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])' > /tmp/token.txt
   ```
3. Verify before every tick (the runner's operator gate):
   ```bash
   python3 -m factory.runner.oidc verify /tmp/token.txt \
     --jwks http://localhost:8080/realms/foundry/protocol/openid-connect/certs \
     --issuer http://localhost:8080/realms/foundry \
     --audience foundry-runner --action run_tick
   ```
   Exit 0 = may run; exit 1 = refused (prints why); exit 2 = usage error.
   Offline (no Keycloak): point `--jwks` at a JWKS **file** instead — the
   verifier takes a path or a URL, and the test suite exercises the file path.

**The gate itself:** `RunnerConfig(require_operator_token=True, token_file=...)`
(refuses the tick when the gate is on and no cache exists — with a message
naming `oidc login`). The cache may be the JSON written by `login` or a bare
JWT; both are read. The runner checks `exp`/`iss`/`aud` + signature against
the JWKS and the realm role through the same verifier the CLI uses — one
verification code path for CLI, gate, and e2e script.

## What the verifier does (and does not) do

Does: RS256-only allow-list (`none`/HS* refused), strict PKCS#1 v1.5 padding,
`exp` required, `iss`/`aud` checked when configured, clock-skew leeway
(injectable `now` for tests), kid selection, realm-role mapping into a
`RoleRegistry` whose `merge_pr` answer is always False (AG1 holds in the OIDC
path too — no token, however privileged, merges).

Does not: validate ID tokens for browser login flows (the device/client-
credentials grants here produce access tokens the runner verifies), or
replace the forge login that admits *tickets* (R-015). Token *acquisition*
(live in the sandbox's offline tests, boot-tested only via `e2e-oidc.sh`)
lives in `factory/runner/oidc_login.py`; token *verification* in
`factory/runner/oidc.py`; the two never import each other at module load
(the CLI dispatches `login` lazily). This layer gates *operators* — one
token per invocation. If you need continuous sessions, put this verifier
behind your edge (the OpenJCockpit way: their control service enforces
per-route; Foundry enforces per-invocation).

## Swap path

Today: `RoleRegistry` reads `factory/authz/roles.json` (file) or this
verifier (token). Both feed the same `can(login, action)` enforcement point.
Tomorrow, a live IdP feed is a new `RoleRegistry` constructor — the actions
and the merge-to-nobody rule do not move. That is the whole design: identity
is pluggable; authorization is not.
