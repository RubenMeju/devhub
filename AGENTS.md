# AGENTS.md — DevHub

DevHub: monitor del sistema, tareas, bóveda y centro multimedia (Python
≥3.12, PySide6). Este archivo es solo operativa para agentes; el detalle
canónico está en `README.md`, `CONTRIBUTING.md` y `pyproject.toml`.

## Comandos

```bash
source venv/bin/activate
make check        # env-check + lint + lint-s-clean + typecheck (core) + tests rápidos
make test-fast    # pytest rápido (gate de CI, ver CONTRIBUTING.md)
make lint         # ruff
make typecheck typecheck-ui   # mypy core y ui (deben dar cero errores)
```

## Reglas

- `core/` y `ui/` deben quedar en cero errores de mypy (`make check` y CI corren ambos).
- Dependencia nueva: pin exacto (`==`) en `requirements.txt` con hashes,
  licencia en `licenses/` y filas en `docs/DEPENDENCY-MANIFEST.md` y
  `THIRD-PARTY-NOTICES.md` (detalle en `CONTRIBUTING.md`).
- Nunca subas datos personales, bóvedas (`*.enc`), claves, `.env` ni
  binarios generados (`dist/`, `*.AppImage`, `venv/`).
