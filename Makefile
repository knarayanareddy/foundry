# Foundry — one command per stage of the loop
PY ?= python3

.PHONY: help dev test lint ci simulate doctor seed digest digest-stale kpi monitor status-page dashboard ui verify-ledger policy-equivalence shadow-audit g4-verify board eval review protect protect-check clean

help:
	@echo "make dev          run Pulse locally"
	@echo "make test         unit tests (product + runner + factory tools, offline)"
	@echo "make lint         compile-all + workflow/template checks"
	@echo "make ci           lint + test + scripts/check-*.sh"
	@echo "make simulate     scripted offline factory runs -> evidence/runs/"
	@echo "make doctor       environment sanity"
	@echo "make seed         demo data | make digest  generate today's digest"
	@echo "make monitor      synthetic Pulse checks -> evidence/monitoring/"
	@echo "make kpi          KPI table from evidence/runs/"
	@echo "make board        last 10 runs -> evidence/final/runs.html (exit 1 if a chain is broken)"
	@echo "make eval         score the frozen eval cases + compare the baseline (exit 1 on fail/drift)"
	@echo "make review       first-party review of the branch vs origin/main (exit 1 = blocking finding)"
	@echo "make digest-stale idempotent digest (regenerates only when stale)"
	@echo "make verify-ledger RUN=<run-id>  verify a run's audit ledger chain"
	@echo "make status-page  KPI page -> evidence/final/ + evidence report -> evidence/report.html"
	@echo "make dashboard    read-only dashboard: runs, traces, evals, spend (http://localhost:8765)"
	@echo "make ui           the console: every screen + allowlisted jobs (http://localhost:8770)"
	@echo "make policy-equivalence  G4b: JSON engine vs real opa -> evidence/live/ artifact (needs opa)"
	@echo "make shadow-audit        G4b: audit the shadow week -> cutover-gate artifact"
	@echo "make g4-verify           G4 board: PROVEN/OPEN per item from evidence/live/ artifacts (exit 0 = closed)"
	@echo "make protect-check       is 'main' protected as governance §5 requires? (exit 1 = not)"
	@echo "make protect             create/update the protect-main ruleset (needs an admin token)"

dev:
	@test -n "$$PULSE_API_TOKEN" || (echo "set PULSE_API_TOKEN first"; exit 1)
	$(PY) -m pulse.server

test:
	$(PY) -m unittest discover -s tests -q
	$(PY) -m unittest discover -s factory/runner/test -t . -q
	$(PY) -m unittest discover -s factory/test -t . -q

# Red tests for spec-backed tickets (tests/spec/spec_*.py). These define the
# contract for in-flight specs and FAIL by design until the ticket is
# implemented — they are deliberately outside `test`/`ci` so the green suite
# stays green. The spec_* name keeps default `test*.py` discovery from
# collecting them; this target opts in explicitly.
spec-tests:
	$(PY) -m unittest discover -s tests/spec -t . -p "spec_*.py" -q

lint:
	$(PY) -m compileall -q pulse factory tests scripts 2>/dev/null || true
	$(PY) -m compileall -q pulse factory tests
	@bash scripts/check-workflows.sh --strict
	@bash scripts/check-links.sh

ci: lint test eval
	@echo "CI: all green"

simulate:
	$(PY) -m factory.runner.runner simulate

doctor:
	@bash scripts/doctor.sh

seed:
	$(PY) -m pulse.jobs seed

digest:
	$(PY) -m pulse.jobs digest

monitor:
	$(PY) -m factory.monitor

kpi:
	$(PY) -m factory.kpi

# The ten-run page: what happened, what it cost, whether the evidence holds up.
# Renders to a file because a board is for looking at; it still prints the table
# and exits 1 if any run's journal or ledger fails verification, so CI can gate.
board:
	-$(PY) -m factory.board --runs 10 --html --out evidence/final/runs.html
	$(PY) -m factory.board --runs 10

# The eval set: every case is a frozen run plus checks it never saw. This is a
# regression gate for the harness, not a model benchmark - a change that breaks
# a contract, costs more than its ceiling or touches a governance file turns
# this red with the observed number named. Drift from the recorded baseline is
# also a failure: a changed judgement is a review event, not a green.
eval:
	$(PY) -m factory.evals

# The review the owner can run: diff + policy + secret scan -> findings with
# severities, locations and dispositions, plus a verdict. Deterministic, so it
# can gate CI; offline, so it works before a bot ever sees the PR.
# `--fail-on high` matches the CI step: a secret shape blocks, a governance or
# size finding is reported and flagged. `python3 -m factory.review` with no flag
# is the strict run (the gate policy: High and Medium block).
review:
	$(PY) -m factory.review --base origin/main --fail-on high

digest-stale:
	$(PY) -m pulse.jobs digest --if-stale

verify-ledger:
	@test -n "$(RUN)" || (echo "usage: make verify-ledger RUN=<run-id> (see evidence/runs/)"; exit 1)
	$(PY) -m factory.runner.ledger verify evidence/runs/$(RUN)/ledger.jsonl

status-page:
	$(PY) scripts/status_page.py

# The dashboard is a view over evidence, never a second source of truth: same
# run dirs, same eval cases, same verifiers. Read-only by construction (GET and
# HEAD; every write method is 405).
dashboard:
	$(PY) -m factory.runner.status --port 8765

# The product surface: 15 screens over the whole factory, and the only write
# path (named jobs, audited). See docs/factory/ui.md.
ui:
	$(PY) -m factory.web.app --port 8770

# Drives a *running* console over HTTP: every screen, every tab, every link,
# a real job, the policy round trip, and the refusals. Start `make ui` first.
e2e:
	$(PY) -m factory.test.e2e_console --base http://127.0.0.1:$${PORT:-8770}

policy-equivalence:
	$(PY) scripts/policy_equivalence.py

shadow-audit:
	$(PY) -m factory.shadowaudit

g4-verify:
	$(PY) -m factory.g4verify

# Governance §5 as a command instead of a paragraph. `protect-check` is
# read-only and works with any token that can read rulesets; `protect` mutates
# repository settings and needs `Administration: write` (repo admin) —
# GITHUB_TOKEN and the App token cannot, which is why §5 was still open.
protect-check:
	@$(PY) -m factory.protection --check

protect:
	@$(PY) -m factory.protection --apply

clean:
	find . -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true
	rm -f pulse.db
	@echo "cleaned"
