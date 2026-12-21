# Atajos de desarrollo de DevHub. Ver docs/BUILDING.md para el flujo completo.
#
# Uso:
#   make test-fast   # suite rápida (gate de CI en Linux)
#   make lint        # ruff bloqueante (E9/F/BLE001 según pyproject)
#   make typecheck   # mypy informativo sobre core
#   make env-check   # falla si el venv no coincide con requirements*.txt
#   make metrics     # baseline reproducible de la auditoría (scripts/audit_metrics.py)
#   make audit       # ruff S + pip-audit (informativos)

PYTHON ?= $(shell if [ -x venv/bin/python ]; then echo venv/bin/python; else echo python3; fi)
PYTEST ?= $(PYTHON) -m pytest

.PHONY: help test-fast test-slow lint lint-s typecheck env-check metrics audit check

help:
	@echo "Targets: test-fast, test-slow, lint, lint-s, typecheck, env-check, metrics, audit, check"

test-fast:
	$(PYTEST) tests -m "not slow" -n 4 -q -p no:cacheprovider

test-slow:
	$(PYTEST) tests -m "slow" -q -p no:cacheprovider

lint:
	$(PYTHON) -m ruff check core ui main.py tests

lint-s:
	$(PYTHON) -m ruff check --select S core ui main.py

typecheck:
	$(PYTHON) -m mypy core --ignore-missing-imports

env-check:
	$(PYTHON) scripts/check_env_sync.py

metrics:
	$(PYTHON) scripts/audit_metrics.py

audit:
	-$(PYTHON) -m ruff check --select S core ui main.py
	@command -v pip-audit >/dev/null 2>&1 && pip-audit -r requirements.txt || echo "pip-audit no está en PATH: instálalo con 'pip install pip-audit==2.7.3'"

check: env-check lint test-fast
