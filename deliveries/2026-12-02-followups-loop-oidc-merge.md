# Delivery note — the three follow-ups (2026-12-02)

The platform transform left three items open; this note closes them under the
same constraints as everything before it: offline-runnable, stdlib-first,
`make ci` green, no new trust in the agent.

## 1. What shipped

| Item | Shape | Where |
| --- | --- | --- |
| Per-tool-call loop detection (R-017) | code + tests | `factory/runner/loopdetect.py`, agent stream mode, runner flags |
| Operator identity / OIDC (R-018) | code + tests + deploy artifacts | `factory/runner/oidc.py`, `deploy/keycloak/` |
| Merge path | **documentation only** (user decision) | `docs/factory/human-merge-playbook.md` |

**R-017 — loops are detected per call, not at timeout.** The OpenJCockpit+
STUCK rule (3 identical tool calls → abort; the sim's 412k-token failure mode)
ported: `LoopDetector` counts calls by canonical key (tool name + sorted-arg
JSON), the K-th identical call or the total per-stage cap is STUCK. The agent
gains an opt-in streaming mode (`--loop-detect`, `--output-format
stream-json`): the event stream is parsed permissively, on STUCK the process
is killed, the run returns `committed=False` with the loop in `notes`, and the
existing "did not commit" gate stops the ticket — nothing is pushed. New
ledger events make the stop auditable: `gate/not-committed` (build stage) and
`notes` on `gate/fix-round/uncommitted`.

**R-018 — operator identity is verified, not assumed.** `factory/runner/oidc.py`
verifies RS256 JWTs with pure stdlib (PKCS#1 v1.5 in Python: `pow()` + strict
padding + constant-time digest compare — no OIDC library). Algorithm allow-list
is RS256 alone (`none`/HS* refused); `exp` required; `iss`/`aud` checked when
configured; leeway and clock injectable (tests never read the wall clock).
Keycloak realm roles `foundry-{admin,operator,approver,viewer}` map onto the
R-015 role set; built-ins grant nothing; the mapped roles feed a
`RoleRegistry`, so `can()` — including merge-to-nobody — is the same
enforcement point as the file registry. CLI: `python3 -m factory.runner.oidc
verify|roles`. Deploy artifacts in `deploy/keycloak/`: realm export (two
service-account clients, seeded SAs), compose reference, README with the
token-wiring procedure. `authz.py`'s "swap path" docstring updated to point at
it — identity is pluggable, authorization is not.

**Merge — a playbook, not a feature (user decision, 2026-12-02).** No merge
code exists or was added: no `merge` command, no runner flag, no policy rule,
no script. `docs/factory/human-merge-playbook.md` is the procedure that
replaces the feature: pre-merge checklist (verify the ledger, read the diff,
check budget + loop notes, confirm checks are real, check mergeable), exact
`gh` commands (no `--auto`, ever), and the never-change list (the four places
merge-to-nobody lives). AG1 and governance §2b are untouched and literally
true.

## 2. Verification

- `factory/runner/test/test_loopdetect.py` — 19 tests: detector thresholds,
  key-order stability, total cap, unserializable arguments, permissive
  parsing (garbage/heartbeats/unknown shapes), streaming abort kills the
  process and returns `committed=False`, clean stream reads the result
  contract, nonzero exit reported, credential scrubbing on the streamed path,
  invalid loop config fails at construction, stream off by default.
- `factory/runner/test/test_oidc.py` — 26 tests: round-trip; signature
  actually checked (forged with a different keypair + byte-flipped claims);
  alg allow-list; missing exp; expiry with leeway; nbf; iss/aud (incl. list
  aud); unknown kid; malformed tokens; `verify_rs256` unit (flipped bytes,
  wrong digest); JWK/JWKS refusals; realm-role mapping (built-ins grant
  nothing; owner shortcut does not apply to tokens); `check_operator` chain
  (approver cannot run tick; admin cannot merge; roleless gets nothing); CLI
  exit codes.
- Test keys are generated in-process (`factory/runner/test/oidc_keys.py`,
  stdlib Miller-Rabin + PKCS#1 signing) — test artifacts, never deployed; the
  DigestInfo constant is written from the spec, not imported from the
  verifier, so one wrong byte cannot pass both sides.
- Full suites: `factory/runner/test` **313 OK** (268 + 45), `tests/` 25 OK,
  `factory/test` 6 OK, `make spec-tests` 5 OK. `make ci` green.
- A real bug was caught by these tests during development: the first expiry
  check compared `now + leeway >= exp`, which rejects *every* expired token
  regardless of leeway (leeway must add to exp, not to now). Fixed and
  re-tested — the fail-closed direction survived, the tolerance did not.

## 3. Guarded paths touched

`factory/runner/agent.py` (stream mode — additive; blocking path unchanged),
`factory/runner/runner.py` (three CLI flags + two ledger events),
`factory/runner/authz.py` (docstring only), `factory/rules/README.md`
(R-017/R-018 rows), `docs/factory/governance.md` (§8 note + new §9).
New files: `factory/runner/{loopdetect,oidc}.py`,
`factory/runner/test/{test_loopdetect,test_oidc,oidc_keys}.py`,
`factory/rules/R-017-*.md`, `factory/rules/R-018-*.md`,
`deploy/keycloak/{foundry-realm.json,docker-compose.keycloak.yml,README.md}`,
`docs/factory/human-merge-playbook.md`.

## 4. What stays open (named, not papered over)

- **No Keycloak was booted.** No Docker in the build sandbox. The verification
  path is built and tested offline with self-generated keys; the realm export
  and compose file are authored against Keycloak 26 + the reference realm
  structure but unconfirmed against a live server. Boot it, import the realm,
  run the README's verify command, then treat it as live.
- **Streaming is opt-in.** The `stream-json` event schema is not verifiable
  offline, so `--loop-detect` stays off by default until a real run proves the
  shape; the permissive parser means drift degrades to not-detecting (budget,
  timeout, stall detector keep guarding), never a false abort.
- **Loop detection does not exist in blocking mode.** With `stream=False`
  there are no per-call events; the runner's stage timeout and budget remain
  the only guards there. That is the honest tier: detection-when-streaming.
- **The runner does not yet *require* an operator token.** `check_operator`
  exists and is tested, but wiring it into `tick` (e.g. `--token-file` + a
  pre-admission check) is the next step once a realm is live — the enforcement
  point (`can()`) is already shared, so that wiring is small and non-breaking.
- **Merge remains a human action.** By decision, not by gap. The playbook is
  the deliverable; any future automation of it is a governance amendment.
