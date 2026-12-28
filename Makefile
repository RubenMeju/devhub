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

# Gate por fichero en ui/: modulos ya limpios con follow-imports=skip
# (el resto de ui/ sigue informativo; subir ficheros a esta lista al
# dejarlos en verde, nunca bajarla).
typecheck-ui:
	$(PYTHON) -m mypy ui/media_card.py ui/music_queue_state.py ui/player_pip.py ui/docker_logs_dialog.py ui/series_dialog.py ui/player_helpers.py ui/music_controller.py ui/player_time.py ui/pip_window.py ui/seek_slider.py ui/ocio_empty.py --ignore-missing-imports --follow-imports=skip

env-check:
	$(PYTHON) scripts/check_env_sync.py

metrics:
	$(PYTHON) scripts/audit_metrics.py

audit:
	-$(PYTHON) -m ruff check --select S core ui main.py
	$(PYTHON) -m pip_audit -r requirements.txt --no-deps --disable-pip
	$(PYTHON) -m pip_audit -r requirements-dev.txt --no-deps --disable-pip

check: env-check lint lint-s-clean typecheck typecheck-ui test-fast
