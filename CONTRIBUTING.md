# Contribuir a DevHub

¡Gracias por tu interés! La guía principal está en la sección
«Cómo contribuir» del [`README.md`](README.md#contribuir); este
documento resume los gates que CI exige para fusionar cambios.

## Antes de proponer un cambio

```bash
source venv/bin/activate
pip install --require-hashes -r requirements.txt
pip install -r requirements-dev.txt
make check   # env-check + lint + lint-s-clean + typecheck + typecheck-ui + tests rápidos
```

Gates bloqueantes en CI (job `test-fast-linux`):

- Suite rápida: `pytest tests -m "not slow" -n 4` + cobertura
  (ratchet global en `pyproject.toml` y mínimos por fichero en
  `scripts/check_file_coverage.py`; al mejorar un módulo se sube su
  mínimo, nunca se baja).
- `ruff check` (E9/F/BLE001) y `ruff check --select S` sobre todo
  `core/` y `ui/` (0 errores; los `noqa` llevan motivo en el sitio).
- `mypy core` y `mypy ui` en cero errores (sin `--strict`; ambos son
  bloqueantes en CI y en `make check`).
- `pip-audit` sobre ambos ficheros de requirements.

Las suites *slow* (`-m slow`) son informativas en push/PR y corren
en serio cada semana (`.github/workflows/slow-weekly.yml`).

## Convenciones

- **Nunca subas** datos personales, bóvedas (`*.enc`), claves,
  `.env` ni binarios generados (`dist/`, `*.AppImage`, `venv/`):
  ya están en `.gitignore`.
- Versiones fijadas: cualquier dependencia nueva va con pin exacto
  (`==`) en `requirements.txt` —con sus `--hash` de PyPI— y su
  licencia en `licenses/` + fila en `docs/DEPENDENCY-MANIFEST.md` y
  entrada en `THIRD-PARTY-NOTICES.md`. Los pines de desarrollo van
  en `requirements-dev.txt` (pin exacto sin hashes: herramientas fuera
  del bundle, grafo transitivo variable por SO; ver cabecera de ese
  fichero).
- La versión de la app vive solo en `core/version.py`; la receta
  AppImage la duplica (`packaging/linux/AppImageBuilder.yml`) y un
  test (`tests/test_packaging_version.py`) exige que coincidan.
- Estilo: el código en español sigue el patrón «nunca lanza» de
  `core/`/`ui/` (fallo → `logger.debug`, excepciones tipadas en los
  módulos puros). Sin formatter automático: respeta el estilo del
  fichero tocado (líneas ≈100).
- Interfaz en español (decisión documentada en `README.md` §
  Para desarrolladores): los textos nuevos van en español.
- Añade/actualiza tests en `tests/` con cada cambio; ejecuta
  también `python -m mypy core --ignore-missing-imports`.

## Validación en Windows

El soporte Windows está pendiente de validación en hardware real
(ver `docs/VALIDACION-WINDOWS.md`): cualquier prueba en una máquina
Windows real es especialmente valiosa.
