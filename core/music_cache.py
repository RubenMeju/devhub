"""Caché persistida del índice musical (tracks planos escaneados).

La biblioteca de música se carga al abrir la aplicación desde
``DATA_DIR/music_library.json`` en vez de reescanear la carpeta y
releer los tags de cada fichero. El escaneo es solo manual (botón en
la página Música); esta caché lo refleja tras cada escaneo con éxito.

Solo se guarda la lista plana de tracks + la carpeta de origen: los
artistas/álbumes/colecciones se reconstruyen al cargar con las mismas
funciones puras del escaneo (``build_music_library``), así no hay un
segundo esquema que mantener. Escritura atómica tmp + ``os.replace``
(mismo patrón que ``core/config.py``). Nunca lanza.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.atomic_write import atomic_write_bytes

logger = logging.getLogger(__name__)

MUSIC_CACHE_VERSION = 1
# Tope de lectura de la caché: una biblioteca musical real ocupa unos
# pocos MB de JSON; por encima es corrupción o un fichero ajeno.
_MAX_CACHE_BYTES = 128 * 1024 * 1024


def cache_path(base: Any = None) -> Path:
    """Ruta del fichero de caché (``base`` inyectable para tests)."""
    try:
        if base is not None:
            return Path(base)
        from core.config import MUSIC_LIBRARY_FILE

        return Path(MUSIC_LIBRARY_FILE)
    except Exception:  # noqa: BLE001 - respaldo junto al módulo
        return Path(__file__).resolve().parent.parent / "music_library.json"


def _norm_folder(folder: Any) -> str:
    try:
        from core.image_pipeline import normalize_path

        return normalize_path(str(folder or ""))
    except Exception:  # noqa: BLE001 - comparación simple si falla
        try:
            return str(Path(str(folder or "")).expanduser().resolve())
        except Exception:  # noqa: BLE001 - nunca lanza
            return str(folder or "")


def save_music_library(tracks: Any, folder: Any, base: Any = None) -> bool:
    """Persiste los tracks escaneados. True si se escribió el fichero."""
    try:
        rows = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        payload = {
            "version": MUSIC_CACHE_VERSION,
            "music_folder": str(folder or ""),
            "tracks": rows,
        }
        path = cache_path(base)
        text = json.dumps(payload, ensure_ascii=False, default=str)
        atomic_write_bytes(path, text.encode("utf-8"))
        return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin caché si falla
        logger.debug("core/music_cache.py:save_music_library fallo ignorado: %r", exc)
        return False


def load_music_library(expected_folder: Any, base: Any = None) -> list[dict[str, Any]] | None:
    """Tracks cacheados si la caché corresponde a ``expected_folder``.

    Devuelve ``None`` sin caché válida (ausente, corrupta, otra versión
    u otra carpeta). No comprueba la existencia de los ficheros: la
    limpieza ocurre en el próximo escaneo manual.
    """
    try:
        expected = _norm_folder(expected_folder)
        if not expected:
            return None
        path = cache_path(base)
        if not path.is_file():
            return None
        with path.open("rb") as handle:
            raw = handle.read(_MAX_CACHE_BYTES + 1)
        if len(raw) > _MAX_CACHE_BYTES:
            return None
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return None
        if data.get("version") != MUSIC_CACHE_VERSION:
            return None
        if _norm_folder(data.get("music_folder")) != expected:
            return None
        rows = data.get("tracks")
        if not isinstance(rows, list):
            return None
        return [dict(t) for t in rows if isinstance(t, dict)]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin caché si falla
        logger.debug("core/music_cache.py:load_music_library fallo ignorado: %r", exc)
        return None


def delete_music_library(base: Any = None) -> bool:
    """Borra la caché (cambio de carpeta). True si ya no existe."""
    try:
        path = cache_path(base)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return not path.exists()
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_cache.py:delete_music_library fallo ignorado: %r", exc)
        return False
