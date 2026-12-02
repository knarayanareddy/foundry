"""Deployment profiles (§7) — OpenJCockpit's compose/k8s/vm split, expressed
as Foundry runner configurations.

OpenJCockpit ships one compose dev stack and prod profiles for Kubernetes and
VM/VPS (`deploy/{compose,k8s,vm}`, kustomize base/components/overlays). Foundry
is a runner, not a platform, so a profile here is the next-smallest thing that
carries the same idea: one JSON file per deployment shape naming the agent,
team, forge, budget, and policy/authz surfaces — and `load_profile` validates
it loudly (unknown key, unknown profile, malformed JSON → `ProfileError`), so a
typo'd profile cannot silently run with someone else's defaults.

Shipped profiles (`deploy/profiles/`):

- `local` — offline simulation: stub agent, stub forge, no budget ceiling.
  This is `make simulate`; it must never fail on cost or need credentials.
- `ci` — GitHub Actions: claude agent (falls back to stub when no key), gh
  forge, 120k token budget, policy + authz surfaces on.
- `vm` — systemd/cron on a VM/VPS (OpenJCockpit's vm profile): same posture as
  `ci`, long-running, ledger+journal always on.
- `k8s` — job-per-ticket (OpenJCockpit's k8s overlays): same posture; resource
  limits are the cluster's job and are documented, not enforced by the runner.

A profile does NOT import the runner (no cycle): `profile_config_fields`
returns plain `RunnerConfig` kwargs, and `main()` assembles them. `preflight`
gains profile awareness via `profile_problems` — what the profile demands
(agent CLI present? policy dir? roles.json?) is checked before a tick, not
discovered an hour in.

Stdlib only.
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass

from .sandbox import (SandboxError, VALID_SANDBOXES, preflight_sandbox,
                      validate_limits)

DEFAULT_PROFILES_DIR = os.path.join("deploy", "profiles")

#: Keys a profile file may contain — anything else is a loud error, never a
#: silently ignored typo (the same discipline as the policy engine's vocabulary).
PROFILE_KEYS = frozenset({
    "agent", "team", "forge", "token_budget", "budget_warn_fraction",
    "policy_dir", "authz_file", "evidence_dir", "checks_command",
    "max_fix_rounds", "sealed_dir", "notes",
    # Gap-closure plan 06 (2026-12-02): sandbox tiers (R-020), model routing
    # (R-010 amendment), scan (R-019), operator tokens (R-022), MCP (R-023),
    # PDP backend (R-021). All default to current behaviour.
    "sandbox", "sandbox_image", "sandbox_mem", "sandbox_cpus", "sandbox_limits",
    "model_routes", "model_rates", "scan_allowlist",
    "require_operator_token", "token_file", "oidc_jwks", "oidc_issuer",
    "oidc_audience", "mcp_config", "policy_backend", "opa_binary",
    "codebase_index", "org_memory",
    # Plan G3a (R-025): bounded fan-out. sweep_budget_tokens is the sweep's
    # global ceiling; fanout_jobs sizes the generated k8s Job manifest;
    # worktree_root names the per-ticket worktree parent (RealGit fan-out).
    "sweep_budget_tokens", "fanout_jobs", "worktree_root",
})

VALID_POLICY_BACKENDS = ("json", "opa", "shadow")

VALID_AGENTS = ("stub", "claude")
VALID_FORGES = ("stub", "gh")


class ProfileError(ValueError):
    """Malformed or unknown profile — loud at load, never a silent default."""


@dataclass(frozen=True)
class Profile:
    name: str
    agent: str = "stub"
    team: str = "solo"
    forge: str = "stub"
    token_budget: int | None = None
    budget_warn_fraction: float = 0.8
    policy_dir: str | None = None
    authz_file: str | None = None
    evidence_dir: str = "evidence/runs"
    checks_command: str = "python3 -m unittest discover -s tests -q"
    max_fix_rounds: int = 2
    sealed_dir: str | None = None
    notes: str = ""
    # --- gap-closure plan 06 (defaults preserve current behaviour) ---
    sandbox: str = "worktree"                 # R-020: worktree | docker
    sandbox_image: str | None = None          # R-020 tier 2: agent image
    sandbox_mem: str = "2g"                   # R-020 tier 2: docker --memory
    sandbox_cpus: str = "2"                   # R-020 tier 2: docker --cpus
    sandbox_limits: dict | None = None        # R-020 tier 1: ulimit wrapper
    model_routes: str | None = None           # G1c: routes.json path
    model_rates: str | None = None            # G1c: rates.json path
    scan_allowlist: str | None = "factory/scan-allowlist.json"  # R-019
    require_operator_token: bool = False      # R-022
    token_file: str | None = None             # R-022
    oidc_jwks: str | None = None              # R-022: JWKS path or URL
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    mcp_config: bool = False                  # R-023: governed MCP server
    policy_backend: str = "json"              # R-021: json | opa | shadow
    opa_binary: str = "opa"                   # R-021
    codebase_index: bool = False              # R-024: ranked wisdom shortlist
    org_memory: bool = False                  # R-024: cross-run memory
    # --- plan G3a (R-025): bounded fan-out (defaults preserve behaviour) ---
    sweep_budget_tokens: int | None = None    # global ceiling for one sweep
    fanout_jobs: int = 1                      # N parallel Jobs for the manifest
    worktree_root: str | None = None          # per-ticket worktree parent


def profile_names(profiles_dir: str = DEFAULT_PROFILES_DIR) -> list[str]:
    if not os.path.isdir(profiles_dir):
        return []
    return sorted(f[:-5] for f in os.listdir(profiles_dir) if f.endswith(".json"))


def load_profile(name: str, profiles_dir: str = DEFAULT_PROFILES_DIR) -> Profile:
    """Load and validate `deploy/profiles/<name>.json`."""
    path = os.path.join(profiles_dir, f"{name}.json")
    if not os.path.exists(path):
        known = ", ".join(profile_names(profiles_dir)) or "(none)"
        raise ProfileError(f"unknown profile {name!r}; known profiles: {known}")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise ProfileError(f"cannot read profile {path}: {exc!r}") from exc
    except json.JSONDecodeError as exc:
        raise ProfileError(f"profile {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"profile {path}: must be a JSON object")
    unknown = set(data) - PROFILE_KEYS
    if unknown:
        raise ProfileError(f"profile {path}: unknown keys {sorted(unknown)} "
                           f"(valid: {sorted(PROFILE_KEYS)})")
    agent = data.get("agent", "stub")
    if agent not in VALID_AGENTS:
        raise ProfileError(f"profile {path}: agent {agent!r} not in {list(VALID_AGENTS)}")
    forge = data.get("forge", "stub")
    if forge not in VALID_FORGES:
        raise ProfileError(f"profile {path}: forge {forge!r} not in {list(VALID_FORGES)}")
    budget = data.get("token_budget")
    if budget is not None:
        if not isinstance(budget, int) or budget <= 0:
            raise ProfileError(f"profile {path}: token_budget must be a positive "
                               f"integer or null (null = unlimited)")
    warn = data.get("budget_warn_fraction", 0.8)
    if not isinstance(warn, (int, float)) or not (0 < warn <= 1):
        raise ProfileError(f"profile {path}: budget_warn_fraction must be in (0, 1]")
    rounds = data.get("max_fix_rounds", 2)
    if not isinstance(rounds, int) or rounds < 0:
        raise ProfileError(f"profile {path}: max_fix_rounds must be a non-negative integer")
    for key in ("team", "evidence_dir", "checks_command", "notes"):
        if key in data and not isinstance(data[key], str):
            raise ProfileError(f"profile {path}: {key} must be a string")
    for key in ("policy_dir", "authz_file", "sealed_dir"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            raise ProfileError(f"profile {path}: {key} must be a string or null")
    # --- plan-06 keys: validated loud, defaults preserve behaviour ---
    sandbox = data.get("sandbox", "worktree")
    if sandbox not in VALID_SANDBOXES:
        raise ProfileError(f"profile {path}: sandbox {sandbox!r} not in "
                           f"{list(VALID_SANDBOXES)}")
    if sandbox == "docker" and not data.get("sandbox_image"):
        raise ProfileError(f"profile {path}: sandbox=docker requires sandbox_image")
    limits = data.get("sandbox_limits")
    try:
        limits = validate_limits(limits)
    except SandboxError as exc:
        raise ProfileError(f"profile {path}: {exc}") from exc
    backend = data.get("policy_backend", "json")
    if backend not in VALID_POLICY_BACKENDS:
        raise ProfileError(f"profile {path}: policy_backend {backend!r} not in "
                           f"{list(VALID_POLICY_BACKENDS)}")
    require_token = data.get("require_operator_token", False)
    if not isinstance(require_token, bool):
        raise ProfileError(f"profile {path}: require_operator_token must be a boolean")
    if require_token and not (data.get("token_file") and data.get("oidc_jwks")):
        raise ProfileError(f"profile {path}: require_operator_token=true needs "
                           f"token_file and oidc_jwks (R-022: identity first)")
    mcp_config = data.get("mcp_config", False)
    if not isinstance(mcp_config, bool):
        raise ProfileError(f"profile {path}: mcp_config must be a boolean")
    codebase_index = data.get("codebase_index", False)
    if not isinstance(codebase_index, bool):
        raise ProfileError(f"profile {path}: codebase_index must be a boolean")
    org_memory = data.get("org_memory", False)
    if not isinstance(org_memory, bool):
        raise ProfileError(f"profile {path}: org_memory must be a boolean")
    for key in ("model_routes", "model_rates", "scan_allowlist", "token_file",
                "oidc_jwks", "oidc_issuer", "oidc_audience", "opa_binary",
                "sandbox_image", "sandbox_mem"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            raise ProfileError(f"profile {path}: {key} must be a string or null")
    if "sandbox_cpus" in data and not isinstance(data["sandbox_cpus"], str):
        raise ProfileError(f"profile {path}: sandbox_cpus must be a string")
    sweep_budget = data.get("sweep_budget_tokens")
    if sweep_budget is not None:
        if not isinstance(sweep_budget, int) or sweep_budget <= 0:
            raise ProfileError(f"profile {path}: sweep_budget_tokens must be a "
                               f"positive integer or null (null = no global ceiling)")
    fanout_jobs = data.get("fanout_jobs", 1)
    if not isinstance(fanout_jobs, int) or isinstance(fanout_jobs, bool) \
            or fanout_jobs < 1:
        raise ProfileError(f"profile {path}: fanout_jobs must be an integer >= 1")
    if "worktree_root" in data and data["worktree_root"] is not None \
            and not isinstance(data["worktree_root"], str):
        raise ProfileError(f"profile {path}: worktree_root must be a string or null")
    return Profile(name=name, agent=agent, team=data.get("team", "solo"),
                   forge=forge, token_budget=budget, budget_warn_fraction=float(warn),
                   policy_dir=data.get("policy_dir"), authz_file=data.get("authz_file"),
                   evidence_dir=data.get("evidence_dir", "evidence/runs"),
                   checks_command=data.get("checks_command",
                                           "python3 -m unittest discover -s tests -q"),
                   max_fix_rounds=rounds, sealed_dir=data.get("sealed_dir"),
                   notes=data.get("notes", ""),
                   sandbox=sandbox, sandbox_image=data.get("sandbox_image"),
                   sandbox_mem=data.get("sandbox_mem", "2g"),
                   sandbox_cpus=data.get("sandbox_cpus", "2"),
                   sandbox_limits=limits or None,
                   model_routes=data.get("model_routes"),
                   model_rates=data.get("model_rates"),
                   scan_allowlist=data.get("scan_allowlist"),
                   require_operator_token=require_token,
                   token_file=data.get("token_file"),
                   oidc_jwks=data.get("oidc_jwks"),
                   oidc_issuer=data.get("oidc_issuer"),
                   oidc_audience=data.get("oidc_audience"),
                   mcp_config=mcp_config, policy_backend=backend,
                   opa_binary=data.get("opa_binary", "opa"),
                   codebase_index=codebase_index, org_memory=org_memory,
                   sweep_budget_tokens=sweep_budget, fanout_jobs=fanout_jobs,
                   worktree_root=data.get("worktree_root"))


def profile_config_fields(profile: Profile, owner: str, repo: str = "") -> dict:
    """Plain `RunnerConfig` kwargs for a profile (no runner import — no cycle).

    `main()` spreads these into `RunnerConfig(**fields, owner=..., repo=...)`.
    """
    return {
        "team": profile.team,
        "token_budget": profile.token_budget,
        "budget_warn_fraction": profile.budget_warn_fraction,
        "policy_dir": profile.policy_dir,
        "authz_file": profile.authz_file,
        "evidence_dir": profile.evidence_dir,
        "checks_command": profile.checks_command,
        "max_fix_rounds": profile.max_fix_rounds,
        "sealed_dir": profile.sealed_dir,
        "profile": profile.name,
        # plan-06 RunnerConfig-compatible keys (sandbox*/model_* are consumed
        # by main() when it builds the agent, not by RunnerConfig):
        "scan_allowlist": profile.scan_allowlist,
        "require_operator_token": profile.require_operator_token,
        "token_file": profile.token_file,
        "oidc_jwks": profile.oidc_jwks,
        "oidc_issuer": profile.oidc_issuer,
        "oidc_audience": profile.oidc_audience,
        "mcp_config": profile.mcp_config,
        "policy_backend": profile.policy_backend,
        "opa_binary": profile.opa_binary,
        "codebase_index": profile.codebase_index,
        "org_memory": profile.org_memory,
        # plan G3a (R-025): fan-out knobs (fanout_jobs feeds the manifest
        # generator, not RunnerConfig).
        "sweep_budget_tokens": profile.sweep_budget_tokens,
        "worktree_root": profile.worktree_root,
    }


def profile_problems(profile: Profile, repo: str = "",
                     environ: dict[str, str] | None = None,
                     which=shutil.which) -> list[str]:
    """What this profile demands that the environment does not provide.

    Pure and injectable (like `preflight`): empty list = ready. The claude
    agent demands its CLI; the gh forge demands a repo + token; policy/authz
    surfaces demand their files. A profile that cannot run fails here, in
    seconds, instead of an hour in.
    """
    env = os.environ if environ is None else environ
    problems: list[str] = []
    if which("git") is None:
        problems.append("git not found on PATH")
    if profile.agent == "claude":
        if which("claude") is None:
            problems.append("profile demands the claude agent but `claude` is not "
                            "on PATH — install it or choose the stub profile")
        if not (env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN")
                or env.get("CLAUDE_CODE_OAUTH_TOKEN")):
            problems.append("profile demands the claude agent but no model key is set "
                            "(ANTHROPIC_API_KEY / CLAUDE_CODE_OAUTH_TOKEN)")
    if profile.forge == "gh":
        if which("gh") is None:
            problems.append("profile uses the gh forge but `gh` is not on PATH")
        if not repo:
            problems.append("profile uses the gh forge but no --repo/FOUNDRY_REPO given")
        if not (env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")):
            problems.append("profile uses the gh forge but neither GH_TOKEN nor "
                            "GITHUB_TOKEN is set")
    if profile.policy_dir and not os.path.isdir(profile.policy_dir):
        problems.append(f"profile policy_dir {profile.policy_dir!r} does not exist")
    if profile.authz_file and not os.path.exists(profile.authz_file):
        problems.append(f"profile authz_file {profile.authz_file!r} does not exist")
    # --- plan-06 environment demands ---
    problems.extend(preflight_sandbox(profile.sandbox, profile.sandbox_image,
                                      which=which))
    if profile.policy_backend in ("opa", "shadow") and which(profile.opa_binary) is None:
        problems.append(f"profile policy_backend={profile.policy_backend!r} but the "
                        f"OPA binary {profile.opa_binary!r} is not on PATH (R-021: "
                        f"the PDP is a CLI, not a server — install `opa` or use json)")
    if profile.require_operator_token:
        if not profile.token_file:
            problems.append("profile requires an operator token but no token_file is set")
        jwks = profile.oidc_jwks or ""
        if jwks and not jwks.startswith(("http://", "https://")) \
                and not os.path.exists(jwks):
            problems.append(f"profile oidc_jwks {jwks!r} does not exist (and is not a URL)")
    for key in ("model_routes", "model_rates"):
        value = getattr(profile, key, None)
        if value and not os.path.exists(value):
            problems.append(f"profile {key} {value!r} does not exist")
    return problems


def _k8s_memory(value: str) -> str:
    """Docker-style memory ("2g", "512m") -> k8s quantity ("2Gi", "512Mi").

    Unknown shapes pass through unchanged — kubectl, not here, is the
    arbiter of a quantity it recognises.
    """
    v = (value or "").strip().lower()
    if v.endswith("gi") or v.endswith("mi"):
        return v
    if v.endswith("g"):
        return v[:-1] + "Gi"
    if v.endswith("m"):
        return v[:-1] + "Mi"
    return v


def render_fanout_jobs(profile_name: str, jobs: int | None = None,
                       image: str = "foundry-runner:latest",
                       profiles_dir: str = DEFAULT_PROFILES_DIR) -> str:
    """N parallel k8s Jobs, one tick each — the k8s profile's fan-out (G3a).

    Job-per-ticket IS orchestration-level parallelism: N Jobs run N
    concurrent `tick`s, each claiming one ready ticket, each with the
    profile's own token budget. No in-process threads, no shared ledger
    head (chains are per-run), and the repo-level push lock keeps pushes
    honest even where Jobs share a filesystem.

    What this is NOT: a merger (backoffLimit 0 — a failed tick labels its
    ticket and the runner retries on the next tick; humans merge, per
    docs/factory/human-merge-playbook.md), and a pinned image — `image` is
    a placeholder; pin the digest in your registry like every other build
    artifact (R-010 discipline).
    """
    profile = load_profile(profile_name, profiles_dir=profiles_dir)
    n = profile.fanout_jobs if jobs is None else jobs
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ProfileError(f"fan-out jobs must be an integer >= 1 (got {n!r})")
    mem = _k8s_memory(profile.sandbox_mem)
    cpu = profile.sandbox_cpus or "2"
    docs: list[str] = []
    for i in range(n):
        docs.append(f"""# foundry fan-out — profile {profile.name}, job {i + 1}/{n}
# one Job = one tick = one ticket. backoffLimit 0: a failed tick labels its
# ticket (agent-needs-help / agent-stuck); retrying belongs to the runner,
# not the cluster. runAsUser 10001: the k8s profile's non-root discipline.
apiVersion: batch/v1
kind: Job
metadata:
  name: foundry-tick-{i}
  labels:
    app.kubernetes.io/name: foundry-runner
    app.kubernetes.io/instance: {profile.name}
    app.kubernetes.io/component: tick
spec:
  backoffLimit: 0
  completions: 1
  parallelism: 1
  ttlSecondsAfterFinished: 86400
  template:
    metadata:
      labels:
        app.kubernetes.io/name: foundry-runner
        app.kubernetes.io/instance: {profile.name}
        app.kubernetes.io/component: tick
    spec:
      restartPolicy: Never
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        runAsGroup: 10001
        fsGroup: 10001
      containers:
        - name: runner
          image: {image}  # PLACEHOLDER — pin the digest in your registry (R-010)
          args: ["tick", "--profile", "{profile.name}"]
          resources:
            requests:
              memory: {mem}
              cpu: "{cpu}"
            limits:
              memory: {mem}""")
    header = (f"# foundry fan-out manifest — {n} parallel tick Job(s), "
              f"profile {profile.name}\n"
              f"# generated by factory.runner.profiles.render_fanout_jobs; "
              f"per-run budget: {profile.token_budget or 'unlimited'} tokens\n")
    return header + "\n---\n".join(docs) + "\n"
