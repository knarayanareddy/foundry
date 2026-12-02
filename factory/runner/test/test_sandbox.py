"""Sandbox tests (R-020, G1b/C) — limits, the tier-1 wrapper, docker plan.

Offline, stdlib only. The rlimit wrapper actually runs a child; the docker
command is *constructed* and inspected but never booted (no Docker in this
sandbox — booting it is a G4 proof, and the tests say so plainly).
"""
import os
import subprocess
import sys
import tempfile
import unittest

from factory.runner.sandbox import (
    LIMIT_KEYS,
    SandboxError,
    VALID_SANDBOXES,
    build_docker_command,
    docker_available,
    preflight_sandbox,
    validate_limits,
    wrap_with_limits,
)


class LimitsTests(unittest.TestCase):
    def test_default_limits_are_empty_by_design(self) -> None:
        # the house rule: no limits configured == current behaviour untouched
        self.assertEqual(validate_limits(None), {})
        self.assertEqual(validate_limits({}), {})

    def test_partial_limits_pass_through(self) -> None:
        self.assertEqual(validate_limits({"cpu_sec": 10}), {"cpu_sec": 10})
        self.assertEqual(validate_limits({"nproc": 64}), {"nproc": 64})

    def test_malformed_limits_fail_loud(self) -> None:
        for bad in ({"nope": 1},                # unknown key
                    {"cpu_sec": -5},            # not positive
                    {"cpu_sec": 0},
                    {"cpu_sec": "ten"},         # not an int
                    {"cpu_sec": True},          # bool is not an int here
                    "not-a-dict"):
            with self.subTest(bad=bad):
                with self.assertRaises(SandboxError):
                    validate_limits(bad)
        self.assertEqual(set(LIMIT_KEYS), {"cpu_sec", "addr_kb", "fsize_kb",
                                           "nproc"})


class WrapWithLimitsTests(unittest.TestCase):
    def test_empty_limits_return_command_unchanged(self) -> None:
        cmd = [sys.executable, "-c", "print(1)"]
        self.assertEqual(wrap_with_limits(cmd, None), cmd)
        self.assertEqual(wrap_with_limits(cmd, {}), cmd)

    def test_wrapper_shape_keeps_signals_working(self) -> None:
        wrapped = wrap_with_limits([sys.executable, "-c", "pass"],
                                   {"cpu_sec": 5, "fsize_kb": 1024})
        self.assertEqual(wrapped[0], "sh")
        self.assertEqual(wrapped[1], "-c")
        self.assertIn("exec \"$@\"", wrapped[2])   # exec keeps PID for signals
        self.assertIn("ulimit -t 5", wrapped[2])
        self.assertIn("ulimit -f 1024", wrapped[2])
        self.assertEqual(wrapped[3:], ["sh", sys.executable, "-c", "pass"])

    def test_file_size_limit_is_actually_enforced(self) -> None:
        tmp = tempfile.mkdtemp()
        child = [sys.executable, "-c",
                 "open('big.bin','wb').write(b'x' * 10_000_000)"]
        wrapped = wrap_with_limits(child, {"fsize_kb": 512})  # 0.5 MB cap
        proc = subprocess.run(wrapped, cwd=tmp, capture_output=True, timeout=30)
        self.assertNotEqual(proc.returncode, 0,
                            "writing past ulimit -f must kill the child")
        big = os.path.join(tmp, "big.bin")
        if os.path.exists(big):
            self.assertLess(os.path.getsize(big), 10_000_000)

    def test_arguments_pass_through_the_wrapper(self) -> None:
        wrapped = wrap_with_limits(
            [sys.executable, "-c",
             "import sys; print(' '.join(sys.argv[1:]))", "alpha", "beta"],
            {"cpu_sec": 5})
        proc = subprocess.run(wrapped, capture_output=True, text=True,
                              timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.split(), ["alpha", "beta"])


class DockerPlanTests(unittest.TestCase):
    def _command(self, **kw):
        kw.setdefault("mem", "2g")
        return build_docker_command([sys.executable, "-c", "print(1)"],
                                    tempfile.mkdtemp(), **kw)

    def test_command_is_isolated_and_capped(self) -> None:
        wt = tempfile.mkdtemp()
        cmd = build_docker_command([sys.executable, "-c", "print(1)"], wt,
                                   image="python:3.12-slim", mem="2g",
                                   cpus="2", pids_limit=256,
                                   env_allowlist=("ANTHROPIC_API_KEY",))
        text = " ".join(cmd)
        self.assertIn("--network=none", text)     # no egress at all
        self.assertIn("--read-only", text)        # no writes outside /work
        self.assertIn("--tmpfs", text)
        self.assertIn("--memory 2g", text)
        self.assertIn("--cpus 2", text)
        self.assertIn("--pids-limit 256", text)
        self.assertIn(f"{wt}:/work:rw", text)     # the one writable surface
        self.assertIn("-e ANTHROPIC_API_KEY", text)
        self.assertEqual(cmd[-4:], ["python:3.12-slim", sys.executable,
                                    "-c", "print(1)"])

    def test_malformed_docker_config_fails_loud(self) -> None:
        wt = tempfile.mkdtemp()
        cases = [  # (worktree, image, kwargs)
            (wt, "", {}),                              # no image
            ("", "x", {}),                             # no worktree
            (wt, "x", {"mem": "gigabytes"}),           # bad mem shape
            (wt, "x", {"mem": "2"}),                   # mem without unit
        ]
        for worktree, image, kw in cases:
            with self.subTest(image=image, kw=kw):
                with self.assertRaises(SandboxError):
                    build_docker_command(["echo"], worktree, image, **kw)


class PreflightTests(unittest.TestCase):
    def test_worktree_tier_needs_nothing(self) -> None:
        self.assertEqual(preflight_sandbox("worktree", None), [])

    def test_docker_tier_names_every_missing_piece(self) -> None:
        self.assertEqual(VALID_SANDBOXES, ("worktree", "docker"))
        # no docker binary on PATH (the case in this sandbox, and any CI box
        # without Docker): the preflight must say so, never fake success
        fake_which = lambda name: None
        problems = preflight_sandbox("docker", "python:3.12-slim",
                                     which=fake_which)
        self.assertTrue(any("docker CLI" in p for p in problems), problems)
        # no image set
        problems = preflight_sandbox("docker", None, which=fake_which)
        self.assertTrue(any("sandbox_image" in p for p in problems), problems)
        # both missing
        problems = preflight_sandbox("docker", None,
                                     which=lambda n: "/usr/bin/" + n)
        self.assertEqual(len(problems), 1)
        # fully configured docker box
        self.assertEqual(preflight_sandbox("docker", "img:tag",
                                           which=lambda n: "/usr/bin/docker"),
                         [])
        # unknown tier
        self.assertTrue(preflight_sandbox("vm", None))

    def test_docker_available_reflects_which(self) -> None:
        self.assertFalse(docker_available(which=lambda name: None))
        self.assertTrue(docker_available(which=lambda name: "/usr/bin/docker"))


if __name__ == "__main__":
    unittest.main()
