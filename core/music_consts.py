"""Constantes de la biblioteca musical (extensiones, sufijos, topes).

Extraído de ``core.music_manager`` (Fase 3) sin cambio de
comportamiento: ``core.music_manager`` re-exporta la API.

Es la ÚNICA fuente de verdad para extensiones de audio, sufijos
parciales, carátulas de carpeta y la taxonomía ``kind`` de los items
(antes cada capa comparaba contra strings mágicos propios). Ojo:
``core.media_manager.POSTER_NAMES`` es el conjunto análogo para
vídeo (poster/folder/cover); se solapa a propósito con
``COVER_NAMES`` pero no es intercambiable sin revisar el escáner de
cada subsistema.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
# Tope por playlist .m3u/.m3u8 al escanear: una lista legítima ocupa
# KB; por encima se ignora en vez de cargarse entera en memoria.
_MAX_PLAYLIST_BYTES = 16 * 1024 * 1024
AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".ogg", ".oga", ".m4a",
    ".aac", ".wav", ".opus", ".wma",
}

# Archivos a medio descargar: nunca entran en la biblioteca.
PARTIAL_SUFFIXES = (".part", ".tmp", ".!ut", ".bc!")

# Carátulas de carpeta (primera que exista en el directorio).
COVER_NAMES = (
    "folder.jpg", "folder.jpeg", "cover.jpg", "cover.jpeg",
    "front.jpg", "caratula_frontal.jpg",
)

# Taxonomía ``kind`` de los items de música (pista/álbum/cantante/
# colección/playlist). Única definición: antes los literales vivían
# dispersos en core y UI (music_library, music_page, ocio_music…).
KIND_TRACK = "music"
KIND_ALBUM = "musicdir"
KIND_ARTIST = "musicartist"
KIND_COLLECTION = "musiccollection"
KIND_PLAYLIST = "musicplaylist"

ALL_KINDS = frozenset({
    KIND_TRACK, KIND_ALBUM, KIND_ARTIST, KIND_COLLECTION, KIND_PLAYLIST,
})
