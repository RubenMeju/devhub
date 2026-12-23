"""Falla si el entorno actual no coincide con los pins declarados.

Compara cada ``nombre==versión`` de ``requirements.txt`` y
``requirements-dev.txt`` (raíz del repo) con las distribuciones
instaladas en el intérprete en curso (normalización PEP 503). Salida 1
si falta algún paquete o alguna versión difiere; 0 si todo coincide.
Pensado para ejecutarse con el venv del proyecto:
``venv/bin/python scripts/check_env_sync.py`` (o ``make env-check``).
Solo se comparan los pins exactos (``==``): el resto se ignora.
"""

from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_PIN_RE = re.compile(r"^([A-Za-z0-9_.-]+)==([^;\s#]+)")


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for filename in ("requirements.txt", "requirements-dev.txt"):
        path = ROOT / filename
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("-"):
                continue
            match = _PIN_RE.match(line)
            if match:
                pins[_normalize(match.group(1))] = match.group(2).strip()
    return pins


def _installed_versions() -> dict[str, str]:
    installed: dict[str, str] = {}
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if name:
            installed[_normalize(name)] = str(dist.version)
    return installed


def main() -> int:
    pins = _declared_pins()
    installed = _installed_versions()
    problems = 0
    for name in sorted(pins):
        declared = pins[name]
        found = installed.get(name)
        if found is None:
            print(f"MISSING  {name}: declarado {declared}, no instalado")
            problems += 1
        elif found != declared:
            print(f"DRIFT    {name}: declarado {declared}, instalado {found}")
            problems += 1
        else:
            print(f"OK       {name}=={declared}")
    if problems:
        print(
            f"\ncheck_env_sync: {problems} diferencia(s). Sincroniza con:\n"
            "  python -m pip install --require-hashes -r requirements.txt"
            "  python -m pip install -r requirements-dev.txt"
        )
        return 1
    print("\ncheck_env_sync: entorno sincronizado con los pins.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
