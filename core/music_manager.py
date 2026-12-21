"""Biblioteca musical local para la sección Ocio.

MVP simple (sin dependencias nuevas):
- Escanea una carpeta elegida por el usuario buscando archivos de audio.
- Título limpio reutilizando ``core.media_manager.parse_filename``.
- Híbrido simple: si el nombre es "Artista - Título", se separan;
  si no, todo es título y el artista queda vacío.
- Reutiliza el historial de ``MediaManager`` (kind="music") para
  continuar escuchando / "Últimos Vistos" sin cambiar esquemas.

Sin tags ID3/Vorbis en esta fase (evita añadir mutagen). Si en el
futuro se quiere, este módulo es el punto de extensión.
"""

from __future__ import annotations

import logging

import hashlib
import os
import re as _re
import unicodedata as _unicodedata
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)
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

_TRACK_NO_RE = _re.compile(r"^\s*(\d{1,3})\s*[-._\s]+(.+)$")

# Carpetas contenedor que nunca son un artista (se saltan al subir).
_GENERIC_FOLDERS = frozenset({
    "discografia", "discografias", "discography", "discographies",
    "cantantes", "cantante", "singers", "singer",
    "musica", "music", "musik",
    "varios", "variosartistas", "varios_artistas", "various", "variousartists",
    "recopilatorio", "recopilatorios", "recopilacion", "compilacion",
    "exitos", "hits", "greatesthits", "lo mejor", "lomejor",
    "nuevas", "nuevos", "nuevo", "nueva", "singles", "single",
    "mix", "mixes", "mezclas", "sueltas", "sueltos", "otros", "otras",
    "resto", "temp", "tmp", "album", "albums", "coleccion", "collection",
    "desconocido", "unknown",
})

_GENERIC_FOLDER_RE = _re.compile(
    r"^(cd|disc[oa]?|dvd|vol(?:umen)?|part|parte|temporada|season)\s*\d*$",
    _re.IGNORECASE,
)

_YEAR_LEAD_RE = _re.compile(r"^\s*(?:19|20)\d{2}\b")


def _norm_key(text: str) -> str:
    """Clave de agrupado: minúsculas, sin tildes, solo alfanumérico."""
    try:
        folded = _unicodedata.normalize("NFKD", str(text or ""))
        ascii_txt = "".join(c for c in folded if not _unicodedata.combining(c))
        return _re.sub(r"[^a-z0-9]+", "", ascii_txt.lower())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_norm_key fallo ignorado: %r", exc)
        return ""


def _strip_container_words(name: str) -> str:
    """Quita 'Discografía', años y corchetes de un nombre de carpeta."""
    try:
        text = str(name or "")
        text = _re.sub(r"\[.*?\]", " ", text)
        text = _re.sub(r"\(.*?\)", " ", text)
        text = _re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", text)
        text = _re.sub(r"(?i)\b(discograf[ií]as?|discography|discograf?a)\b\.?", " ", text)
        text = _re.sub(r"[._\-]+", " ", text)
        return _re.sub(r"\s+", " ", text).strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_strip_container_words fallo ignorado: %r", exc)
        return str(name or "")


def _is_generic_folder(name: str) -> bool:
    try:
        if not str(name or "").strip():
            return True
        if _GENERIC_FOLDER_RE.match(str(name).strip()):
            return True
        if _YEAR_LEAD_RE.match(str(name).strip()):
            return False  # año inicial => álbum, no genérico (se salta igual)
        return _norm_key(name) in _GENERIC_FOLDERS
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_is_generic_folder fallo ignorado: %r", exc)
        return False


def _folder_artist_candidate(folder_name: str) -> tuple[str, str]:
    """Devuelve (key, display) si la carpeta nombra un artista, o ("","").

    - "David Bisbal - Todo Por Ustedes" -> ("davidbisbal", "David Bisbal")
    - "Discografia Pimpinela" -> ("pimpinela", "Pimpinela")
    - "camela" -> ("camela", "camela")
    - "1994 - LAGRIMAS DE AMOR" -> ("","") (año inicial = álbum)
    - "Buena onda [00]", "Nuevas", "Cd 1" -> ("","")
    """
    try:
        name = str(folder_name or "").strip()
        if not name:
            return "", ""
        if _GENERIC_FOLDER_RE.match(name):
            return "", ""
        if _YEAR_LEAD_RE.match(name):
            return "", ""
        # "Artista - Resto" (álbum o colección con nombre de artista).
        if " - " in name:
            first = name.split(" - ", 1)[0].strip()
            first = _strip_container_words(first)
            key = _norm_key(first)
            if key and key not in _GENERIC_FOLDERS and len(key) >= 3:
                return key, first
            return "", ""
        cleaned = _strip_container_words(name)
        key = _norm_key(cleaned)
        if not key or key in _GENERIC_FOLDERS or len(key) < 3:
            return "", ""
        # "Discografia Pimpinela" ya quedó en "Pimpinela" tras limpiar.
        return key, cleaned
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_folder_artist_candidate fallo ignorado: %r", exc)
        return "", ""


def parse_music_filename(filename: str | Path) -> tuple[str, str, int | None]:
    """Devuelve (artist, title, year) desde el nombre de archivo.

    - Si el stem trae "Artista - Título", se divide PRIMERO en crudo
      (``parse_filename`` convierte " - " en espacio y lo perdería).
    - Cada parte se limpia con ``parse_filename`` (quita año/calidad).
    - Sin " - ", todo es título y artista="".
    """
    from core.media_manager import parse_filename

    raw = Path(str(filename)).stem.strip()
    if " - " in raw:
        artist_raw, _, title_raw = raw.partition(" - ")
        artist_raw, title_raw = artist_raw.strip(), title_raw.strip()
        if artist_raw and title_raw:
            try:
                artist_clean, _ = parse_filename(artist_raw + ".mp3")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:parse_music_filename fallo ignorado: %r", exc)
                artist_clean = artist_raw
            try:
                title_clean, year = parse_filename(title_raw + ".mp3")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:parse_music_filename fallo ignorado: %r", exc)
                title_clean, year = title_raw, None
            # El año puede venir en la parte del artista ("Queen 1975 - ...").
            if year is None:
                try:
                    _, year = parse_filename(filename)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_manager.py:parse_music_filename fallo ignorado: %r", exc)
                    year = None
            artist = (artist_clean or artist_raw).strip()
            title = (title_clean or title_raw).strip()
            if artist and title:
                return artist, title, year
    try:
        clean, year = parse_filename(filename)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:parse_music_filename fallo ignorado: %r", exc)
        clean, year = raw, None
    return "", (clean or "").strip() or raw, year


def music_display_title(item: dict[str, Any]) -> str:
    """Título visible: 'Artista – Título' o solo título."""
    try:
        artist = str(item.get("artist") or "").strip()
        title = str(item.get("title") or "").strip() or "Sin título"
        return f"{artist} – {title}" if artist else title
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:music_display_title fallo ignorado: %r", exc)
        return "Sin título"


def parse_track_no(stem: str) -> tuple[int | None, str]:
    """Extrae nº de pista líder (``01-…``, ``03 …``) sin romper títulos.

    Devuelve ``(nº|None, resto)``. Solo dígitos iniciales seguidos de
    separador; años sueltos (``1998``) o títulos que empiezan por número
    sin separador (``2001``) no se tocan.
    """
    try:
        m = _TRACK_NO_RE.match(stem or "")
        if not m:
            return None, stem
        num = int(m.group(1))
        rest = (m.group(2) or "").strip()
        if not rest or not (0 < num < 1000):
            return None, stem
        return num, rest
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:parse_track_no fallo ignorado: %r", exc)
        return None, stem


def split_artist_album_title(stem: str) -> tuple[str, str, str]:
    """Divide ``Artista - Álbum - Título`` o ``Artista - Título``.

    Devuelve ``(artist, album, title)`` con ``album=""`` si solo hay dos
    partes. Sin separador, todo es título.
    """
    try:
        parts = [p.strip() for p in str(stem or "").split(" - ")]
        parts = [p for p in parts if p]
        if len(parts) >= 3:
            title = parts[-1]
            album = parts[-2]
            artist = " - ".join(parts[:-2])
            return artist, album, title
        if len(parts) == 2:
            return parts[0], "", parts[1]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:split_artist_album_title fallo ignorado: %r", exc)
    return "", "", str(stem or "")


def resolve_track_artist(
    track: dict[str, Any],
    root: str | Path | None = None,
) -> tuple[str, str]:
    """Resuelve (key, display) del cantante de una pista.

    Fuentes en orden:
    1. Nombre de archivo ``Artista - Álbum - Título`` (3 partes).
    2. ``artist`` ya parseado del archivo (``Artista - Título``).
    3. Carpetas ancestras: la más profunda que nombre un artista
       (se saltan álbumes con año inicial, CDs y contenedores
       genéricos como "Discografías" o "Cantantes").
    4. Primera carpeta bajo la raíz como colección (p. ej. "Bachata").
    """
    try:
        stem = Path(str(track.get("path") or "")).stem
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
        stem = ""
    try:
        _no, rest = parse_track_no(stem)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
        rest = stem
    artist, _album, _title = split_artist_album_title(rest)
    if artist.strip():
        try:
            from core.media_manager import parse_filename

            clean, _ = parse_filename(artist.strip() + ".mp3")
            display = (clean or artist).strip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
            display = artist.strip()
        key = _norm_key(display)
        if key and len(key) >= 3:
            return key, display
    parsed = str(track.get("artist") or "").strip()
    if parsed:
        key = _norm_key(parsed)
        if key and len(key) >= 3:
            return key, parsed
    # 3. Ancestras (de la más profunda a la raíz). Si la cadena contiene
    # dos candidatos distintos (p. ej. "Discografia Pimpinela" >
    # "Buena onda [00]"), la profunda es el álbum y la superior el
    # artista: gana la más cercana a la raíz. Con una sola candidata,
    # esa es el artista ("Estopa", "Melendi").
    rel = str(track.get("rel_dir") or "")
    parts = list(Path(rel).parts) if rel else []
    found: list[tuple[str, str]] = []
    for part in reversed(parts):
        if _YEAR_LEAD_RE.match(part.strip()):
            continue  # álbum con año: no es artista
        key, display = _folder_artist_candidate(part)
        if key and all(key != k for k, _ in found):
            found.append((key, display))
    if len(found) >= 2:
        return found[-1]
    if len(found) == 1:
        return found[0]
    # Los genéricos ("Discografías", "Cantantes"...) no puntúan: seguir.
    # 4. Colección: primera carpeta bajo la raíz.
    if parts:
        top = parts[0]
        if not _is_generic_folder(top) and not _YEAR_LEAD_RE.match(top.strip()):
            key = _norm_key(_strip_container_words(top))
            if key and len(key) >= 3:
                return key, _strip_container_words(top)
        # Si hasta el top es genérico, usarlo tal cual antes que "Varios".
        key = _norm_key(top)
        if key and len(key) >= 2:
            return key, top
    return "", ""


def build_music_library(
    tracks: list[dict[str, Any]],
    root_name: str = "",
) -> dict[str, Any]:
    """Agrupa por cantante: ``{artists, singles, albums}``.

    - ``artists``: 1 tarjeta por cantante con sus álbumes (grupos
      ``musicdir``) ordenados por año y sus sueltas. Incluye colecciones
      de género ("Bachata") como artista-colección.
    - ``singles``: pistas sin cantante resolvible fuera de todo álbum
      (normalmente la raíz). Suelen ser pocas.
    - ``albums``: todos los grupos ``musicdir`` (compatibilidad).
    """
    albums = build_music_groups(tracks, root_name=root_name)

    # Año del álbum = año más común de sus pistas.
    for album in albums:
        years: list[int] = []
        for t in (album.get("tracks") or []):
            try:
                y = t.get("year")
                if isinstance(y, int) and not isinstance(y, bool) and 1900 <= y <= 2100:
                    years.append(y)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                continue
        album["album_year"] = max(set(years), key=years.count) if years else None

    # Clave de cantante por álbum (voto mayoritario de sus pistas).
    for album in albums:
        votes: dict[str, int] = {}
        display: dict[str, str] = {}
        for t in (album.get("tracks") or []):
            try:
                key, disp = resolve_track_artist(t)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                continue
            if key:
                votes[key] = votes.get(key, 0) + 1
                display.setdefault(key, disp)
        if votes:
            best = max(sorted(votes), key=lambda k: votes[k])
            album["artist_key"] = best
            album["artist"] = display.get(best, best)
        else:
            album["artist_key"] = ""
            album["artist"] = ""

    # Pistas sueltas de la raíz sin cantante -> "Varios".
    artists_map: dict[str, dict[str, Any]] = {}
    singles: list[dict[str, Any]] = []

    def _ensure(key: str, disp: str) -> dict[str, Any]:
        if key not in artists_map:
            artists_map[key] = {
                "id": f"musicartist:{key}",
                "kind": "musicartist",
                "title": disp or key,
                "artist_key": key,
                "artist": disp or key,
                "albums": [],
                "loose_tracks": [],
                "track_count": 0,
                "album_count": 0,
                "poster": None,
                "cover": None,
            }
        return artists_map[key]

    for album in albums:
        rel = str(album.get("rel_dir") or "")
        key = str(album.get("artist_key") or "")
        if not key:
            # Álbum huérfano: la carpeta manda (p. ej. "Estopa").
            try:
                leaf = Path(rel).name if rel else ""
                key, disp = _folder_artist_candidate(leaf)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                key, disp = "", ""
            if key:
                album["artist_key"] = key
                album["artist"] = disp
        if not key:
            # Sin cantante: si es la raíz, a sueltas; si no, artista=carpeta top.
            if not rel:
                for t in (album.get("tracks") or []):
                    singles.append(t)
                continue
            try:
                top = Path(rel).parts[0]
                key = _norm_key(_strip_container_words(top)) or _norm_key(top)
                disp = _strip_container_words(top) or top
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                key, disp = "", ""
            if key:
                album["artist_key"] = key
                album["artist"] = disp
            else:
                continue
        entry = _ensure(key, str(album.get("artist") or disp or key))
        if not rel:
            # Grupo raíz: sus pistas son sueltas del artista si lo tiene.
            for t in (album.get("tracks") or []):
                try:
                    tk, _ = resolve_track_artist(t)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                    tk = ""
                if tk == key:
                    entry["loose_tracks"].append(t)
                else:
                    singles.append(t)
            continue
        entry["albums"].append(album)

    # Pistas sueltas fuera de todo álbum (raíz sin grupo).
    grouped_paths = set()
    for album in albums:
        for t in (album.get("tracks") or []):
            try:
                grouped_paths.add(str(t.get("path") or ""))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                continue
    for t in (tracks or []):
        try:
            if str(t.get("path") or "") not in grouped_paths:
                singles.append(t)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
            continue

    # Sueltas sin cantante (raíz u huérfanas) -> tarjeta "Varios".
    if singles:
        varios = _ensure("varios", "Varios")
        varios["loose_tracks"].extend(singles)

    artists: list[dict[str, Any]] = []
    for key, entry in artists_map.items():
        entry["albums"].sort(
            key=lambda a: (
                0 if a.get("album_year") is not None else 1,
                int(a.get("album_year") or 9999),
                str(a.get("title") or "").lower(),
            )
        )
        flat: list[dict[str, Any]] = list(entry["loose_tracks"])
        for album in entry["albums"]:
            flat.extend(album.get("tracks") or [])
        entry["track_count"] = len(flat)
        entry["album_count"] = len(entry["albums"])
        n_alb = entry["album_count"]
        n_tr = entry["track_count"]
        if n_alb and n_tr:
            entry["subtitle"] = (
                f"🎤 {n_alb} {'álbum' if n_alb == 1 else 'álbumes'} · "
                f"🎵 {n_tr} {'canción' if n_tr == 1 else 'canciones'}"
            )
        elif n_alb:
            entry["subtitle"] = f"🎤 {n_alb} {'álbum' if n_alb == 1 else 'álbumes'}"
        else:
            entry["subtitle"] = f"🎵 {n_tr} {'canción' if n_tr == 1 else 'canciones'}"
        for album in entry["albums"]:
            cover = album.get("cover") or album.get("poster")
            if cover and not entry.get("cover"):
                entry["cover"] = cover
                entry["poster"] = cover
                break
        artists.append(entry)

    artists.sort(key=lambda a: str(a.get("title") or "").lower())
    return {"artists": artists, "singles": singles, "albums": albums}


def find_folder_cover(folder: Path) -> str | None:
    """Carátula del directorio (primera que exista) o ``None``."""
    try:
        wanted = {n.lower() for n in COVER_NAMES}
        try:
            for child in folder.iterdir():
                try:
                    if child.is_file() and child.name.lower() in wanted:
                        return str(child)
                except OSError:
                    continue
        except OSError:
            pass
        for name in COVER_NAMES:
            cand = folder / name
            try:
                if cand.is_file():
                    return str(cand)
            except OSError:
                continue
        # AlbumArt*Large.jpg de Windows Media (Estopa/Bachata lo traen).
        try:
            for cand in sorted(folder.glob("AlbumArt*Large.jpg")):
                if cand.is_file():
                    return str(cand)
            # Variante insensible a mayúsculas.
            try:
                for child in folder.iterdir():
                    low = child.name.lower()
                    if child.is_file() and low.startswith("albumart") and low.endswith("large.jpg"):
                        return str(child)
            except OSError:
                pass
        except OSError:
            pass
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:find_folder_cover fallo ignorado: %r", exc)
    return None


def _stable_id(path: Path) -> str:
    try:
        return hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:16]
    except OSError:
        return hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:16]


def _scan_public_name(root: Path) -> str:
    try:
        return root.name or str(root)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_scan_public_name fallo ignorado: %r", exc)
        return str(root)


class MusicManager:
    """Escáner síncrono de la carpeta musical (sin estado)."""

    def scan_folder(
        self,
        folder: str | Path,
        on_progress: Callable[[int, int], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> list[dict[str, Any]]:
        tracks: list[dict[str, Any]] = []
        root = Path(folder).expanduser()
        if not root.exists() or not root.is_dir():
            return []
        try:
            readable = os.access(str(root), os.R_OK | os.X_OK)
        except OSError:
            readable = False
        if not readable:
            return []

        history_by_path: dict[str, dict[str, Any]] = {}
        try:
            from core.media_manager import MediaManager

            for rec in MediaManager().get_history(limit=5000):
                if isinstance(rec, dict) and rec.get("path"):
                    history_by_path[str(rec.get("path"))] = rec
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)

        seen = 0
        for directory, _, files in os.walk(root):
            if is_cancelled is not None and is_cancelled():
                break
            for name in sorted(files):
                seen += 1
                if is_cancelled is not None and seen % 200 == 0 and is_cancelled():
                    break
                suffix = Path(name).suffix.lower()
                if suffix not in AUDIO_EXTENSIONS:
                    if on_progress is not None and seen % 200 == 0:
                        on_progress(seen, len(tracks))
                    continue
                if name.lower().endswith(PARTIAL_SUFFIXES):
                    continue
                audio_path = Path(directory) / name
                track_no, stem_for_parse = parse_track_no(Path(name).stem)
                try:
                    if track_no is not None:
                        artist, title, year = parse_music_filename(
                            audio_path.parent / (stem_for_parse + audio_path.suffix)
                        )
                    else:
                        artist, title, year = parse_music_filename(audio_path)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                    artist, title, year = "", audio_path.stem, None
                record = history_by_path.get(str(audio_path))
                try:
                    rel_dir = str(audio_path.parent.relative_to(root).as_posix())
                except ValueError:
                    rel_dir = ""
                if rel_dir == ".":
                    rel_dir = ""
                try:
                    depth = 0 if not rel_dir else len(Path(rel_dir).parts)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                    depth = 0
                item = {
                    "id": _stable_id(audio_path),
                    "path": str(audio_path),
                    "title": title or audio_path.stem,
                    "artist": artist,
                    "kind": "music",
                    "folder": audio_path.parent.name or _scan_public_name(root),
                    "rel_dir": rel_dir,
                    "depth": depth,
                    "track_no": track_no,
                    "poster": None,
                    "year": year,
                    "subtitle": artist,
                    "progress_ms": record.get("progress_ms") if record else None,
                    "duration_ms": record.get("duration_ms") if record else None,
                    "watched_at": record.get("watched_at") if record else None,
                }
                tracks.append(item)
                if on_progress is not None and seen % 50 == 0:
                    on_progress(seen, len(tracks))
        # Carátulas por carpeta (un stat por directorio, no por pista).
        try:
            cover_cache: dict[str, str | None] = {}
            for t in tracks:
                rel = str(t.get("rel_dir") or "")
                if rel in cover_cache:
                    t["cover"] = cover_cache[rel]
                    if cover_cache[rel] and not t.get("poster"):
                        t["poster"] = cover_cache[rel]
                    continue
                try:
                    folder = root / rel if rel else root
                    cover = find_folder_cover(folder)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                    cover = None
                cover_cache[rel] = cover
                t["cover"] = cover
                if cover and not t.get("poster"):
                    t["poster"] = cover
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
        tracks.sort(key=lambda t: (
            str(t.get("artist") or "").lower(),
            str(t.get("title") or "").lower(),
        ))
        return tracks


def _group_display_name(rel_dir: str, root_name: str = "") -> str:
    """Nombre visible de la carpeta: última parte o raíz."""
    try:
        if not rel_dir:
            return root_name or "Música"
        return Path(rel_dir).name or rel_dir
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_group_display_name fallo ignorado: %r", exc)
        return rel_dir or "Música"


def build_music_groups(
    tracks: list[dict[str, Any]],
    root_name: str = "",
) -> list[dict[str, Any]]:
    """Agrupa pistas planas en una tarjeta por carpeta exacta (``rel_dir``).

    1 tarjeta = 1 directorio real (incluida la raíz como grupo propio).
    Pistas ordenadas por ``track_no`` y luego título estable. Sin
    fusión por nombre: dos carpetas homónimas en rutas distintas son
    dos tarjetas.
    """
    by_dir: dict[str, list[dict[str, Any]]] = {}
    for t in tracks or []:
        if not isinstance(t, dict) or t.get("kind") != "music":
            continue
        rel = str(t.get("rel_dir") or "")
        if rel == ".":
            rel = ""
        by_dir.setdefault(rel, []).append(t)

    def _track_order(item: dict[str, Any]) -> tuple:
        no = item.get("track_no")
        try:
            has_no = 0 if (no is not None and int(no) > 0) else 1
            num = int(no) if no is not None else 10**6
        except (TypeError, ValueError):
            has_no, num = 1, 10**6
        return (
            has_no,
            num,
            str(item.get("title") or "").lower(),
            str(item.get("path") or ""),
        )

    groups: list[dict[str, Any]] = []
    for rel in sorted(by_dir, key=lambda r: (r != "", r.lower())):
        items = sorted(by_dir[rel], key=_track_order)
        if not items:
            continue
        cover = next((i.get("cover") for i in items if i.get("cover")), None)
        if cover is None:
            cover = next((i.get("poster") for i in items if i.get("poster")), None)
        count = len(items)
        groups.append(
            {
                "id": f"musicdir:{rel or '.'}",
                "kind": "musicdir",
                "title": _group_display_name(rel, root_name),
                "rel_dir": rel,
                "subtitle": f"🎵 {count} {'canción' if count == 1 else 'canciones'}",
                "track_count": count,
                "tracks": items,
                "poster": cover,
                "cover": cover,
            }
        )
    return groups


class MusicScanThread(QThread):
    """Escaneo musical en fondo (mismo patrón que MediaScanThread).

    Resultados en ``.results`` (lista), error en la señal como ``str|None``.
    """

    progress = Signal(int, int)  # files_seen, tracks_found
    scan_completed = Signal(object)  # error: str | None

    def __init__(self, folder: str | Path, parent=None):
        super().__init__(parent)
        self._folder = Path(folder).expanduser()
        self.results: list[dict[str, Any]] | None = None

    def run(self) -> None:  # noqa: D401 - Qt API
        try:
            tracks = MusicManager().scan_folder(
                self._folder,
                on_progress=lambda seen, found: self.progress.emit(seen, found),
                is_cancelled=self.isInterruptionRequested,
            )
        except Exception as exc:  # pragma: no cover - defensivo  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_manager.py:run fallo ignorado: %r", exc)
            self.results = []
            try:
                self.scan_completed.emit(f"Error al escanear música: {exc}")
            except RuntimeError:
                pass
            return
        if self.isInterruptionRequested():
            return
        self.results = tracks
        try:
            self.scan_completed.emit(None)
        except RuntimeError:
            pass
