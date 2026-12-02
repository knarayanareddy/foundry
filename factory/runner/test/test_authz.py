"""Org-auth tests (§5 / R-015) — deny-by-default roles over forge identities.

Offline, stdlib only. These pin the OpenJCockpit role model as Foundry
enforces it: the four roles, the one-place hierarchy, operator/approver
independence, deny-by-default for unknown logins, merge granted to nobody
(AG1), loud failure on malformed registries, and the CLI.
"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from factory.runner.authz import (
    ACTION_ROLES,
    ACTIONS,
    ROLES,
    ROLE_IMPLICATIONS,
    AuthzError,
    RoleRegistry,
    load_registry,
    main,
)


class HierarchyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = RoleRegistry(
            members={"admin-liz": ["admin"], "op-omar": ["operator"],
                     "app-ana": ["approver"], "view-vic": ["viewer"]},
            owner_is_admin=True, owner="the-owner")

    def test_roles_and_actions_are_the_openjcockpit_set(self) -> None:
        self.assertEqual(ROLES, ("admin", "operator", "approver", "viewer"))
        self.assertEqual(set(ACTION_ROLES), set(ACTIONS))
        self.assertIn("merge_pr", ACTION_ROLES)

    def test_hierarchy_lives_in_one_place(self) -> None:
        self.assertEqual(ROLE_IMPLICATIONS["admin"], ("operator", "approver", "viewer"))
        self.assertEqual(ROLE_IMPLICATIONS["operator"], ("viewer",))
        self.assertEqual(ROLE_IMPLICATIONS["approver"], ("viewer",))
        self.assertEqual(ROLE_IMPLICATIONS["viewer"], ())

    def test_admin_implies_everything_except_merge(self) -> None:
        for action in ("ready_ticket", "run_tick", "approve_gate",
                       "change_policy", "view_evidence"):
            self.assertTrue(self.reg.can("admin-liz", action), action)
        self.assertFalse(self.reg.can("admin-liz", "merge_pr"))

    def test_operator_and_approver_are_independent(self) -> None:
        self.assertTrue(self.reg.can("op-omar", "ready_ticket"))
        self.assertFalse(self.reg.can("op-omar", "approve_gate"))
        self.assertTrue(self.reg.can("app-ana", "approve_gate"))
        self.assertFalse(self.reg.can("app-ana", "ready_ticket"))

    def test_viewer_reads_but_does_not_act(self) -> None:
        self.assertTrue(self.reg.can("view-vic", "view_evidence"))
        for action in ("ready_ticket", "run_tick", "approve_gate", "change_policy"):
            self.assertFalse(self.reg.can("view-vic", action), action)

    def test_deny_by_default_for_unknown_logins(self) -> None:
        stranger = "some-random-login"
        self.assertEqual(self.reg.roles_for(stranger), set())
        for action in ACTIONS:
            self.assertFalse(self.reg.can(stranger, action), action)

    def test_owner_is_admin_when_configured(self) -> None:
        self.assertTrue(self.reg.can("the-owner", "change_policy"))
        strict = RoleRegistry(members={}, owner_is_admin=False)
        self.assertFalse(strict.can("the-owner", "change_policy"))

    def test_merge_pr_is_denied_to_every_role_ever(self) -> None:
        for login in ("admin-liz", "op-omar", "app-ana", "view-vic", "the-owner"):
            self.assertFalse(self.reg.can(login, "merge_pr"), login)
        self.assertEqual(ACTION_ROLES["merge_pr"], frozenset())

    def test_unknown_action_fails_loudly(self) -> None:
        with self.assertRaises(AuthzError):
            self.reg.can("admin-liz", "merge_pr_now")

    def test_describe_shows_roles_and_capabilities(self) -> None:
        described = self.reg.describe("op-omar", owner="the-owner")
        self.assertEqual(described["roles"], ["operator", "viewer"])
        self.assertTrue(described["can"]["ready_ticket"])
        self.assertFalse(described["can"]["approve_gate"])


class RegistryFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, data) -> str:
        p = os.path.join(self.tmp.name, "roles.json")
        with open(p, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)
        return p

    def test_shipped_registry_is_loadable_and_owner_admin(self) -> None:
        reg = load_registry("factory/authz/roles.json", owner="owner")
        self.assertTrue(reg.owner_is_admin)
        self.assertTrue(reg.can("owner", "ready_ticket", owner="owner"))
        self.assertFalse(reg.can("random", "ready_ticket", owner="owner"))

    def test_members_widen_access(self) -> None:
        reg = load_registry(self.path({
            "members": {"teammate": ["operator"]}, "owner_is_admin": True}),
            owner="owner")
        self.assertTrue(reg.can("teammate", "ready_ticket"))
        self.assertFalse(reg.can("teammate", "approve_gate"))

    def test_malformed_files_fail_loudly(self) -> None:
        for bad in ("{not json", "[]", '{"members": []}',
                    '{"members": {"x": ["superrc"]}}',
                    '{"members": {"": ["admin"]}}',
                    '{"members": {}, "typo_key": 1}'):
            with self.assertRaises(AuthzError, msg=bad):
                load_registry(self.path(bad))

    def test_to_file_round_trips(self) -> None:
        reg = RoleRegistry(members={"b": ["viewer"], "a": ["admin"]})
        out = os.path.join(self.tmp.name, "sub", "roles.json")
        reg.to_file(out)
        again = load_registry(out)
        self.assertEqual(again.members, {"a": ["admin"], "b": ["viewer"]})

    def test_default_registry_when_no_file_configured(self) -> None:
        reg = load_registry(None, owner="owner")  # shipped file or graceful default
        self.assertTrue(reg.owner_is_admin)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reg_path = os.path.join(self.tmp.name, "roles.json")
        with open(self.reg_path, "w", encoding="utf-8") as fh:
            json.dump({"members": {"op": ["operator"]}, "owner_is_admin": True}, fh)

    def run_cli(self, argv) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_roles_command(self) -> None:
        code, out = self.run_cli(["roles", "op", "--registry", self.reg_path])
        self.assertEqual(code, 0)
        described = json.loads(out)
        self.assertEqual(described["roles"], ["operator", "viewer"])

    def test_missing_login_prints_usage_and_exits_two(self) -> None:
        """D2: `roles` with no login is a usage error, not an IndexError."""
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = main(["roles"])
        self.assertEqual(code, 2)
        self.assertIn("usage", err.getvalue().lower())

    def test_owner_needs_the_flag_to_be_owner(self) -> None:
        """D3: owner identity is runtime config, so the CLI must be told it.

        This pins the documented invocation (`--owner owner`) and the
        deny-by-default default (an unknown login gets nothing) in one place.
        """
        code, out = self.run_cli(["can", "owner", "ready_ticket",
                                  "--registry", self.reg_path, "--owner", "owner"])
        self.assertEqual(code, 0)
        self.assertIn("CAN ready_ticket", out)
        code, out = self.run_cli(["can", "owner", "ready_ticket",
                                  "--registry", self.reg_path])
        self.assertEqual(code, 1)
        self.assertIn("CANNOT", out)

    def test_can_command_exit_codes(self) -> None:
        code, out = self.run_cli(["can", "op", "ready_ticket",
                                  "--registry", self.reg_path])
        self.assertEqual(code, 0)
        self.assertIn("CAN", out)
        code, out = self.run_cli(["can", "op", "approve_gate",
                                  "--registry", self.reg_path])
        self.assertEqual(code, 1)
        self.assertIn("CANNOT", out)
        # merge: denied even with --owner
        code, out = self.run_cli(["can", "op", "merge_pr", "--owner", "owner",
                                  "--registry", self.reg_path])
        self.assertEqual(code, 1)

    def test_usage_and_bad_registry(self) -> None:
        code, _ = self.run_cli([])
        self.assertEqual(code, 2)
        code, _ = self.run_cli(["can", "op"])
        self.assertEqual(code, 2)
        code, _ = self.run_cli(["roles", "x", "--registry", "/nonexistent/r.json"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
