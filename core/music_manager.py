"""Biblioteca musical local para la sección Ocio.

Dividido (Fase 3) en módulos por responsabilidad:

- ``core.music_consts``: extensiones, sufijos parciales, topes y taxonomía ``kind``.
- ``core.music_schema``: contrato de datos (TypedDicts + accesores únicos).
- ``core.music_text``: heurísticas de nombres/artistas/carpetas.
- ``core.music_parsing``: parseo de nombres de fichero.
- ``core.music_library``: agrupación de la biblioteca.
- ``core.music_playlists``: listas .m3u/.m3u8.
- ``core.music_scanner``: escaneo de carpeta + hilo Qt.

Este módulo RE-EXPORTA la API histórica completa: los imports
existentes en UI/tests no cambian y los mocks a
``core.music_manager.X`` siguen siendo efectivos.
"""

from __future__ import annotations

from core.music_consts import (
    ALL_KINDS,
    AUDIO_EXTENSIONS,
    COVER_NAMES,
    KIND_ALBUM,
    KIND_ARTIST,
    KIND_COLLECTION,
    KIND_PLAYLIST,
    KIND_TRACK,
    PARTIAL_SUFFIXES,
    _MAX_PLAYLIST_BYTES,
)
from core.music_schema import is_int_no_bool, item_cover, visible_artist
from core.music_text import (
    _ARTIST_ALIASES,
    _ARTIST_SUFFIX_RE,
    _DISC_SEGMENT_RE,
    _FEAT_RE,
    _GENERIC_FOLDERS,
    _GENERIC_FOLDER_RE,
    _JUNK_ARTIST_KEYS,
    _YEAR_LEAD_RE,
    _artist_key,
    _clean_album_display_name,
    _clean_artist_name,
    _folder_artist_candidate,
    _is_disc_segment,
    _is_generic_folder,
    _is_junk_artist_key,
    _is_junk_artist_name,
    _norm_key,
    _strip_container_words,
    _years_in_leaf,
)
from core.music_parsing import (
    _TRACK_NO_RE,
    _merged_track_order,
    _own_artist,
    _resolve_track_artist_cached,
    music_display_title,
    parse_music_filename,
    parse_track_no,
    resolve_track_artist,
    split_artist_album_title,
)
from core.music_library import (
    _COLLECTION_TOPS,
    _DISC_SUFFIX_RE,
    _collection_tops,
    _disc_merge_key,
    _group_display_name,
    _merge_disc_albums,
    _merge_duplicate_albums,
    _regroup_by_album_tag,
    build_music_groups,
    build_music_library,
)
from core.music_playlists import (
    _sanitize_playlist_name,
    delete_music_playlist,
    load_music_playlists,
    rename_music_playlist,
    save_music_playlist,
)
from core.music_scanner import (
    MusicBuildThread,
    MusicCacheLoadThread,
    MusicManager,
    MusicPersistThread,
    MusicPlaylistsThread,
    MusicScanThread,
    _scan_public_name,
    _stable_id,
    find_folder_cover,
)

__all__ = [
    "ALL_KINDS",
    "AUDIO_EXTENSIONS",
    "COVER_NAMES",
    "KIND_ALBUM",
    "KIND_ARTIST",
    "KIND_COLLECTION",
    "KIND_PLAYLIST",
    "KIND_TRACK",
    "MusicBuildThread",
    "MusicCacheLoadThread",
    "MusicManager",
    "MusicPersistThread",
    "MusicPlaylistsThread",
    "MusicScanThread",
    "PARTIAL_SUFFIXES",
    "is_int_no_bool",
    "item_cover",
    "visible_artist",
    "_ARTIST_ALIASES",
    "_ARTIST_SUFFIX_RE",
    "_COLLECTION_TOPS",
    "_DISC_SEGMENT_RE",
    "_DISC_SUFFIX_RE",
    "_FEAT_RE",
    "_GENERIC_FOLDERS",
    "_GENERIC_FOLDER_RE",
    "_JUNK_ARTIST_KEYS",
    "_MAX_PLAYLIST_BYTES",
    "_TRACK_NO_RE",
    "_YEAR_LEAD_RE",
    "_artist_key",
    "_clean_album_display_name",
    "_clean_artist_name",
    "_collection_tops",
    "_disc_merge_key",
    "_folder_artist_candidate",
    "_group_display_name",
    "_is_disc_segment",
    "_is_generic_folder",
    "_is_junk_artist_key",
    "_is_junk_artist_name",
    "_merge_disc_albums",
    "_merge_duplicate_albums",
    "_merged_track_order",
    "_norm_key",
    "_own_artist",
    "_regroup_by_album_tag",
    "_resolve_track_artist_cached",
    "_sanitize_playlist_name",
    "_scan_public_name",
    "_stable_id",
    "_strip_container_words",
    "_years_in_leaf",
    "build_music_groups",
    "build_music_library",
    "delete_music_playlist",
    "find_folder_cover",
    "load_music_playlists",
    "music_display_title",
    "parse_music_filename",
    "parse_track_no",
    "rename_music_playlist",
    "resolve_track_artist",
    "save_music_playlist",
    "split_artist_album_title",
]
