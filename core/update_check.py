"""Comprobación de actualizaciones en modo exclusivamente informativo.

Puede: consultar el último Release de GitHub y comparar versiones.
NO puede: descargar, ejecutar, sobrescribir ni modificar nada.

La actualización real (cuando exista) deberá implementarse aparte con
backup SHA256, protección contra sobrescritura y recuperación ante fallos.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass

from core.version import GITHUB_REPO, __version__

RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
USER_AGENT = "devhub-update-check"
TIMEOUT_S = 10


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str | None
    available: bool
    url: str | None
    error: str | None = None


def _parse_version(text: str) -> tuple[int, ...]:
    cleaned = text.strip().lstrip("vV")
    parts: list[int] = []
    for chunk in cleaned.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits and not parts:
            continue
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


def is_newer(latest: str, current: str) -> bool:
    """True si ``latest`` es estrictamente mayor que ``current``."""
    return _parse_version(latest) > _parse_version(current)


def check_for_updates(
    current: str = __version__,
    opener: object = None,
) -> UpdateInfo:
    """Consulta el último Release. Nunca lanza excepción ni modifica nada."""
    try:
        request = urllib.request.Request(
            RELEASES_API, headers={"User-Agent": USER_AGENT}
        )
        open_fn = opener or urllib.request.urlopen
        with open_fn(request, timeout=TIMEOUT_S) as response:  # type: ignore[operator]
            payload = json.loads(response.read().decode("utf-8"))
        tag = str(payload.get("tag_name") or "").strip()
        url = str(payload.get("html_url") or "").strip() or None
        if not tag:
            return UpdateInfo(current, None, False, url, "Respuesta sin tag_name")
        return UpdateInfo(current, tag, is_newer(tag, current), url)
    except Exception as exc:
        return UpdateInfo(current, None, False, None, str(exc))
