# Atajos de desarrollo de DevHub. Ver docs/BUILDING.md para el flujo completo.
#
# Uso:
#   make test-fast   # suite rápida (gate de CI en Linux)
#   make lint        # ruff bloqueante (E9/F/BLE001 según pyproject)
#   make typecheck   # mypy sobre core (ui: make typecheck-ui)
#   make env-check   # falla si el venv no coincide con requirements*.txt
#   make metrics     # baseline reproducible de la auditoría (scripts/audit_metrics.py)
#   make audit       # ruff S + pip-audit (informativos)

PYTHON ?= $(shell if [ -x venv/bin/python ]; then echo venv/bin/python; else echo python3; fi)
PYTEST ?= $(PYTHON) -m pytest

.PHONY: help test-fast test-slow lint lint-s lint-s-clean typecheck typecheck-ui env-check metrics audit check

help:
	@echo "Targets: test-fast, test-slow, lint, lint-s, lint-s-clean, typecheck, typecheck-ui, env-check, metrics, audit, check"

test-fast:
	$(PYTEST) tests -m "not slow" -n 4 -q -p no:cacheprovider

test-slow:
	$(PYTEST) tests -m "slow" -q -p no:cacheprovider

lint:
	$(PYTHON) -m ruff check core ui main.py tests

# Gate bloqueante S sobre core+ui (0 errores; los noqa llevan motivo
# en el sitio). main.py queda fuera a proposito: los 2 S110 del CLI
# temprano (--help/--version sin logger a proposito).
lint-s:
	$(PYTHON) -m ruff check --select S core ui

# Alias historico del gate completo (espejo en release.yml).
lint-s-clean:
	$(PYTHON) -m ruff check --select S core ui

typecheck:
	$(PYTHON) -m mypy core --ignore-missing-imports

# Gate bloqueante sobre todo ui/ (0 errores desde que los mixins
# declaran su contrato de host en ui/*_host.py).
typecheck-ui:
	$(PYTHON) -m mypy ui --ignore-missing-imports

env-check:
	$(PYTHON) scripts/check_env_sync.py

metrics:
	$(PYTHON) scripts/audit_metrics.py

audit:
	-$(PYTHON) -m ruff check --select S core ui main.py
	$(PYTHON) -m pip_audit -r requirements.txt --no-deps --disable-pip
	$(PYTHON) -m pip_audit -r requirements-dev.txt --no-deps --disable-pip

check: env-check lint lint-s-clean typecheck typecheck-ui test-fast
