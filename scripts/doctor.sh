#!/usr/bin/env bash
# Environment sanity: can this machine run the factory?
set -u
fail=0
check() { # name, command
  if command -v "$2" >/dev/null 2>&1; then echo "ok   $1 ($($2 --version 2>/dev/null | head -1 | cut -c1-40))"
  else echo "MISS $1 ($2 not found)"; fail=1; fi
}
check python3 python3
check git git
check make make
if command -v gh >/dev/null 2>&1; then
  if gh auth status >/dev/null 2>&1; then echo "ok   gh authenticated"; else echo "warn gh installed but NOT authenticated (real-forge ticks need it)"; fi
else echo "warn gh CLI not installed (only needed for real-forge ticks; simulate works without)"; fi
[ -f AGENTS.md ] || { echo "MISS AGENTS.md — run from repo root"; fail=1; }
[ -f factory/gates/quality-gate.md ] || { echo "MISS quality gate file"; fail=1; }
[ -n "${PULSE_API_TOKEN:-}" ] && echo "ok   PULSE_API_TOKEN set" || echo "warn PULSE_API_TOKEN unset (only needed for 'make dev')"
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" && echo "ok   python >= 3.11" || { echo "MISS python >= 3.11"; fail=1; }
exit $fail
