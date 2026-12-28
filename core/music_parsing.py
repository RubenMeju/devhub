"""Parseo de nombres de fichero musical: «Artista - Título»,
nº de pista y resolución de artista por tags/carpeta.

Extraído de ``core.music_manager`` (Fase 3) sin cambio de
comportamiento: ``core.music_manager`` re-exporta la API.
"""

from __future__ import annotations

import logging
import re as _re
from functools import lru_cache as _lru_cache
from pathlib import Path
from typing import Any
from core.music_text import (
    _YEAR_LEAD_RE, _artist_key, _clean_artist_name, _folder_artist_candidate, _is_generic_folder, _is_junk_artist_name, _norm_key, _strip_container_words,
)
from core.music_schema import is_int_no_bool

logger = logging.getLogger(__name__)
_TRACK_NO_RE = _re.compile(r"^\s*(\d{1,3})\s*[-._\s]+(.+)$")

def parse_music_filename(filename: str | Path) -> tuple[str, str, int | None]:
    """Devuelve (artist, title, year) desde el nombre de archivo.

    - Si el stem trae "Artista - Título", se divide PRIMERO en crudo
      (``parse_filename`` convierte " - " en espacio y lo perdería).
    - Cada parte se limpia con ``parse_filename`` (quita año/calidad).
    - Sin " - ", todo es título y artista="".
    """
    from core.media_manager import parse_filename

    raw = Path(str(filename)).stem.strip()
    # Nº de pista líder ("01 - Artista - Título"): fuera antes de dividir,
    # o contaría como primer segmento. El llamante del escaneo ya lo quita,
    # pero la función debe ser correcta en solitario.
    try:
        _lead_no, raw = parse_track_no(raw)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:parse_music_filename fallo ignorado: %r", exc)
    if " - " in raw:
        segments = [s.strip() for s in raw.split(" - ") if s.strip()]
        if len(segments) >= 3:
            # "Artista - Álbum - (NN -) Título" (y variantes con track nº
            # intermedio: "Artista - Álbum - 01 - Título"): artista es el
            # primer segmento y título el último sin su nº de pista.
            segments = [s for s in segments]
            while len(segments) > 2:
                _n, _rest = parse_track_no(segments[-1])
                if _n is not None:
                    segments[-1] = _rest
                    break
                # Si el penúltimo es un nº suelto, tampoco es el título.
                if _re.fullmatch(r"\d{1,3}", segments[-2]):
                    segments.pop(-2)
                    continue
                break
            artist_raw = segments[0]
            title_raw = segments[-1]
        else:
            artist_raw, title_raw = segments[0], segments[1] if len(segments) > 1 else ""
        artist_raw, title_raw = artist_raw.strip(), title_raw.strip()
        if artist_raw and title_raw:
            try:
                artist_clean, _ = parse_filename(artist_raw + ".mp3")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_parsing.py:parse_music_filename fallo ignorado: %r", exc)
                artist_clean = artist_raw
            try:
                title_clean, year = parse_filename(title_raw + ".mp3")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_parsing.py:parse_music_filename fallo ignorado: %r", exc)
                title_clean, year = title_raw, None
            # El año puede venir en la parte del artista ("Queen 1975 - ...").
            if year is None:
                try:
                    _, year = parse_filename(filename)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_parsing.py:parse_music_filename fallo ignorado: %r", exc)
                    year = None
            artist = (artist_clean or artist_raw).strip()
            title = (title_clean or title_raw).strip()
            if artist and title:
                return artist, title, year
    try:
        clean, year = parse_filename(filename)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:parse_music_filename fallo ignorado: %r", exc)
        clean, year = raw, None
    return "", (clean or "").strip() or raw, year


def music_display_title(item: dict[str, Any]) -> str:
    """Título visible: 'Artista – Título' o solo título."""
    try:
        artist = str(item.get("artist") or "").strip()
        title = str(item.get("title") or "").strip() or "Sin título"
        return f"{artist} – {title}" if artist else title
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:music_display_title fallo ignorado: %r", exc)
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
        logger.debug("core/music_parsing.py:parse_track_no fallo ignorado: %r", exc)
        return None, stem


def split_artist_album_title(stem: str) -> tuple[str, str, str]:
    """Divide ``Artista - Álbum - Título`` o ``Artista - Título``.

    Devuelve ``(artist, album, title)`` con ``album=""`` si solo hay dos
    partes. Sin separador, todo es título. Un segmento numérico de nº
    de pista antes del título ("Artista - Álbum - 01 - Tema") se
    descarta para que no se pegue al artista ni al álbum.
    """
    try:
        parts = [p.strip() for p in str(stem or "").split(" - ")]
        parts = [p for p in parts if p]
        while len(parts) >= 4 and _re.fullmatch(r"\d{1,3}", parts[-2]):
            parts.pop(-2)
        if len(parts) >= 3:
            title = parts[-1]
            _tn, title_clean = parse_track_no(title)
            if _tn is not None and title_clean:
                title = title_clean
            album = parts[-2]
            artist = " - ".join(parts[:-2])
            return artist, album, title
        if len(parts) == 2:
            return parts[0], "", parts[1]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:split_artist_album_title fallo ignorado: %r", exc)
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

    Memoizado vía ``_resolve_track_artist_cached`` (clave: los únicos
    campos leídos — stem, rel_dir, álbum y artista de tag): la
    biblioteca lo resolvía 2-4 veces por pista en cada construcción
    (voto de álbum + display_artist + raíz + sueltas) y en cada
    arranque desde la caché.
    """
    del root  # el cuerpo histórico solo usa rel_dir/path/tags
    try:
        stem = Path(str(track.get("path") or "")).stem
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:<módulo> fallo ignorado: %r", exc)
        stem = ""

    def _field(key: str) -> str:
        try:
            return str(track.get(key) or "")
        except Exception:  # noqa: BLE001 - campo ilegible = vacío
            return ""

    return _resolve_track_artist_cached(
        stem,
        _field("rel_dir"),
        _field("album").strip(),
        str(_field("album_artist") or _field("artist")).strip(),
    )


@_lru_cache(maxsize=8192)
def _resolve_track_artist_cached(
    stem: str,
    rel: str,
    album_tag: str,
    tag_artist: str,
) -> tuple[str, str]:
    """Cuerpo de ``resolve_track_artist`` con los campos ya extraídos."""
    try:
        _no, rest = parse_track_no(stem)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:<módulo> fallo ignorado: %r", exc)
        rest = stem
    # Carpetas ancestras primero (de la más profunda a la raíz):
    # hacen falta para detectar tags intercambiadas/basura antes de
    # fiarse del artista del tag. Con dos candidatos distintos
    # ("Discografia Pimpinela" > "Buena onda [00]") la profunda es el
    # álbum y la superior el artista; con uno solo, esa es ("Estopa").
    parts = list(Path(rel).parts) if rel else []
    found: list[tuple[str, str]] = []
    for part in reversed(parts):
        if _YEAR_LEAD_RE.match(part.strip()):
            continue  # álbum con año: no es artista
        fkey, fdisplay = _folder_artist_candidate(part)
        if fkey and all(fkey != k for k, _ in found):
            found.append((fkey, fdisplay))

    # Tags intercambiadas o basura de rip: el artista del tag no es
    # ninguna carpeta, pero el ÁLBUM del tag sí (entero o su primer
    # segmento "Artista - Álbum") coincide con una carpeta ancestro
    # que no es la más profunda. Casos reales: álbum de Fito con
    # artista="Los Sueños Locos"/álbum="Fito & Fitipaldis", y el rip
    # de Malu con artista="mione"/álbum="Malu - Vive". Exige ≥2
    # candidatas para no pisar artistas diversos en carpetas de género.
    try:
        if album_tag and len(found) >= 2:
            cand_keys = {k for k, _ in found}
            deepest_key = found[0][0]
            probes = [
                _artist_key(album_tag),
                _artist_key(album_tag.split(" - ", 1)[0]),
            ]
            for probe in probes:
                if probe and probe in cand_keys and probe != deepest_key:
                    for cand_key, cand_disp in found:
                        if cand_key == probe:
                            return cand_key, cand_disp
    except Exception as exc:  # noqa: BLE001 - nunca lanza: seguir con el tag
        logger.debug("core/music_parsing.py:resolve_track_artist fallo ignorado: %r", exc)

    # 1-2. Artista ya resuelto al escanear (tag manda; si no, parse del
    # nombre) tiene prioridad sobre re-dividir el stem en crudo: con
    # >=4 segmentos ("Artista - Álbum - 01 - Tema") la división ingenua
    # pegaba el álbum al nombre del artista.
    parsed = _clean_artist_name(tag_artist)
    if parsed and not _is_junk_artist_name(parsed):
        key = _artist_key(parsed)
        if key and len(key) >= 3:
            return key, parsed
    artist, _album, _title = split_artist_album_title(rest)
    if artist.strip():
        try:
            from core.media_manager import parse_filename

            clean, _ = parse_filename(artist.strip() + ".mp3")
            display = (clean or artist).strip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_parsing.py:<módulo> fallo ignorado: %r", exc)
            display = artist.strip()
        display = _clean_artist_name(display)
        key = _artist_key(display)
        if key and len(key) >= 3 and not _is_junk_artist_name(display):
            return key, display
    # 3. Ancestras (ya calculadas arriba).
    if len(found) >= 2:
        return found[-1]
    if len(found) == 1:
        # Carpeta "Artista Álbum" sin separador bajo un contenedor genérico
        # ("Cantantes/David Civera Perdoname/08-David Civera-Eres Unica"):
        # si el stem empieza por un prefijo de la carpeta seguido de
        # separador, ese prefijo es el artista y el resto, el álbum.
        try:
            _ckey, cdisp = found[0]
            cand_words = _re.findall(r"[\wÀ-ÿ]+", cdisp.lower())
            rest_words = _re.findall(r"[\wÀ-ÿ]+", str(rest or "").lower())
            if len(cand_words) >= 2 and len(rest_words) > 1:
                disp_words = cdisp.split()
                # Prefijo de >=2 palabras ("David Civera" en "David
                # Civera Perdoname"): con 1 sola palabra casi cualquier
                # título que empiece igual daría un artista falso.
                for k in range(min(len(cand_words) - 1, len(disp_words)), 1, -1):
                    if rest_words[:k] == cand_words[:k] and len(rest_words) > k:
                        disp = " ".join(disp_words[:k]).strip(" -–—·")
                        key = _artist_key(disp)
                        if key and len(key) >= 3:
                            return key, disp
                # Excepción: carpeta de 2 palabras y stem con guion
                # directo tras la primera ("Estopa Grande" +
                # "Estopa-Cancion.mp3" -> "Estopa").
                if len(cand_words) == 2 and rest_words[:1] == cand_words[:1]:
                    if _re.match(r"^\s*\S+\s*[-–—]", str(rest or "")):
                        disp = disp_words[0].strip(" -–—·") if disp_words else ""
                        key = _artist_key(disp)
                        if key and len(key) >= 3:
                            return key, disp
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_parsing.py:resolve_track_artist fallo ignorado: %r", exc)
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


def _own_artist(track: dict[str, Any]) -> tuple[str, str]:
    """Artista propio de la pista (tag o nombre), sin mirar carpetas.

    Es la fuente para detectar colecciones diversas y para reagrupar
    por álbum de tags: una carpeta "Dance" con 30 artistas propios
    distintos es una colección, no un cantante.
    """
    try:
        raw = _clean_artist_name(
            str(track.get("album_artist") or track.get("artist") or "").strip()
        )
        if raw:
            key = _artist_key(raw)
            if key and len(key) >= 3 and not _is_junk_artist_name(raw):
                return key, raw
        # Nombre de archivo "Artista - ..." sin tag ya parseado a artist.
        stem = Path(str(track.get("path") or "")).stem
        _no, rest = parse_track_no(stem)
        artist, _alb, _title = split_artist_album_title(rest)
        artist = _clean_artist_name(artist.strip())
        if artist:
            key = _artist_key(artist)
            if key and len(key) >= 3 and not _is_junk_artist_name(artist):
                return key, artist
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_parsing.py:_own_artist fallo ignorado: %r", exc)
    return "", ""


def _merged_track_order(item: dict[str, Any]) -> tuple:
    """Orden dentro de un álbum fusionado: disco, nº de pista, título."""
    try:
        disc = item.get("disc_no")
        disc_n = int(disc) if is_int_no_bool(disc) else 1
    except Exception:  # noqa: BLE001 - defensivo, orden estable igualmente
        disc_n = 1
    try:
        no = item.get("track_no")
        has_no = 0 if (no is not None and int(no) > 0) else 1
        num = int(no) if no is not None else 10**6
    except (TypeError, ValueError):
        has_no, num = 1, 10**6
    return (disc_n, has_no, num, str(item.get("title") or "").lower(), str(item.get("path") or ""))
