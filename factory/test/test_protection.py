"""Tests for the `protect-main` ruleset tool (governance §5).

The point of these tests is not coverage — it is that the *check* keeps its
teeth. A protection checker that says "ok" when `main` is naked would be worse
than no checker, so every rule §5 demands has a test that removes it and
expects a complaint, named the way an operator would see it.
"""

import json
import os
import re
import unittest

from factory import protection
from factory.protection import REQUIRED_CHECKS, desired_ruleset, problems

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _active() -> dict:
    """A ruleset shaped the way the API returns it, compliant with §5."""
    return dict(desired_ruleset(), id=7, source_type="Repository", source="knarayanareddy/foundry")


def _mutate(fn) -> list[str]:
    rs = _active()
    fn(rs)
    return problems([rs])


def _drop_rule(kind: str):
    def apply(rs: dict) -> None:
        rs["rules"] = [r for r in rs["rules"] if r["type"] != kind]
    return apply


class ProblemsTests(unittest.TestCase):
    def test_compliant_ruleset_has_no_problems(self) -> None:
        self.assertEqual(problems([_active()]), [])

    def test_no_ruleset_at_all_is_reported_as_unprotected(self) -> None:
        found = problems([])
        self.assertEqual(len(found), 1)
        self.assertIn("unprotected", found[0])
        self.assertIn(protection.RULESET_NAME, found[0])

    def test_inactive_enforcement_is_called_out(self) -> None:
        found = _mutate(lambda rs: rs.update(enforcement="disabled"))
        self.assertTrue(any("not 'active'" in p for p in found), found)

    def test_wrong_target_is_called_out(self) -> None:
        found = _mutate(lambda rs: rs.update(target="tag"))
        self.assertTrue(any("not 'branch'" in p for p in found), found)

    def test_default_branch_must_be_the_condition(self) -> None:
        def apply(rs: dict) -> None:
            rs["conditions"]["ref_name"]["include"] = ["refs/heads/dev"]
        found = _mutate(apply)
        self.assertTrue(any("~DEFAULT_BRANCH" in p for p in found), found)

    def test_an_excluded_ref_is_reported(self) -> None:
        def apply(rs: dict) -> None:
            rs["conditions"]["ref_name"]["exclude"] = ["refs/heads/main"]
        found = _mutate(apply)
        self.assertTrue(any("excludes refs" in p for p in found), found)

    def test_bypass_actors_break_the_nobody_bypasses_rule(self) -> None:
        found = _mutate(lambda rs: rs.update(
            bypass_actors=[{"actor_type": "OrganizationAdmin", "actor_id": 1, "bypass_mode": "always"}]))
        self.assertTrue(any("bypass" in p and "OrganizationAdmin" in p for p in found), found)

    def test_each_missing_rule_is_named_with_its_consequence(self) -> None:
        cases = {
            "deletion": "branch deletion is allowed",
            "non_fast_forward": "force-push is allowed",
            "pull_request": "without a human merging",
            "required_status_checks": "a red CI would not block a merge",
        }
        for kind, phrase in cases.items():
            with self.subTest(kind=kind):
                found = _mutate(_drop_rule(kind))
                self.assertTrue(any(kind in p and phrase in p for p in found), found)

    def test_missing_required_check_is_named(self) -> None:
        def apply(rs: dict) -> None:
            rule = next(r for r in rs["rules"] if r["type"] == "required_status_checks")
            rule["parameters"]["required_status_checks"] = [{"context": "test"}]
        found = _mutate(apply)
        self.assertTrue(any("scan-pr" in p and "not enforced" in p for p in found), found)

    def test_a_required_check_that_nothing_publishes_is_reported(self) -> None:
        """A required check with no publisher blocks every merge forever — the
        mirror image of the bug this file exists to catch."""
        def apply(rs: dict) -> None:
            rule = next(r for r in rs["rules"] if r["type"] == "required_status_checks")
            rule["parameters"]["required_status_checks"].append({"context": "deploy"})
        found = _mutate(apply)
        self.assertTrue(any("deploy" in p and "never reports" in p for p in found), found)

    def test_duplicate_rulesets_are_reported(self) -> None:
        found = problems([_active(), dict(_active(), id=8)])
        self.assertTrue(any("2 rulesets named" in p for p in found), found)

    def test_a_ruleset_with_another_name_does_not_protect_main(self) -> None:
        other = dict(_active(), name="something-else")
        self.assertTrue(any("unprotected" in p for p in problems([other])))

    def test_render_names_the_fix_and_the_scope_fact(self) -> None:
        text = protection.render_problems(problems([]))
        self.assertIn("--apply", text)
        self.assertIn("Administration: write", text)

    def test_render_of_a_healthy_repo_says_ok(self) -> None:
        text = protection.render_problems([])
        self.assertIn("ok", text)
        for check in REQUIRED_CHECKS:
            self.assertIn(check, text)


class RequiredChecksAreRealTests(unittest.TestCase):
    """`REQUIRED_CHECKS` must name jobs that exist — a rename is a silent unprotect."""

    JOB_RE = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")

    def _job_names(self) -> set[str]:
        names: set[str] = set()
        wf_dir = os.path.join(REPO_ROOT, ".github", "workflows")
        for entry in sorted(os.listdir(wf_dir)):
            if not entry.endswith((".yml", ".yaml")):
                continue
            with open(os.path.join(wf_dir, entry), encoding="utf-8") as fh:
                inside = False
                for line in fh:
                    if re.match(r"^jobs:\s*$", line):
                        inside = True
                        continue
                    if inside:
                        # the jobs block ends at the next column-0 key; comments
                        # between jobs (there are many, by design) do not end it
                        if re.match(r"^[A-Za-z]", line):
                            inside = False
                            continue
                        match = self.JOB_RE.match(line)
                        if match:
                            names.add(match.group(1))
        return names

    def test_every_required_check_is_a_job_somewhere(self) -> None:
        jobs = self._job_names()
        self.assertTrue(jobs, "no jobs parsed — the parser, not the workflows, is broken")
        for check in REQUIRED_CHECKS:
            self.assertIn(check, jobs,
                          f"required check {check!r} is not a job name in .github/workflows/ — "
                          "the ruleset would require a check that never reports")


class _FakeApi:
    """Records calls and replays canned responses; no network, no `gh`."""

    def __init__(self, listed=None, detail=None, fail_on=None):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.listed = listed if listed is not None else []
        self.detail = detail or {}
        self.fail_on = fail_on

    def __call__(self, method: str, path: str, body: dict | None = None):
        self.calls.append((method, path, body))
        if self.fail_on and self.fail_on in f"{method} {path}":
            raise RuntimeError("HTTP 403: Resource not accessible by integration")
        if method == "GET" and path.rstrip("/").endswith("rulesets"):
            return self.listed
        if method == "GET":
            ident = int(path.rstrip("/").rsplit("/", 1)[-1])
            return self.detail.get(ident, {})
        if method == "POST":
            return {"id": 123, "name": protection.RULESET_NAME}
        if method == "PUT":
            return {"id": int(path.rstrip("/").rsplit("/", 1)[-1])}
        raise AssertionError(f"unexpected call {method} {path}")


class ApiTests(unittest.TestCase):
    def test_list_endpoint_entries_are_expanded_to_detail(self) -> None:
        """The list endpoint omits `rules`; reading it alone would miss everything
        that matters, so detail is fetched per id."""
        api = _FakeApi(listed=[{"id": 7, "name": protection.RULESET_NAME}],
                       detail={7: _active()})
        got = protection.read_rulesets(api=api)
        self.assertEqual(got[0]["rules"], _active()["rules"])
        self.assertEqual([c[0] for c in api.calls], ["GET", "GET"])

    def test_detail_entries_are_not_refetched(self) -> None:
        api = _FakeApi(listed=[_active()])
        protection.read_rulesets(api=api)
        self.assertEqual(len(api.calls), 1)

    def test_apply_creates_when_absent(self) -> None:
        api = _FakeApi(listed=[], detail={})
        self.assertIn("created", protection.apply_ruleset(api=api))
        self.assertEqual(api.calls[-1][0], "POST")
        self.assertEqual(api.calls[-1][2]["name"], protection.RULESET_NAME)

    def test_apply_updates_in_place_when_present(self) -> None:
        api = _FakeApi(listed=[_active()], detail={})
        self.assertIn("updated", protection.apply_ruleset(api=api))
        self.assertEqual(api.calls[-1][0], "PUT")
        self.assertTrue(api.calls[-1][1].endswith("/7"))

    def test_apply_refuses_to_guess_between_duplicates(self) -> None:
        api = _FakeApi(listed=[dict(_active(), id=7), dict(_active(), id=8)])
        with self.assertRaises(RuntimeError) as ctx:
            protection.apply_ruleset(api=api)
        self.assertIn("duplicates", str(ctx.exception))


class CliTests(unittest.TestCase):
    def _run(self, argv, **kwargs):
        lines: list[str] = []
        code = protection.main(argv, out=lines.append, **kwargs)
        return code, "\n".join(lines)

    def test_check_exits_one_and_explains_when_unprotected(self) -> None:
        code, text = self._run(["--check"], api=_FakeApi(listed=[]))
        self.assertEqual(code, 1)
        self.assertIn("unprotected", text)
        self.assertIn("--apply", text)

    def test_check_exits_zero_when_compliant(self) -> None:
        api = _FakeApi(listed=[_active()])
        code, text = self._run(["--check"], api=api)
        self.assertEqual(code, 0)
        self.assertIn("ok", text)
        self.assertFalse(any(call[0] != "GET" for call in api.calls), "check mode must not write")

    def test_apply_then_reports_the_verified_state(self) -> None:
        api = _FakeApi(listed=[])
        code, text = self._run(["--apply"], api=api)
        # created, but the re-read still sees nothing → exit 1 (honest: applied
        # is what the API says afterwards, not what we sent)
        self.assertEqual(code, 1)
        self.assertIn("created", text)
        self.assertIn("unprotected", text)

    def test_permission_error_is_a_distinct_exit_code(self) -> None:
        api = _FakeApi(listed=[], fail_on="GET")
        code, text = self._run(["--check"], api=api)
        self.assertEqual(code, 2)
        self.assertIn("403", text)

    def test_print_emits_the_body_and_touches_nothing(self) -> None:
        api = _FakeApi()
        code, text = self._run(["--print"], api=api)
        self.assertEqual(code, 0)
        self.assertEqual(api.calls, [])
        body = json.loads(text)
        self.assertEqual(body["name"], protection.RULESET_NAME)
        self.assertEqual(body["enforcement"], "active")

    def test_repo_override_reaches_the_api_path(self) -> None:
        api = _FakeApi(listed=[])
        self._run(["--check", "--repo", "owner/name"], api=api)
        self.assertEqual(api.calls[0][1], "/repos/owner/name/rulesets")

    def test_approvals_is_carried_into_the_body(self) -> None:
        code, text = self._run(["--print", "--approvals", "1"], api=_FakeApi())
        self.assertEqual(code, 0)
        body = json.loads(text)
        rule = next(r for r in body["rules"] if r["type"] == "pull_request")
        self.assertEqual(rule["parameters"]["required_approving_review_count"], 1)

    def test_default_mode_is_check(self) -> None:
        code, _ = self._run([], api=_FakeApi(listed=[]))
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
