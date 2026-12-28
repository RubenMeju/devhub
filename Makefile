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
	$(PYTHON) -m mypy ui/__init__.py ui/about.py ui/dashboard_tab.py ui/docker_logs_dialog.py ui/docker_worker.py ui/drives_widget.py ui/drives_worker.py ui/icons.py ui/latency_probe.py ui/media_card.py ui/media_detail_dialog.py ui/music_controller.py ui/music_covers.py ui/music_queue_panel.py ui/music_queue_state.py ui/next_episode_card.py ui/ocio_empty.py ui/ocio_music.py ui/ocio_pip.py ui/ocio_topbar.py ui/ocio_widgets.py ui/ocio_workers.py ui/opencode_tab.py ui/pip_window.py ui/player_helpers.py ui/player_overlay.py ui/player_pip.py ui/player_time.py ui/poster_dialog.py ui/rail_widget.py ui/seek_slider.py ui/series_dialog.py ui/settings_nav.py ui/shortcuts.py ui/shortcuts_help_dialog.py ui/stats_view.py ui/tasks_components.py ui/tasks_tab.py ui/theme.py ui/tmdb_worker_registry.py ui/tray.py ui/update_dialog.py ui/update_worker.py ui/vault_dialogs.py ui/vault_tab.py ui/weather_widget.py ui/widgets.py ui/worker_detach.py --ignore-missing-imports --follow-imports=skip

env-check:
	$(PYTHON) scripts/check_env_sync.py

metrics:
	$(PYTHON) scripts/audit_metrics.py

audit:
	-$(PYTHON) -m ruff check --select S core ui main.py
	$(PYTHON) -m pip_audit -r requirements.txt --no-deps --disable-pip
	$(PYTHON) -m pip_audit -r requirements-dev.txt --no-deps --disable-pip

check: env-check lint lint-s-clean typecheck typecheck-ui test-fast
