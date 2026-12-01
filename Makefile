# Foundry — one command per stage of the loop
PY ?= python3

.PHONY: help dev test lint ci simulate doctor seed digest kpi monitor status-page clean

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
	@echo "make status-page  self-contained status HTML -> evidence/final/"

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

ci: lint test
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

status-page:
	$(PY) scripts/status_page.py

clean:
	find . -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true
	rm -f pulse.db
	@echo "cleaned"
