"""Utilidades puras para mover un vídeo a la biblioteca (Películas/Series).

Sin Qt: infiere destino por el nombre del archivo, lista series existentes
y resuelve la carpeta final. La UI muestra el diálogo de destino y el
movimiento real lo hace ``core.downloads_service.move_to_library``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MoveDefaults:
    """Valores inferidos para proponer en el diálogo de mover."""

    filename: str
    movie_title: str
    year: int | None
    category: str
    show: str
    season: int
    episode: int | None
    episode_title: str
    episode_label: str


def format_episode_label(season: Any, episode: Any = None, episode_title: str = "") -> str:
    """Etiqueta tipo ``S01E02 · Título`` o ``Temporada 1``. Nunca lanza."""
    try:
        season_num = max(1, int(season))
    except (TypeError, ValueError, OverflowError):
        season_num = 1
    prefix = ""
    if episode is not None:
        try:
            prefix = f"S{season_num:02d}E{int(episode):02d}"
        except (TypeError, ValueError, OverflowError):
            prefix = ""
    if not prefix:
        return f"Temporada {season_num}"
    title = str(episode_title or "").strip()
    return f"{prefix} · {title}" if title else prefix


def infer_move_defaults(path: object, item: dict[str, Any] | None = None) -> MoveDefaults:
    """Infiera categoría, serie, temporada y título a partir del archivo.

    Prioriza el nombre del archivo (``parse_episode``/``is_episode``);
    el ``kind`` del item solo decide la categoría sugerida. Nunca lanza.
    """
    try:
        raw_path = str(path or "")
    except Exception:  # noqa: BLE001 - contrato nunca lanza
        raw_path = ""
    try:
        p = Path(raw_path)
        name = p.name or raw_path
        stem = p.stem or name
    except Exception:  # noqa: BLE001 - contrato nunca lanza
        name = raw_path
        stem = raw_path
    data = item if isinstance(item, dict) else {}
    try:
        from core.media_manager import clean_title, extract_year, is_episode, parse_episode

        fallback_title = clean_title(name) or stem
        try:
            year_value = extract_year(name)
        except Exception:  # noqa: BLE001 - año opcional
            year_value = None
        try:
            episode_like = bool(is_episode(name))
        except Exception:  # noqa: BLE001 - detección opcional
            episode_like = False
        try:
            parsed = parse_episode(raw_path) if raw_path else {}
        except Exception:  # noqa: BLE001 - parseo opcional
            parsed = {}
    except Exception:  # noqa: BLE001 - sin media_manager: degradación mínima
        fallback_title = stem
        year_value = None
        episode_like = False
        parsed = {}

    kind = str(data.get("kind") or "")
    movie_title = str(data.get("title") or "").strip() or fallback_title
    year = data.get("year")
    if isinstance(year, bool) or not isinstance(year, int):
        year = year_value if isinstance(year_value, int) else None

    season: int = 1
    parsed_season = parsed.get("season") if isinstance(parsed, dict) else None
    if (
        isinstance(parsed_season, int)
        and not isinstance(parsed_season, bool)
        and parsed_season >= 1
    ):
        season = parsed_season

    episode: int | None = None
    parsed_episode = parsed.get("episode") if isinstance(parsed, dict) else None
    if isinstance(parsed_episode, int) and not isinstance(parsed_episode, bool):
        episode = parsed_episode

    episode_title = ""
    if isinstance(parsed, dict):
        episode_title = str(parsed.get("episode_title") or "").strip()

    show = ""
    item_show = str(data.get("show") or "").strip()
    item_title = str(data.get("title") or "").strip()
    if kind == "series" and (item_show or item_title):
        show = item_show or item_title
    elif isinstance(parsed, dict):
        parsed_show = str(parsed.get("show") or "").strip()
        try:
            parent_name = p.parent.name
        except Exception:  # noqa: BLE001 - ruta sin padre
            parent_name = ""
        # Si el parseo solo devolvió la carpeta contenedora (p. ej.
        # «Descargas») y no hay episodio, es un nombre genérico para
        # una serie: mejor el título del item o el nombre limpio.
        if parsed_show and (
            episode is not None or parsed_show.casefold() != parent_name.casefold()
        ):
            show = parsed_show
    if not show:
        show = item_show or (item_title if kind == "series" else "") or fallback_title or stem

    fallback_label = str(data.get("episode_label") or "").strip()
    if episode is not None:
        episode_label = format_episode_label(season, episode, episode_title)
    elif fallback_label:
        episode_label = fallback_label
    else:
        episode_label = format_episode_label(season, None, "")

    category = "series" if (kind == "series" or episode_like) else "movie"
    return MoveDefaults(
        filename=name,
        movie_title=movie_title,
        year=year,
        category=category,
        show=show,
        season=season,
        episode=episode,
        episode_title=episode_title,
        episode_label=episode_label,
    )


def list_existing_series(series_root: object) -> list[str]:
    """Nombres de carpetas de serie existentes directamente bajo la raíz."""
    try:
        text = str(series_root or "").strip()
        if not text:
            return []
        root = Path(text).expanduser()
        if not root.is_dir():
            return []
        names = [
            child.name
            for child in root.iterdir()
            if child.is_dir() and not child.name.startswith(".")
        ]
    except Exception:  # noqa: BLE001 - listado best-effort
        return []
    return sorted(names, key=str.casefold)


def resolve_move_destination(
    category: object,
    *,
    movies_folder: object = "",
    series_folder: object = "",
    show: object = "",
    season: object = 1,
) -> Path:
    """Carpeta final del movimiento según categoría (``movie``/``series``).

    Lanza ``ValueError`` con mensaje público si faltan datos.
    """
    cat = str(category or "").strip().lower()
    if cat == "movie":
        root_text = str(movies_folder or "").strip()
        if not root_text:
            raise ValueError("No hay carpeta de Películas configurada.")
        return Path(root_text).expanduser()
    if cat == "series":
        root_text = str(series_folder or "").strip()
        if not root_text:
            raise ValueError("No hay carpeta de Series configurada.")
        from core.downloads_service import sanitize_folder_name

        show_text = str(show or "").strip()
        if not show_text or not show_text.strip(" ."):
            raise ValueError("Indica el nombre de la serie.")
        safe_show = sanitize_folder_name(show_text)
        if not safe_show:
            raise ValueError("El nombre de la serie no es válido.")
        try:
            season_num = int(cast(Any, season))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("La temporada no es válida.") from exc
        if season_num < 1:
            raise ValueError("La temporada debe ser 1 o mayor.")
        return Path(root_text).expanduser() / safe_show / f"T{season_num}"
    raise ValueError("Categoría de destino no válida.")


__all__ = [
    "MoveDefaults",
    "format_episode_label",
    "infer_move_defaults",
    "list_existing_series",
    "resolve_move_destination",
]
