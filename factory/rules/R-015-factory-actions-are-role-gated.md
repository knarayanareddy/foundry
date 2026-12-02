# R-015 — Factory actions are role-gated, deny by default, merge belongs to no role
- **Source:** platform transform §5 (OpenJCockpit org auth: Keycloak realm
  roles, `anyRequest().denyAll()`, operator/approver independence,
  `OpenJCockpitRoles.java`), 2026-12-02; `docs/factory/platform-transform.md`.
- **Rule:** the factory authorizes by ROLE, and an unlisted identity gets
  nothing. Four roles mirror OpenJCockpit's realm roles (`admin`, `operator`,
  `approver`, `viewer`); the hierarchy lives in ONE place
  (`authz.ROLE_IMPLICATIONS`: admin ⊃ operator/approver/viewer; operator ⊃
  viewer; approver ⊃ viewer; operator and approver independent); identities
  come from `factory/authz/roles.json` (forge logins → direct roles +
  `owner_is_admin`). The default registry reproduces owner-only admission
  exactly; a deployment widens it by adding members — a guarded-path change
  reviewed like any other. `merge_pr` is denied to EVERY role, always (AG1 is
  policy here, not just a missing code path). Malformed registries fail loud
  at load. A real IdP feed (Keycloak realm roles → this file) is a documented
  swap: `authz.can(login, action)` is the enforcement point, so the backend
  change is data, not redesign.
- **Enforcement:** `factory/runner/authz.py` (RoleRegistry, ROLE_IMPLICATIONS,
  ACTION_ROLES, CLI `roles|can`) + `Runner.admit()` role gate +
  `factory/authz/roles.json`.
- **Adoption test:** `factory/runner/test/test_authz.py` (hierarchy, operator/
  approver independence, deny-by-default, merge denied to every role,
  malformed file → AuthzError, CLI exit codes).
- **Status:** adopted
- **Review:** 2026-12-02
