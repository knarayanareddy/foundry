# Tier-2 agent sandbox image (R-020 completion, plan G3c).
#
# WHAT THIS IS: the container the foundry runner spawns agent runs inside
# when a profile sets `sandbox: docker`. The runner's wrapper
# (`factory/runner/sandbox.py::build_docker_command`) mounts the ticket
# worktree at /work (rw — the agent's ONLY writable surface), gives the
# container NO network, a read-only rootfs, a sized /tmp tmpfs, memory/cpus/
# pids caps, and passes through ONLY the scrubbed env allowlist (the model
# key — the forge token never enters; scrubbing already guarantees it, the
# container makes it structural).
#
# WHAT THIS IS NOT: a hardening guide. No user-namespacing tricks, no
# seccomp profiles beyond docker's defaults, no read-only /work (the agent
# must write code there). Hardening past this point belongs with whoever
# operates the cluster — the same honesty note as deploy/keycloak/.
#
# PINNING (R-010 discipline): the claude CLI version is a BUILD ARG and has
# no magic default — an unpinned build fails loudly at `npm install`
# ("PIN_ME" is not a version). Pin it, then record the image digest in the
# run provenance the way `agent_version` records the CLI build:
#
#   docker build -t foundry-sandbox:1.0 \
#     --build-arg CLAUDE_CODE_VERSION=1.0.24 deploy/sandbox/
#   docker inspect --format '{{index .RepoDigests 0}}' foundry-sandbox:1.0
#
# NOT BUILT IN THE FOUNDRY BUILD SANDBOX (no Docker there): this Dockerfile
# is authored against node:22-bookworm-slim and the published npm package
# name; boot it with `bash deploy/sandbox/e2e-sandbox.sh` on a Docker
# machine and treat the image as live only when that script exits 0.

ARG NODE_IMAGE=node:22-bookworm-slim
FROM ${NODE_IMAGE}

# The agent CLI version — deliberately unpinned by default (fails loudly).
ARG CLAUDE_CODE_VERSION=PIN_ME
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} \
    && npm cache clean --force

# git for the worktree plumbing the runner does outside the container; the
# agent itself only reads/writes /work. ca-certs + tini for a well-behaved
# PID 1. No shell history, no editor traps.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

# The worktree mount point (the runner passes -w /work).
WORKDIR /work

# The runner's docker wrapper already passes --network=none, --read-only,
# the tmpfs and the caps at RUN time; the image adds nothing that could
# weaken them. Entry is whatever the wrapper appends after the image name.
ENTRYPOINT []
CMD ["claude", "--version"]
