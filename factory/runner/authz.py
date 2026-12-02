"""Org auth (§5 / R-015) — Foundry's deny-by-default role model.

OpenJCockpit authorizes every API call by Keycloak realm role and **denies by
default**: a signed-in user with no role can authenticate but can call nothing;
operator and approver are independent; the hierarchy lives in exactly one place
(`OpenJCockpitRoles.java`) so realm and code cannot drift. Foundry has no
server in front of the runner — its identities are forge logins (the ticket
author, the person re-applying `ready-for-agent`, the person who would merge).
This module is Foundry's enforcement point for that role model:

- the same four roles (`admin`, `operator`, `approver`, `viewer`) and the same
  implications, in one dict (`ROLE_IMPLICATIONS`) — Keycloak-style realm roles
  map onto these one-for-one, so swapping the file-backed registry for a real
  IdP feed is a data change, not a redesign;
- **deny by default**: an unknown login has no roles and can do nothing;
- `merge_pr` is granted to **no role** — AG1 (no dark factory) is policy here,
  not just a missing code path;
- the registry is `factory/authz/roles.json` (logins → direct roles +
  `owner_is_admin`); malformed files fail loudly at load, never silently.

What this is NOT: a Keycloak deployment, an OIDC verifier, or a session layer.
Foundry runs offline and stdlib-first; the trust anchor today is the forge
(which logins exist) plus this file (what they may do). The swap path is real
now, not aspirational: `factory/runner/oidc.py` (R-018) verifies Keycloak-
style RS256 tokens (stdlib only — pure-Python PKCS#1 v1.5) and maps
`foundry-{admin,operator,approver,viewer}` realm roles onto `ROLES`, building
a `RoleRegistry` the same way the file does. Identity is pluggable;
authorization (`can()`, the implications, merge-to-nobody) is not. Deploy
artifacts and wiring: `deploy/keycloak/` (realm export, compose reference,
README). A live IdP feed beyond that is still a data change, not a redesign.

Stdlib only. Pure lookup; the runner decides what to do with a `can()`.
"""
from __future__ import annotations

import json
import os
import sys

#: The four roles, mirroring OpenJCockpit's realm roles
#: (`openjcockpit-{admin,operator,approver,viewer}`).
ROLES = ("admin", "operator", "approver", "viewer")

#: The hierarchy, in exactly one place (the discipline of
#: `OpenJCockpitRoles.java`): admin implies operator, approver, viewer;
#: operator implies viewer; approver implies viewer. Operator and approver are
#: INDEPENDENT — an operator cannot decide a gate, an approver cannot start a
#: run. Keycloak assigns only direct roles; implications are applied here.
ROLE_IMPLICATIONS: dict[str, tuple[str, ...]] = {
    "admin": ("operator", "approver", "viewer"),
    "operator": ("viewer",),
    "approver": ("viewer",),
    "viewer": (),
}

#: The actions the factory guards, and the roles that may perform them.
#: `merge_pr` maps to the empty set: NO role merges, ever (AG1).
ACTION_ROLES: dict[str, frozenset[str]] = {
    "ready_ticket": frozenset({"operator"}),    # open work for the factory
    "run_tick": frozenset({"operator"}),        # trigger/continue a run
    "approve_gate": frozenset({"approver"}),    # decide an approval gate
    "change_policy": frozenset({"admin"}),      # edit policies, rules, roles
    "view_evidence": frozenset({"viewer"}),     # read run logs, ledgers, KPIs
    "merge_pr": frozenset(),                    # AG1: denied to every role
}

ACTIONS = tuple(sorted(ACTION_ROLES))

DEFAULT_REGISTRY_FILE = os.path.join("factory", "authz", "roles.json")


class AuthzError(ValueError):
    """Malformed registry or unknown role/action — loud, never silent."""


class RoleRegistry:
    """Login → roles, with implications applied and deny-by-default semantics."""

    def __init__(self, members: dict[str, list[str]] | None = None,
                 owner_is_admin: bool = True, owner: str = "") -> None:
        self.members: dict[str, list[str]] = {}
        for login, roles in (members or {}).items():
            if not isinstance(login, str) or not login.strip():
                raise AuthzError(f"member login must be a non-empty string, got {login!r}")
            if not isinstance(roles, list) or any(r not in ROLES for r in roles):
                raise AuthzError(f"roles for {login!r} must be a list of {list(ROLES)}")
            self.members[login.strip()] = list(roles)
        if owner_is_admin and not owner:
            pass  # owner is supplied at check time (RunnerConfig.owner)
        self.owner_is_admin = bool(owner_is_admin)
        self.owner = owner

    # ------------------------------------------------------------------
    @classmethod
    def from_file(cls, path: str) -> "RoleRegistry":
        """Load `roles.json`; malformed content raises `AuthzError` (R-015)."""
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError as exc:
            raise AuthzError(f"cannot read role registry {path}: {exc!r}") from exc
        except json.JSONDecodeError as exc:
            raise AuthzError(f"role registry {path} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise AuthzError(f"role registry {path} must be a JSON object")
        unknown_keys = set(data) - {"members", "owner_is_admin"}
        if unknown_keys:
            raise AuthzError(f"role registry {path}: unknown keys {sorted(unknown_keys)}")
        members = data.get("members", {})
        if not isinstance(members, dict):
            raise AuthzError(f"role registry {path}: 'members' must be an object")
        return cls(members=members,
                   owner_is_admin=bool(data.get("owner_is_admin", True)))

    def to_file(self, path: str) -> None:
        """Write the registry (guarded-path change: human review, §3)."""
        data = {"members": {k: self.members[k] for k in sorted(self.members)},
                "owner_is_admin": self.owner_is_admin}
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")

    # ------------------------------------------------------------------
    def direct_roles(self, login: str) -> list[str]:
        return list(self.members.get((login or "").strip(), []))

    def roles_for(self, login: str, owner: str = "") -> set[str]:
        """Direct roles + transitive implications; owner is admin when configured.

        Deny by default: a login that is not listed (and is not the owner, when
        `owner_is_admin`) gets the empty set — it can authenticate but can do
        nothing, exactly like OpenJCockpit's `anyRequest().denyAll()`. The
        owner's admin role goes through the same implication expansion as any
        direct role, so admin really implies operator/approver/viewer.
        """
        effective_owner = owner or self.owner
        roles: set[str] = set()
        frontier = self.direct_roles(login)
        if (self.owner_is_admin and effective_owner
                and (login or "").strip() == effective_owner.strip()):
            frontier.append("admin")
        while frontier:
            role = frontier.pop()
            if role in roles:
                continue
            roles.add(role)
            frontier.extend(ROLE_IMPLICATIONS.get(role, ()))
        return roles

    def can(self, login: str, action: str, owner: str = "") -> bool:
        """May `login` perform `action`? Unknown action or role-less login: no."""
        if action not in ACTION_ROLES:
            raise AuthzError(f"unknown action {action!r}; known: {list(ACTIONS)}")
        allowed = ACTION_ROLES[action]
        if not allowed:
            return False  # merge_pr: no role, ever (AG1)
        return bool(self.roles_for(login, owner=owner) & allowed)

    def describe(self, login: str, owner: str = "") -> dict:
        roles = sorted(self.roles_for(login, owner=owner))
        return {
            "login": login,
            "roles": roles,
            "is_owner": bool(owner) and (login or "").strip() == owner.strip(),
            "can": {a: self.can(login, a, owner=owner) for a in ACTIONS},
        }


def load_registry(path: str | None = None, owner: str = "") -> RoleRegistry:
    """The registry for a run: the shipped default when no file is given.

    The default (`owner_is_admin=True`, no members) reproduces today's
    owner-only admission as a role check: the owner is admin, everyone else is
    denied. A deployment ships `factory/authz/roles.json` to widen or narrow.
    """
    if path is None:
        if os.path.exists(DEFAULT_REGISTRY_FILE):
            path = DEFAULT_REGISTRY_FILE
        else:
            return RoleRegistry(owner_is_admin=True, owner=owner)
    registry = RoleRegistry.from_file(path)
    registry.owner = owner
    return registry


# ----------------------------------------------------------------------
# CLI — `python3 -m factory.runner.authz roles|can <login> [action]`
# ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    usage = ("usage: python3 -m factory.runner.authz roles|can <login> [action] "
             "[--owner <login>] [--registry <path>]")
    # Arity is checked BEFORE indexing: `roles` with no login used to raise
    # IndexError, which is a traceback where a usage line belongs.
    if len(argv) < 2 or argv[0] not in ("roles", "can"):
        print(usage, file=sys.stderr)
        return 2
    command, login = argv[0], argv[1]
    owner = ""
    registry_path = None
    if "--owner" in argv:
        i = argv.index("--owner")
        if i + 1 < len(argv):
            owner = argv[i + 1]
    if "--registry" in argv:
        i = argv.index("--registry")
        if i + 1 < len(argv):
            registry_path = argv[i + 1]
    try:
        registry = load_registry(registry_path, owner=owner)
    except AuthzError as exc:
        print(f"authz: {exc}", file=sys.stderr)
        return 1
    if command == "roles":
        print(json.dumps(registry.describe(login, owner=owner), indent=2))
        return 0
    action = argv[2] if len(argv) > 2 and not argv[2].startswith("--") else ""
    if not action:
        print(usage, file=sys.stderr)
        return 2
    try:
        allowed = registry.can(login, action, owner=owner)
    except AuthzError as exc:
        print(f"authz: {exc}", file=sys.stderr)
        return 1
    print(f"{login} {'CAN' if allowed else 'CANNOT'} {action}")
    return 0 if allowed else 1


if __name__ == "__main__":
    sys.exit(main())
