"""Contrato único de datos del subsistema de música (F0 refactor).

Antes, la forma de los items (pista, álbum, cantante) era un contrato
implícito repartido entre ``music_scanner`` (productor),
``music_library`` (enriquecedor), ``music_cache`` (persistidor sin
validar) y media_manager (proveedor del overlay de historial). Los
``TypedDict`` de aquí son documentales (los dicts siguen siendo
``dict[str, Any]`` en runtime); lo que SÍ es canónico son los
accesores: ``visible_artist`` (única cascada de artista),
``item_cover`` (única lectura cover/poster) y ``is_int_no_bool``
(único guard entero-sin-bool). Los ``kind`` viven en
``core.music_consts`` (constantes ``KIND_*``).
"""

from __future__ import annotations

from typing import Any, TypeGuard, TypedDict


class TrackItem(TypedDict, total=False):
    """Pista (``kind == KIND_TRACK``), producida por el escáner."""

    id: str
    path: str
    title: str
    artist: str
    album_artist: str
    album: str
    genre: str
    disc_no: int | None
    tags: bool
    kind: str
    folder: str
    rel_dir: str
    depth: int
    track_no: int | None
    poster: str | None
    cover: str | None
    year: int | None
    subtitle: str
    progress_ms: int | None
    duration_ms: int | None
    watched_at: str | None
    # Enriquecimiento posterior (music_library):
    display_artist: str


class AlbumCard(TypedDict, total=False):
    """Álbum/carpeta (``kind == KIND_ALBUM``)."""

    id: str
    kind: str
    title: str
    folder_year: int | None
    rel_dir: str
    subtitle: str
    track_count: int
    tracks: list[dict[str, Any]]
    poster: str | None
    cover: str | None
    # Fusiones (music_library):
    disc_dirs: list[str]
    dropped_paths: list[str]
    artist_key: str
    artist: str
    album_tag: str


class ArtistCard(TypedDict, total=False):
    """Cantante/colección (``kind == KIND_ARTIST``/``KIND_COLLECTION``).

    La playlist (``KIND_PLAYLIST``) comparte esta forma y añade
    ``source_path``.
    """

    id: str
    kind: str
    title: str
    artist_key: str
    artist: str
    albums: list[dict[str, Any]]
    loose_tracks: list[dict[str, Any]]
    track_count: int
    album_count: int
    duration_ms: int | None
    poster: str | None
    cover: str | None
    subtitle: str
    source_path: str


def is_int_no_bool(value: Any) -> TypeGuard[int]:
    """True si ``value`` es un ``int`` de verdad (no ``bool``).

    Sustituye al guard copiado en ~20 sitios del subsistema
    (``isinstance(x, int) and not isinstance(x, bool)``). TypeGuard
    para que mypy estreche igual que el ``isinstance`` original.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def visible_artist(item: dict[str, Any]) -> str:
    """Artista visible: tag > album_artist > display > subtítulo.

    Única cascada canónica (antes había tres variantes que divergían:
    ``ui.music_format``, el payload de reproducción y el scrobbler).
    Nunca lanza; devuelve ``""`` si no hay nada legible.
    """
    try:
        if not isinstance(item, dict):
            return ""
        return str(
            item.get("artist")
            or item.get("album_artist")
            or item.get("display_artist")
            or item.get("subtitle")
            or ""
        ).strip()
    except Exception:  # noqa: BLE001 - nunca lanza
        return ""


def item_cover(item: dict[str, Any]) -> str | None:
    """Portada del item: ``cover`` si existe, si no ``poster``.

    Nunca lanza; ``None`` si no hay ninguna legible.
    """
    try:
        if not isinstance(item, dict):
            return None
        return item.get("cover") or item.get("poster") or None
    except Exception:  # noqa: BLE001 - nunca lanza
        return None


# Clave con la que la página Música adjunta la lista visible filtrada
# («Canciones») al dict de la pista reproducida: la cola nace de esa
# vista. El controlador la retira al reproducir (nunca llega a la
# cola). Contrato explícito (antes: string mágico en dos sitios).
QUEUE_CONTEXT_KEY = "_queue_context"
