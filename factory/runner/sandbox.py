"""Sandbox tiers for agent runs (R-020; plan G1b + G3c).

The frontier isolates agents in cloud VMs (Factory's Droid Computers,
OpenHands' Docker sandboxes, Copilot's Actions runners). Foundry's tiered
answer, honest about what each tier can and cannot do:

**Tier 1 — `worktree` (default, offline):** the agent runs in a git worktree
with credential scrubbing, the deny-list, and loop detection (existing), now
plus hard **resource limits** applied via a shell `ulimit` wrapper:

- `cpu_sec`  → `ulimit -t` (CPU seconds; kill on exceed — a runaway stage
  cannot eat the host)
- `addr_kb`  → `ulimit -v` (address space)
- `fsize_kb` → `ulimit -f` (largest file the run can write)
- `nproc`    → `ulimit -u` (max user processes — fork bombs die young)

The wrapper is `sh -c 'ulimit ...; exec "$@"' sh <cmd>` — deliberately NOT
`subprocess`'s `preexec_fn`, which is not thread-safe and G3a (R-025)
introduces threads. **Tier 1 does not limit network** — that is not a Python
feature; the rule and the profile notes say so. Host firewalling or tier 2
is the network story.

**Tier 2 — `docker` (declared per profile, verified on a Docker machine):**
the agent command runs inside `docker run --rm --network=none --read-only
--tmpfs /tmp ... -v <worktree>:/work:rw -w /work <image>`. `--network=none`
is the point: the agent cannot exfiltrate, cannot reach the forge, cannot
phone home; the scrubbed env means the forge token never enters the
container in the first place (defence in depth, like the deny-list).
`deploy/sandbox/Dockerfile` pins the agent CLI; the image digest belongs in
provenance (R-010 discipline).

No Docker in the build sandbox: tier 2 ships command construction, profile
validation, preflight integration, and a skip-without-Docker e2e
(`deploy/sandbox/e2e-sandbox.sh`). The live proof is G4c, run by an operator.

Stdlib only. Pure builders; the agent/runner decides whether to use them.
"""
from __future__ import annotations

import shutil
import subprocess

#: Closed vocabulary for tier-1 limits (profile key `sandbox_limits`).
LIMIT_KEYS = frozenset({"cpu_sec", "addr_kb", "fsize_kb", "nproc"})

#: Closed vocabulary for tier-2 container resources (profile keys).
DOCKER_MEM_RE = r"^\d+[kmg]$"

VALID_SANDBOXES = ("worktree", "docker")


class SandboxError(ValueError):
    """Malformed sandbox configuration — loud at load, never a silent default."""


def validate_limits(limits) -> dict:
    """Validate a `sandbox_limits` mapping; closed keys, positive ints only."""
    if limits is None:
        return {}
    if not isinstance(limits, dict):
        raise SandboxError(f"sandbox_limits must be an object, got {type(limits).__name__}")
    unknown = set(limits) - LIMIT_KEYS
    if unknown:
        raise SandboxError(f"unknown sandbox_limits key(s) {sorted(unknown)} "
                           f"(valid: {sorted(LIMIT_KEYS)})")
    out: dict[str, int] = {}
    for key, value in limits.items():
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise SandboxError(f"sandbox_limits.{key} must be a positive integer, got {value!r}")
        out[key] = value
    return out


#: ulimit flag per limit key (units are the shell's: -t seconds, -v/-f/-u KB/KB/count).
_ULIMIT_FLAG = {"cpu_sec": "-t", "addr_kb": "-v", "fsize_kb": "-f", "nproc": "-u"}


def wrap_with_limits(cmd: list[str], limits: dict | None) -> list[str]:
    """The tier-1 wrapper: `sh -c 'ulimit ...; exec "$@"' sh <cmd...>`.

    Empty/None limits return the command unchanged (the default preserves
    current behaviour — the house rule). Only the configured limits are
    applied; `exec` keeps the agent CLI as PID 1 of the wrapper so signals
    (the loop detector's kill, R-017) reach it.
    """
    limits = validate_limits(limits)
    if not limits or not cmd:
        return list(cmd)
    prelude = "; ".join(f"ulimit {_ULIMIT_FLAG[key]} {limits[key]}"
                        for key in sorted(limits))
    return ["sh", "-c", f"{prelude}; exec \"$@\"", "sh", *cmd]


def build_docker_command(cmd: list[str], worktree_abs: str, image: str,
                         mem: str = "2g", cpus: str = "2", pids_limit: int = 256,
                         env_allowlist: tuple[str, ...] = ()) -> list[str]:
    """The tier-2 wrapper: an isolated `docker run` around the agent command.

    `--network=none --read-only` + a sized `/tmp` tmpfs + resource caps; the
    worktree is mounted read-write at `/work` (the agent's only writable
    surface); `env_allowlist` names the env vars passed through with `-e`
    (the caller passes only the scrubbed set — by default just the model key).
    """
    if not image:
        raise SandboxError("docker sandbox needs an image")
    if not worktree_abs:
        raise SandboxError("docker sandbox needs an absolute worktree path")
    import re
    if not re.match(DOCKER_MEM_RE, str(mem)):
        raise SandboxError(f"sandbox_mem must look like '2g'/'512m', got {mem!r}")
    docker = ["docker", "run", "--rm",
              "--network=none", "--read-only",
              "--tmpfs", "/tmp:rw,size=64m",
              "--memory", str(mem), "--cpus", str(cpus),
              "--pids-limit", str(pids_limit),
              "-v", f"{worktree_abs}:/work:rw", "-w", "/work"]
    for name in env_allowlist:
        docker += ["-e", name]
    return [*docker, image, *cmd]


def docker_available(which=shutil.which) -> bool:
    return which("docker") is not None


def preflight_sandbox(sandbox: str, image: str | None, which=shutil.which) -> list[str]:
    """Profile-aware preflight entries for the sandbox tier (empty = ready)."""
    problems: list[str] = []
    if sandbox not in VALID_SANDBOXES:
        problems.append(f"sandbox {sandbox!r} not in {VALID_SANDBOXES}")
    if sandbox == "docker":
        if not image:
            problems.append("sandbox=docker but no sandbox_image set in the profile")
        if which("docker") is None:
            problems.append("sandbox=docker but the docker CLI is not on PATH")
    return problems
