"""Novedades del Inicio de Ocio: estrenos de cine desde TMDB con caché local.

- Fuente: ``TMDBClient.get_now_playing_details()`` (cartelera + próximos,
  idioma es-ES, región ES). Solo películas, según lo pedido.
- Caché: ``<DATA_DIR>/tmdb_novedades.json`` con ``{fetched_at, items}`` y
  TTL de 12 h. Sin red, con la bóveda bloqueada o sin clave se sirve la
  caché anterior; si no hay caché, lista vacía (la UI muestra el estado
  amable, nunca un error rojo).
- Pósters: se descargan a ``<media_posters>/novedades/tmdb-<id>.jpg`` con
  ``download_image()`` y el dict resultante lleva ``poster`` con la ruta
  local, reutilizando así el ``ImagePipelineService`` existente (que solo
  lee ficheros locales).
- Sin Qt ni hilos propios: :func:`refresh_novedades` es síncrona y debe
  llamarse desde un worker en fondo. ``TMDBRequestAbortedError`` siempre
  propaga (guarda cooperativa de Fase 2C).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

CACHE_TTL_SECONDS = 12 * 3600
NOVEDADES_LIMIT = 15
NOVEDADES_POSTERS_SUBDIR = "novedades"


def _novedades_paths(
    base_dir: str | Path | None = None,
) -> tuple[Path, Path]:
    """(fichero caché JSON, directorio de pósters) para Novedades."""
    if base_dir is not None:
        root = Path(base_dir).expanduser()
        return root / "tmdb_novedades.json", root / NOVEDADES_POSTERS_SUBDIR
    try:
        from core.config import DATA_DIR, MEDIA_POSTERS_DIR
    except (AttributeError, ImportError, OSError, TypeError, ValueError):
        root = Path.home() / ".local" / "share" / "devhub"
        return root / "tmdb_novedades.json", root / "media_posters" / NOVEDADES_POSTERS_SUBDIR
    return Path(DATA_DIR) / "tmdb_novedades.json", Path(MEDIA_POSTERS_DIR) / NOVEDADES_POSTERS_SUBDIR


def load_cached_novedades(base_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Lee la caché de novedades (solo items con póster local vigente)."""
    cache_file, _ = _novedades_paths(base_dir)
    try:
        raw = cache_file.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return []
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return []
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    from core.tmdb_client import safe_trailer_url

    valid: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # La caché es fichero local: una trailer_url envenenada no debe
        # llegar jamás a presentarse/abrirse tal cual (misma defensa que
        # en la capa de listado, ahora también al leer la caché).
        if "trailer_url" in item:
            item["trailer_url"] = safe_trailer_url(item.get("trailer_url"))
        poster = item.get("poster")
        if poster and isinstance(poster, str):
            try:
                if not Path(poster).is_file():
                    continue
            except (OSError, ValueError):
                continue
        valid.append(item)
    return valid


def is_cache_fresh(base_dir: str | Path | None = None) -> bool:
    """True si la caché existe y no supera el TTL."""
    cache_file, _ = _novedades_paths(base_dir)
    try:
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        fetched_at = float(payload.get("fetched_at") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return (time.time() - fetched_at) < CACHE_TTL_SECONDS


def _save_cache(items: list[dict[str, Any]], base_dir: str | Path | None = None) -> None:
    cache_file, _ = _novedades_paths(base_dir)
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    payload = {"fetched_at": time.time(), "items": items}
    try:
        text = json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError):
        return
    try:
        # Helper canónico: temporal mkstemp O_EXCL en el mismo
        # directorio (0600) + replace atómico. El antiguo
        # ``with_suffix(".tmp")`` fijo seguía symlinks y dejaba la
        # caché con permisos por defecto del umask.
        from core.atomic_write import atomic_write_bytes

        atomic_write_bytes(cache_file, text.encode("utf-8"), mode=0o600)
    except OSError:
        pass


def _pick_trailer(videos: list[dict[str, Any]]) -> str | None:
    """Primer tráiler/teaser oficial de YouTube (igual que TMDBClient).

    La ``key`` viene del servidor TMDB: sin validar permitiría inyectar
    ``&``/``?``/``#`` en la URL persistida. Misma regex que
    ``TMDBClient._pick_trailer`` (vía ``safe_trailer_url``).
    """
    from core.tmdb_client import safe_trailer_url

    for item in videos or []:
        if not isinstance(item, dict):
            continue
        if item.get("site") != "YouTube":
            continue
        if item.get("type") not in ("Trailer", "Teaser"):
            continue
        key = item.get("key")
        if isinstance(key, str):
            # safe_trailer_url valida la key (regex única en tmdb_client)
            url = safe_trailer_url(f"https://www.youtube.com/watch?v={key}")
            if url is not None:
                return url
    return None


def _resolve_trailers(client: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Añade ``trailer_url`` a cada estreno (best-effort, sin lanzar)."""
    get_videos = getattr(client, "get_movie_videos", None)
    if not callable(get_videos):
        return items
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            tmdb_id = int(item.get("tmdb_id") or 0)
        except (TypeError, ValueError):
            continue
        if tmdb_id <= 0:
            continue
        try:
            item["trailer_url"] = _pick_trailer(get_videos(tmdb_id))
        except Exception:  # noqa: BLE001 - best-effort documentado (sin lanzar)
            item.setdefault("trailer_url", None)
    return items


def resolve_posters(
    items: list[dict[str, Any]],
    base_dir: str | Path | None = None,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """Descarga los pósters que falten y fija ``poster`` con la ruta local.

    Reutiliza el fichero ya descargado si existe. Nunca lanza: un póster
    que falle simplemente deja ``poster=None`` (la tarjeta pinta su
    placeholder).
    """
    from core.tmdb_client import download_image

    _, posters_dir = _novedades_paths(base_dir)
    try:
        posters_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return items
    resolved: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        # Confinamiento: el id (de JSON/cache) jamás puede salir del
        # directorio de pósters vía separadores de ruta.
        import re as _re

        _raw_id = str(item.get("id", "tmdb-0"))
        if not _re.fullmatch(r"[A-Za-z0-9_-]+", _raw_id):
            item["poster"] = None
            resolved.append(item)
            continue
        dest = posters_dir / f"{_raw_id}.jpg"
        try:
            if dest.is_file():
                item["poster"] = str(dest)
                resolved.append(item)
                continue
        except (OSError, ValueError):
            resolved.append(item)
            continue
        url = item.get("poster_url")
        if url and isinstance(url, str):
            try:
                if download_image(url, dest, timeout=timeout):
                    item["poster"] = str(dest)
                else:
                    item["poster"] = None
            except Exception:  # noqa: BLE001 - "nunca lanza" (placeholder si falla)
                item["poster"] = None
        else:
            item["poster"] = None
        resolved.append(item)
    return resolved


def refresh_novedades(
    client: Any,
    base_dir: str | Path | None = None,
    limit: int = NOVEDADES_LIMIT,
    force: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Devuelve ``(items, estado)`` con ``estado`` en {"fresh","cache","empty"}.

    - ``fresh``: red OK, caché actualizada.
    - ``cache``: fallo de red o caché vigente (``force=False`` y TTL válido).
    - ``empty``: sin red ni caché previa.
    Llamar desde un worker en fondo (peticiones síncronas). Sin cliente
    (bóveda bloqueada / sin clave) → ``(caché, "cache")`` o ``([], "empty")``.
    """
    if not force and is_cache_fresh(base_dir):
        cached = load_cached_novedades(base_dir)
        if cached:
            return cached[: max(1, int(limit))], "cache"
    if client is None:
        cached = load_cached_novedades(base_dir)
        return (cached[: max(1, int(limit))], "cache") if cached else ([], "empty")
    try:
        items = client.get_now_playing_details(
            limit=max(1, int(limit)), region="ES"
        )
    except Exception:  # noqa: BLE001 - degradar a caché (ver comentario)
        # Guarda cooperativa (locked/stale/interrupted) o error de red:
        # degradar a caché sin exponer secretos ni trazas.
        cached = load_cached_novedades(base_dir)
        return (cached[: max(1, int(limit))], "cache") if cached else ([], "empty")
    items = _resolve_trailers(client, list(items or []))
    items = resolve_posters(items, base_dir)
    _save_cache(items, base_dir)
    return items[: max(1, int(limit))], ("fresh" if items else "empty")
