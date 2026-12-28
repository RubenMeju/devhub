"""Lector de etiquetas musicales (ID3/Vorbis/MP4/ASF) sin dependencia dura.

Usa ``mutagen`` si está instalado (requirements.txt lo fija para las
distribuciones); si no, devuelve siempre un dict vacío y el escáner
sigue con el comportamiento histórico (nombre de archivo + carpeta).
La biblioteca real del usuario es una mezcla: ~70 % de los ficheros
traen artista/álbum en tags y solo ~11 % portada embebida, así que
las tags mandan cuando existen y el resto cae a las heurísticas.

Extracción de portada embebida: escribe los bytes en una caché por
contenido (``<sha1>.jpg|png``) bajo el directorio indicado por el
llamante (``DATA_DIR/music_covers`` en producción, tmp en tests).
Nunca lanza: cualquier error equivale a "sin tags".
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Any

from core.atomic_write import atomic_write_bytes
from core.http_body import image_signature_ok

logger = logging.getLogger(__name__)

# Una portada embebida legítima rara vez pasa de unos pocos MB; por
# encima se trata como basura/corrupción y no se cachea.
_MAX_EMBEDDED_COVER_BYTES = 16 * 1024 * 1024

try:  # dependencia opcional en runtime: el escaneo no debe romperse sin ella
    from mutagen import File as _MutagenFile
except Exception:  # noqa: BLE001 - sin mutagen se degrada al modo histórico
    _MutagenFile = None  # type: ignore[assignment]


def has_mutagen() -> bool:
    return _MutagenFile is not None


_EMPTY: dict[str, Any] = {
    "artist": "",
    "album_artist": "",
    "album": "",
    "title": "",
    "year": None,
    "track_no": None,
    "disc_no": None,
    "genre": "",
    "duration_ms": None,
    "cover_path": None,
    "has_tags": False,
}

_YEAR_RE = re.compile(r"(19|20)\d{2}")
_NUM_RE = re.compile(r"\s*(\d{1,3})")

# Clave normalizada (sin separadores) -> campo. Cubre ID3, Vorbis/FLAC,
# MP4 (©art…) ya sin el símbolo, y ASF (WM/…).
_ALIASES: dict[str, str] = {
    "artist": "artist",
    "©art": "artist",
    "tpe1": "artist",
    "author": "artist",
    "composers": "artist",
    "albumartist": "album_artist",
    "albumArtist": "album_artist",
    "tpe2": "album_artist",
    "aart": "album_artist",
    "wm/albumartist": "album_artist",
    "album": "album",
    "talb": "album",
    "©alb": "album",
    "wm/albumtitle": "album",
    "title": "title",
    "tit2": "title",
    "©nam": "title",
    "wm/title": "title",
    "date": "year",
    "year": "year",
    "tdrc": "year",
    "tyer": "year",
    "©day": "year",
    "wm/year": "year",
    "originalyear": "year",
    "genre": "genre",
    "tcon": "genre",
    "©gen": "genre",
    "wm/genre": "genre",
    "tracknumber": "track_no",
    "track": "track_no",
    "trck": "track_no",
    "trkn": "track_no",
    "wm/tracknumber": "track_no",
    "discnumber": "disc_no",
    "disc": "disc_no",
    "tpos": "disc_no",
    "disk": "disc_no",
    "wm/discnumber": "disc_no",
}


def _first_text(value: Any) -> str:
    """Primer texto legible de un valor de tag (frame, lista o str)."""
    try:
        if value is None:
            return ""
        # Frames de texto de mutagen: str(frame) ya es el texto.
        if isinstance(value, (list, tuple)):
            for item in value:
                text = _first_text(item)
                if text:
                    return text
            return ""
        # MP4 trkn/disk/covr llegan como tuplas/objetos: solo texto aquí.
        text = str(value).strip().strip("\x00").strip()
        return text
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:_first_text fallo ignorado: %r", exc)
        return ""


def _parse_year(value: Any) -> int | None:
    try:
        m = _YEAR_RE.search(_first_text(value))
        return int(m.group(0)) if m else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:_parse_year fallo ignorado: %r", exc)
        return None


def _parse_num(value: Any) -> int | None:
    """'3/12' -> 3; tupla MP4 (3, 12) -> 3; frame TRCK -> 3."""
    try:
        if value is None:
            return None
        if isinstance(value, (list, tuple)) and value:
            return _parse_num(value[0])
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
        m = _NUM_RE.match(_first_text(value))
        return int(m.group(1)) if m else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:_parse_num fallo ignorado: %r", exc)
        return None


def _cover_bytes(audio: Any) -> tuple[bytes, str] | None:
    """Primeras bytes de portada embebida (APIC/covr/picture/WM/Picture)."""
    try:
        tags = getattr(audio, "tags", None)
        if tags is None and hasattr(audio, "keys"):
            tags = audio
        if tags is None:
            return None
        # ID3: frames APIC (tags.getall) o claves 'APIC:...'.
        getall = getattr(tags, "getall", None)
        if callable(getall):
            try:
                frames = list(getall("APIC") or [])
            except Exception:  # noqa: BLE001 - seguir con el resto de fuentes
                frames = []
            for frame in frames:
                data = getattr(frame, "data", None)
                if data:
                    mime = str(getattr(frame, "mime", "") or "")
                    return bytes(data), mime
        # FLAC/Vorbis: audio.pictures (Picture) o metadata_block_picture.
        try:
            pictures = list(getattr(audio, "pictures", None) or [])
        except Exception:  # noqa: BLE001
            pictures = []
        for pic in pictures:
            data = getattr(pic, "data", None)
            if data:
                return bytes(data), str(getattr(pic, "mime", "") or "")
        # MP4 covr / ASF WM/Picture / genéricas: recorrer claves.
        try:
            keys = list(tags.keys())
        except Exception:  # noqa: BLE001
            keys = []
        for key in keys:
            k = str(key).lower()
            if "covr" not in k and "picture" not in k and "apic" not in k:
                continue
            try:
                vals = tags[key]
            except Exception as exc:  # noqa: BLE001 - clave ilegible: saltar
                logger.debug("core/music_tags.py: clave %r ignorada: %r", key, exc)
                continue
            if not isinstance(vals, (list, tuple)):
                vals = [vals]
            for val in vals:
                data = getattr(val, "data", None)
                if data is None:
                    nested = getattr(val, "value", None)  # ASF: frame.value
                    data = getattr(nested, "data", None) if nested is not None else None
                if data:
                    return bytes(data), str(getattr(val, "mime", "") or "")
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:_cover_bytes fallo ignorado: %r", exc)
        return None


def _store_cover(data: bytes, mime: str, cache_dir: Path) -> str | None:
    try:
        if len(data) > _MAX_EMBEDDED_COVER_BYTES or not image_signature_ok(data):
            return None
        ext = ".png" if "png" in mime.lower() else ".jpg"
        name = hashlib.sha1(data).hexdigest()[:20] + ext  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad
        dest = cache_dir / name
        # Escritura atómica canónica: un corte a mitad nunca deja un
        # destino truncado que luego se daría por bueno (existencia).
        if not dest.exists():
            atomic_write_bytes(dest, bytes(data))
        return str(dest)
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:_store_cover fallo ignorado: %r", exc)
        return None


def prune_orphan_covers(
    cache_dir: str | Path,
    keep_paths: Any,
    *,
    name_prefix: str = "",
    min_age_seconds: float = 7 * 24 * 3600,
    now: float | None = None,
) -> int:
    """Borra ficheros de caché no referenciados y viejos. Devuelve el nº borrado.

    Conservador a propósito: un fichero solo se borra si (a) no está
    en ``keep_paths`` (por ruta o por nombre), (b) casa con
    ``name_prefix`` ("" = todos) y (c) su edad supera
    ``min_age_seconds`` (7 días por defecto): las portadas recién
    extraídas/descargadas nunca se tocan aunque aún no estén en la
    biblioteca en memoria. Sin lanzamientos: por fichero se ignora y
    se sigue.
    """
    try:
        root = Path(cache_dir)
        if not root.is_dir():
            return 0
        keep_abs: set[str] = set()
        keep_names: set[str] = set()
        for kept in keep_paths or []:
            if kept:
                keep_abs.add(str(kept))
                keep_names.add(Path(str(kept)).name)
        cutoff = float(now if now is not None else time.time()) - float(
            min_age_seconds)
        removed = 0
        for entry in root.iterdir():
            try:
                if not entry.is_file():
                    continue
                if name_prefix and not entry.name.startswith(name_prefix):
                    continue
                if str(entry) in keep_abs or entry.name in keep_names:
                    continue
                if entry.stat().st_mtime > cutoff:
                    continue
                entry.unlink()
                removed += 1
            except Exception as exc:  # noqa: BLE001 - por fichero, nunca lanza
                logger.debug(
                    "core/music_tags.py:prune_orphan_covers fallo ignorado: %r",
                    exc)
                continue
        return removed
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:prune_orphan_covers fallo ignorado: %r", exc)
        return 0


def read_music_tags(path: str | Path, *, cover_cache_dir: Path | None = None) -> dict[str, Any]:
    """Lee las tags de un fichero de audio. Dict vacío-de-campos si no hay.

    Devuelve siempre las claves de ``_EMPTY``. ``has_tags`` es True si
    mutagen leyó algo útil (al menos un campo). Sin mutagen o ante un
    fichero ilegible devuelve la copia vacía (modo histórico).
    """
    result = dict(_EMPTY)
    if _MutagenFile is None:
        return result
    try:
        try:
            audio = _MutagenFile(str(path))
        except Exception as exc:  # noqa: BLE001 - MP3 sin frames: probar solo ID3
            # Debug (no warning): fichero truncado/mínimo es habitual;
            # el respaldo ID3 de abajo decide. Al menos queda rastro.
            logger.debug("core/music_tags.py:MutagenFile fallo ignorado: %r", exc)
            audio = None
        if audio is None:
            # Respaldo: cabecera ID3 legible aunque el audio no lo sea
            # (ficheros truncados o mínimos). Sin duración conocida.
            try:
                from mutagen.id3 import ID3 as _ID3

                audio = _ID3(str(path))
            except Exception as exc:  # noqa: BLE001 - sin tags legibles
                logger.debug("core/music_tags.py:ID3 directo fallo ignorado: %r", exc)
                return result
        # Duración (ms) desde la cabecera de audio, independiente de tags.
        try:
            length = float(getattr(getattr(audio, "info", None), "length", 0) or 0)
            if length > 0:
                result["duration_ms"] = int(round(length * 1000))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("core/music_tags.py:duration fallo ignorado: %r", exc)
        tags = getattr(audio, "tags", None)
        if tags is None and hasattr(audio, "keys"):
            tags = audio  # ID3 directo: el propio objeto es el dict de frames
        if tags is not None:
            try:
                keys = list(tags.keys())
            except Exception:  # noqa: BLE001
                keys = []
            for key in keys:
                field = _ALIASES.get(str(key))
                if field is None:
                    field = _ALIASES.get(str(key).lower())
                if field is None or result.get(field) not in (None, ""):
                    continue  # primer valor gana; ya rellenado -> saltar
                try:
                    raw = tags[key]
                except Exception as exc:  # noqa: BLE001 - clave ilegible: saltar
                    logger.debug("core/music_tags.py: clave %r ignorada: %r", key, exc)
                    continue
                if field == "year":
                    result["year"] = _parse_year(raw)
                elif field in ("track_no", "disc_no"):
                    result[field] = _parse_num(raw)
                else:
                    text = _first_text(raw)
                    # '10/15' en genre etc. no aplica; recortar ruido típico.
                    result[field] = text.split("\x00")[0].strip()
            # Portada embebida (solo si el llamante quiere caché en disco).
            if cover_cache_dir is not None:
                found = _cover_bytes(audio)
                if found:
                    data, mime = found
                    result["cover_path"] = _store_cover(data, mime, Path(cover_cache_dir))
        result["has_tags"] = any(
            result.get(k) not in (None, "")
            for k in ("artist", "album_artist", "album", "title", "year", "track_no", "genre")
        )
        return result
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_tags.py:read_music_tags fallo ignorado: %r", exc)
        return dict(_EMPTY)
