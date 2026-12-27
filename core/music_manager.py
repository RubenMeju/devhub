"""Biblioteca musical local para la sección Ocio.

MVP simple (sin dependencias nuevas):
- Escanea una carpeta elegida por el usuario buscando archivos de audio.
- Título limpio reutilizando ``core.media_manager.parse_filename``.
- Híbrido simple: si el nombre es "Artista - Título", se separan;
  si no, todo es título y el artista queda vacío.
- Reutiliza el historial de ``MediaManager`` (kind="music") para
  continuar escuchando / "Últimos Vistos" sin cambiar esquemas.

Las tags ID3/Vorbis/MP4/ASF se leen con ``core.music_tags``
(mutagen opcional, degradación total sin él): mandan sobre el nombre
de archivo, que manda sobre las carpetas. Sin tags, comportamiento
histórico intacto.
"""

from __future__ import annotations

import logging

import hashlib
import os
import re as _re
import unicodedata as _unicodedata
from functools import lru_cache as _lru_cache
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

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

# Segmento final de carpeta que solo indica el disco dentro del álbum
# ("CD 1", "cd2", "Disc 2", "Vol. 1") y nunca un álbum por sí mismo.
_DISC_SEGMENT_RE = _re.compile(
    r"^\s*(?:cd|disco?|dvd|vol(?:umen)?|\.?vol\.?)\s*\d{1,2}\s*$",
    _re.IGNORECASE,
)

# Raíces de catálogo que son colección/género y no un cantante, cuando
# no hay tags suficientes para deducirlo por diversidad de artistas.
_COLLECTION_TOPS = frozenset({
    "dance", "bachata", "reggaeton", "regueton", "technorumba",
    "techno rumba", "flamenco", "musikeo", "verano", "marzo",
})

_FEAT_RE = _re.compile(r"(?i)\b(?:feat\.?|ft\.?|featuring)\b.*$")


def _norm_key(text: str) -> str:
    """Clave de agrupado v2: minúsculas, sin tildes, solo alfanumérico.

    Unifica las variantes reales de la biblioteca: ``&`` y la palabra
    ``and`` equivalen a ``y`` ("Andy & Lucas" == "Andy y lucas",
    "Fito & Fitipaldis" == "Fito y Fitipaldis") y se recorta lo que
    sigue a un feat. ("X feat. Y" agrupa con X).
    """
    try:
        folded = _unicodedata.normalize("NFKD", str(text or ""))
        ascii_txt = "".join(c for c in folded if not _unicodedata.combining(c))
        low = ascii_txt.lower()
        # Recortar featuring antes de cualquier otra cosa.
        low = _FEAT_RE.split(low, maxsplit=1)[0] if "feat" in low or "ft" in low else low
        low = low.replace("&", " y ")
        low = _re.sub(r"\band\b", "y", low)
        return _re.sub(r"[^a-z0-9]+", "", low)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_norm_key fallo ignorado: %r", exc)
        return ""


def _clean_album_display_name(leaf: str, root_name: str = "") -> str:
    """Nombre visible de álbum: quita año inicial y basura de release.

    "1994 - LAGRIMAS DE AMOR" -> "LAGRIMAS DE AMOR";
    "Maria.Carrasco_Pequeno.Deseo.[2012][www.todotorrent.com]" ->
    "Maria Carrasco Pequeno Deseo". Sin año inicial se conserva tal cual.
    """
    try:
        text = str(leaf or "").strip()
        if not text:
            return root_name or "Música"
        text = _re.sub(r"\[.*?\]", " ", text)
        text = _re.sub(r"^\s*(?:19|20)\d{2}\s*[-–—.:]\s*", "", text)
        text = _re.sub(r"[._]+", " ", text)
        text = _re.sub(r"\s+", " ", text).strip(" -–—·")
        return text or str(leaf)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_clean_album_display_name fallo ignorado: %r", exc)
        return str(leaf or root_name or "Música")


# Artistas-basura frecuentes en tags de descarga: no crean cantante.
_JUNK_ARTIST_KEYS = frozenset({
    "unknown", "unknownartist", "artist", "varios", "variosartistas",
    "various", "variousartists", "interpretedesconocido", "desconocido",
    "artista desconocido", "sinartista",
})


def _is_junk_artist_key(key: str) -> bool:
    try:
        k = str(key or "")
        return k in _JUNK_ARTIST_KEYS or k.startswith("www")
    except Exception:  # noqa: BLE001 - defensivo
        return False


# Sufijos de descarga/disco en el nombre del artista que no forman
# parte de su identidad ("Camela - [EMG]", "Camela - Cd-2",
# "Thalia (2003)", "Camela en concierto").
_ARTIST_SUFFIX_RE = _re.compile(
    r"(?i)(?:\s*[-–—]\s*(?:emg|www\.\S+|\S+\.(?:com|es|net|org)\S*"
    r"|cd\s*-?\s*\d+|disc\s*\d+|vol(?:umen)?\.?\s*\d+)"
    r"|\s+(?:en\s+concierto|en\s+vivo|en\s+directo)"
    r"|\s*[-–—]\s*(?:en\s+concierto|en\s+vivo|en\s+directo|live)"
    r"|\s*\(\s*(?:19|20)\d{2}\s*\)"
    r"|\s+emg)\s*$"
)


def _clean_artist_name(raw: str) -> str:
    """Nombre de artista visible sin sufijos basura de descarga.

    "Camela - [EMG]" -> "Camela"; "Thalia (2003)" -> "Thalia";
    "Camela en concierto" -> "Camela"; "Kiko & Shara" intacto.
    """
    try:
        text = str(raw or "").strip()
        if not text:
            return ""
        text = _re.sub(r"\[[^\]]*\]", " ", text)
        previous = None
        while previous != text:
            previous = text
            text = _ARTIST_SUFFIX_RE.sub("", text).strip()
            text = text.strip(" -–—·")
        text = _re.sub(r"\s+", " ", text).strip(" -–—·")
        return text or str(raw or "").strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_clean_artist_name fallo ignorado: %r", exc)
        return str(raw or "").strip()


# Alias verificados sobre la biblioteca real (diagnóstico 2026-12):
# erratas de una letra en tags/carpetas que las reglas no alcanzan.
_ARTIST_ALIASES: dict[str, str] = {
    "pinpinela": "pimpinela",
}


def _artist_key(text: str) -> str:
    """Clave de identidad de cantante: limpia + normalizada + plegada.

    El plegado fonético mínimo (`sh→s`, `th→t`) unifica grafías
    reales de la biblioteca: "Kiko & Shara" == "KiKo Y SaRa",
    "Shakira" == "Sakira", "Thalia" == "Talia". No se pliegan
    `s/z` ni `b/v` para no fusionar artistas distintos (Sara≠Zara).
    """
    try:
        folded = _norm_key(_clean_artist_name(text))
        folded = folded.replace("sh", "s").replace("th", "t")
        return _ARTIST_ALIASES.get(folded, folded)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_artist_key fallo ignorado: %r", exc)
        return _norm_key(text)


def _is_junk_artist_name(raw: str) -> bool:
    """Nombres-basura de tags de descarga: "(FlowActivo.Com)", "www.…"."""
    try:
        text = str(raw or "").strip().lower()
        if not text:
            return True
        return (
            text.startswith("(")
            or text.startswith("www")
            or text.startswith("by ")
            or ".com" in text
            or "http" in text
            or _is_junk_artist_key(_norm_key(text))
        )
    except Exception:  # noqa: BLE001 - defensivo
        return False


def _years_in_leaf(rel_dir: str) -> set[int]:
    """Años (19xx/20xx) que aparecen en el nombre de la carpeta hoja."""
    try:
        leaf = Path(str(rel_dir or "")).name
        return {int(y) for y in _re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", leaf)}
    except Exception:  # noqa: BLE001 - defensivo: sin años legibles
        return set()


def _is_disc_segment(name: str) -> bool:
    try:
        return bool(_DISC_SEGMENT_RE.match(str(name or "").strip()))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_is_disc_segment fallo ignorado: %r", exc)
        return False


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
            first = _clean_artist_name(_strip_container_words(first))
            gkey = _norm_key(first)
            key = _artist_key(first)
            if key and gkey not in _GENERIC_FOLDERS and len(key) >= 3:
                return key, first
            return "", ""
        cleaned = _clean_artist_name(_strip_container_words(name))
        gkey = _norm_key(cleaned)
        key = _artist_key(cleaned)
        if not key or gkey in _GENERIC_FOLDERS or len(key) < 3:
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
    # Nº de pista líder ("01 - Artista - Título"): fuera antes de dividir,
    # o contaría como primer segmento. El llamante del escaneo ya lo quita,
    # pero la función debe ser correcta en solitario.
    try:
        _lead_no, raw = parse_track_no(raw)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:parse_music_filename fallo ignorado: %r", exc)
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
        logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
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
        logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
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
        logger.debug("core/music_manager.py:resolve_track_artist fallo ignorado: %r", exc)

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
            logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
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
            logger.debug("core/music_manager.py:resolve_track_artist fallo ignorado: %r", exc)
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
        logger.debug("core/music_manager.py:_own_artist fallo ignorado: %r", exc)
    return "", ""


def _merged_track_order(item: dict[str, Any]) -> tuple:
    """Orden dentro de un álbum fusionado: disco, nº de pista, título."""
    try:
        disc = item.get("disc_no")
        disc_n = int(disc) if isinstance(disc, int) and not isinstance(disc, bool) else 1
    except Exception:  # noqa: BLE001 - defensivo, orden estable igualmente
        disc_n = 1
    try:
        no = item.get("track_no")
        has_no = 0 if (no is not None and int(no) > 0) else 1
        num = int(no) if no is not None else 10**6
    except (TypeError, ValueError):
        has_no, num = 1, 10**6
    return (disc_n, has_no, num, str(item.get("title") or "").lower(), str(item.get("path") or ""))


_DISC_SUFFIX_RE = _re.compile(r"(?i)\s*(?:cd|disco?|dvd)\s*\d{1,2}\s*$")


def _disc_merge_key(rel_dir: str) -> tuple[str, int, str] | None:
    """(clave_grupo, nº disco, prefijo) si la carpeta es/sufijo de disco.

    "2003 - EN CONCIERTO/CD 1" -> (padre, 1, "2003 - EN CONCIERTO");
    "Dj Marta Vol1 Cd2" -> (padre, 2, "Dj Marta Vol1"). None si no aplica.
    """
    try:
        rel = str(rel_dir or "")
        if not rel:
            return None
        parts = list(Path(rel).parts)
        leaf = parts[-1]
        parent = "/".join(parts[:-1])
        if _is_disc_segment(leaf):
            m = _re.search(r"\d+", leaf)
            return (parent, int(m.group(0)) if m else 1, Path(parent).name if parent else leaf)
        m = _DISC_SUFFIX_RE.search(leaf)
        if m:
            prefix = leaf[: m.start()].strip(" -–—·")
            if prefix:
                num_m = _re.search(r"\d+\s*$", leaf)
                return (parent, int(num_m.group(0)) if num_m else 1, prefix)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_disc_merge_key fallo ignorado: %r", exc)
    return None


def _merge_disc_albums(albums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fusiona álbumes que solo difieren en el disco (CD1/CD2…).

    Un álbum con sufijo de disco en solitario se renombra sin el sufijo
    ("DJ Marta Vol. 2 CD1" -> "DJ Marta Vol. 2") pero no se fusiona.
    """
    try:
        groups: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        singles: list[dict[str, Any]] = []
        for album in albums:
            info = _disc_merge_key(str(album.get("rel_dir") or ""))
            if info is None:
                singles.append(album)
                continue
            parent, _disc_n, prefix = info
            gkey = parent + "|" + _norm_key(prefix)
            if gkey not in groups:
                groups[gkey] = []
                order.append(gkey)
            groups[gkey].append(album)
        out: list[dict[str, Any]] = list(singles)
        for gkey in order:
            members = groups[gkey]
            if len(members) == 1:
                album = members[0]
                info = _disc_merge_key(str(album.get("rel_dir") or ""))
                if info and info[2]:
                    album = dict(album)
                    album["title"] = _clean_album_display_name(info[2])
                out.append(album)
                continue
            tracks_merged: list[dict[str, Any]] = []
            for member in members:
                # Nº de disco desde la carpeta ("CD 2" -> 2) cuando la
                # pista no trae disc de tags: sin esto, el nº de pista
                # (que se reinicia en cada disco) intercala CD1/CD2.
                _info = _disc_merge_key(str(member.get("rel_dir") or ""))
                disc_n = _info[1] if _info else None
                for t in (member.get("tracks") or []):
                    track = dict(t)
                    if disc_n and not (
                        isinstance(track.get("disc_no"), int)
                        and not isinstance(track.get("disc_no"), bool)
                        and int(track.get("disc_no") or 0) > 0
                    ):
                        track["disc_no"] = disc_n
                    tracks_merged.append(track)
            tracks_merged.sort(key=_merged_track_order)
            first = dict(members[0])
            parent, _n, prefix = _disc_merge_key(str(first.get("rel_dir") or "")) or ("", 1, "")
            first["tracks"] = tracks_merged
            first["track_count"] = len(tracks_merged)
            first["rel_dir"] = parent
            first["disc_dirs"] = [str(m.get("rel_dir") or "") for m in members]
            first["title"] = _clean_album_display_name(prefix or str(first.get("title") or ""))
            first["subtitle"] = (
                f"🎵 {len(tracks_merged)} {'canción' if len(tracks_merged) == 1 else 'canciones'}"
            )
            cover = next((t.get("cover") for t in tracks_merged if t.get("cover")), None)
            if cover:
                first["cover"] = cover
                first["poster"] = cover
            out.append(first)
        out.sort(key=lambda a: (str(a.get("rel_dir") or "") != "", str(a.get("rel_dir") or "").lower()))
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_merge_disc_albums fallo ignorado: %r", exc)
        return albums


def _regroup_by_album_tag(albums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fusiona por (artista propio, álbum de tags) entre carpetas.

    Solo fusiona cuando el mismo álbum-tag aparece en >=2 carpetas
    distintas (p. ej. el mismo disco descargado dos veces o partido
    en subcarpetas). Si todo está en una carpeta, no toca nada: el
    álbum por carpeta ya coincide con el de tags.
    """
    try:
        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for album in albums:
            rel = str(album.get("rel_dir") or "")
            for t in (album.get("tracks") or []):
                tag = str(t.get("album") or "").strip()
                if not tag:
                    continue
                akey, adisp = _own_artist(t)
                if not akey:
                    akey, adisp = resolve_track_artist(t)
                bkey = (akey or "", _norm_key(tag))
                if not bkey[1]:
                    continue
                bucket = buckets.setdefault(bkey, {
                    "tracks": [], "rels": set(), "tag": tag, "artist": adisp,
                })
                bucket["tracks"].append(t)
                bucket["rels"].add(rel)
                bucket["tag"] = tag
        def _bucket_years_ok(bucket: dict[str, Any]) -> bool:
            years: set[int] = set()
            for rel_name in bucket["rels"]:
                years |= _years_in_leaf(str(rel_name))
            return len(years) <= 1

        multi = {
            k: v for k, v in buckets.items()
            if len(v["rels"]) >= 2 and _bucket_years_ok(v)
        }
        if not multi:
            return albums
        taken: set[str] = set()
        for bucket in multi.values():
            for t in bucket["tracks"]:
                taken.add(str(t.get("path") or ""))
        out: list[dict[str, Any]] = []
        for album in albums:
            kept = [t for t in (album.get("tracks") or []) if str(t.get("path") or "") not in taken]
            if not kept:
                continue
            clone = dict(album)
            clone["tracks"] = kept
            clone["track_count"] = len(kept)
            out.append(clone)
        for (akey, ntag), bucket in multi.items():
            ordered = sorted(bucket["tracks"], key=_merged_track_order)
            # Carpetas duplicadas del mismo disco: la misma pista dos
            # veces (mismo disco/nº/título) se queda una sola. Un
            # reprise legítimo se distingue por su nº de pista.
            tracks_merged = []
            seen_keys: set[tuple] = set()
            dropped_paths: list[str] = []
            for t in ordered:
                tno = t.get("track_no")
                dno = t.get("disc_no")
                dkey = (
                    int(dno) if isinstance(dno, int) and not isinstance(dno, bool) else 1,
                    int(tno) if isinstance(tno, int) and not isinstance(tno, bool) else None,
                    _norm_key(str(t.get("title") or "")),
                )
                if dkey[1] is not None and dkey in seen_keys:
                    # Copia duplicada descartada: se marca para que el
                    # fallback de sueltas no la resurrecte en "Varios".
                    dropped_paths.append(str(t.get("path") or ""))
                    continue
                seen_keys.add(dkey)
                tracks_merged.append(t)
            cover = next((t.get("cover") for t in tracks_merged if t.get("cover")), None)
            out.append({
                "id": f"musicalbum:{akey or 'varios'}:{ntag}",
                "kind": "musicdir",
                "title": str(bucket["tag"]),
                "album_tag": str(bucket["tag"]),
                "rel_dir": sorted(bucket["rels"])[0],
                "subtitle": (
                    f"🎵 {len(tracks_merged)} "
                    f"{'canción' if len(tracks_merged) == 1 else 'canciones'}"
                ),
                "track_count": len(tracks_merged),
                "tracks": tracks_merged,
                "dropped_paths": dropped_paths,
                "poster": cover,
                "cover": cover,
                "artist_key": akey,
                "artist": str(bucket["artist"] or ""),
            })
        out.sort(key=lambda a: (str(a.get("rel_dir") or "") != "", str(a.get("rel_dir") or "").lower()))
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_regroup_by_album_tag fallo ignorado: %r", exc)
        return albums


def _collection_tops(tracks: list[dict[str, Any]]) -> dict[str, str]:
    """{norm_key(top): display} de raíces que son colección/género.

    Por nombre conocido (Dance, Bachata…) o por diversidad: >=8 pistas
    con >=4 artistas propios distintos cubiertos en >=50 % de pistas.
    Los contenedores genéricos (Cantantes, Discografias) nunca lo son.
    """
    try:
        known = {_norm_key(x) for x in _COLLECTION_TOPS}
        stats: dict[str, dict[str, Any]] = {}
        for t in tracks or []:
            rel = str(t.get("rel_dir") or "")
            if not rel:
                continue
            top = Path(rel).parts[0] if Path(rel).parts else ""
            if not top or _norm_key(top) in _GENERIC_FOLDERS:
                continue
            entry = stats.setdefault(_norm_key(top), {
                "display": top, "total": 0, "own": set(), "covered": 0, "counter": {},
            })
            entry["total"] += 1
            akey, _ad = _own_artist(t)
            if akey and not _is_junk_artist_key(akey):
                entry["own"].add(akey)
                entry["covered"] += 1
                counter = entry["counter"]
                counter[akey] = int(counter.get(akey) or 0) + 1
        known_tokens = {
            "dance", "bachata", "reggaeton", "regueton", "flamenco",
            "musikeo", "verano", "marzo",
        }
        result: dict[str, str] = {}
        for nkey, entry in stats.items():
            total = int(entry["total"] or 0)
            own_counter: dict[str, int] = entry.get("counter") or {}
            covered: int = int(entry.get("covered") or 0)
            top_share = (
                (max(own_counter.values()) / covered) if own_counter and covered else 1.0
            )
            # Nombre conocido por token ("verano 2011", "2018 flamenco"):
            # solo cuenta si además no hay un artista dominante, para
            # no tragarse artistas reales con una palabra de género.
            disp_folded = _unicodedata.normalize(
                "NFKD", str(entry.get("display") or "")
            )
            disp_ascii = "".join(
                c for c in disp_folded if not _unicodedata.combining(c)
            ).lower()
            tokens = set(_re.findall(r"[a-z0-9]+", disp_ascii))
            token_known = bool(tokens & known_tokens) and top_share < 0.4
            # Diversa Y no concentrada: un artista real con invitados
            # (Fito: 60 % suyo) no es colección; Dance/Bachata sí
            # (su artista más frecuente baja del 40 % de lo cubierto).
            diverse = (
                total >= 8
                and len(entry["own"]) >= 4
                and total > 0
                and (covered / total) >= 0.5
                and top_share < 0.4
            )
            if nkey in known or diverse or token_known:
                # Nombre visible: conserva el año si no va delante
                # ("verano 2011"), quita basura de release.
                disp = (
                    _clean_album_display_name(str(entry["display"]))
                    or str(entry["display"])
                )
                result[nkey] = disp
        return result
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_collection_tops fallo ignorado: %r", exc)
        return {}


def _merge_duplicate_albums(albums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fusiona álbumes duplicados del mismo artista con el mismo título.

    Cubre la carpeta duplicada con tags intercambiadas (p. ej. las dos
    copias de «Los sueños locos» de Fito): mismo `artist_key`, mismo
    título limpio y año compatible → un álbum, pistas deduplicadas
    por (disco, nº, título). Mismo título con años distintos se
    respeta como ediciones separadas.
    """
    try:
        groups: dict[tuple[str, str, tuple], list[dict[str, Any]]] = {}
        order: list[tuple[str, str, tuple]] = []
        passthrough: list[dict[str, Any]] = []
        for album in albums:
            akey = str(album.get("artist_key") or "")
            rel = str(album.get("rel_dir") or "")
            # Clave de título con plegado mínimo (sh→s, th→t, k→c) y
            # sin año final: "Los Suenos lokos" y "Los sueños locos"
            # son el mismo disco; "Thalia" y "Thalia (2002)", también.
            title_key = (
                _norm_key(_clean_album_display_name(str(album.get("title") or "")))
                .replace("sh", "s").replace("th", "t").replace("k", "c")
            )
            title_key = _re.sub(r"(?:19|20)\d{2}$", "", title_key)
            if not akey or not rel or not title_key:
                passthrough.append(album)
                continue
            # Firma de año: homónimos de años distintos ("Thalia"
            # 1990/2002/2003) no comparten grupo; solo se fusionan
            # copias con la misma firma (año de pistas o de carpeta).
            eff_years = set(_years_in_leaf(rel))
            ay = album.get("album_year")
            if isinstance(ay, int) and not isinstance(ay, bool):
                eff_years.add(int(ay))
            gkey = (akey, title_key, tuple(sorted(eff_years)))
            if gkey not in groups:
                groups[gkey] = []
                order.append(gkey)
            groups[gkey].append(album)
        out: list[dict[str, Any]] = list(passthrough)
        for gkey in order:
            members = groups[gkey]
            if len(members) == 1:
                out.append(members[0])
                continue
            years = {
                int(a["album_year"]) for a in members
                if isinstance(a.get("album_year"), int)
                and not isinstance(a.get("album_year"), bool)
            }
            for member in members:
                years |= _years_in_leaf(str(member.get("rel_dir") or ""))
            if len(years) > 1:
                # Homónimos de años distintos (p. ej. "Thalia (2002)"
                # y "Thalia (2003)"): ediciones distintas, no duplicado.
                out.extend(members)
                continue
            members_sorted = sorted(members, key=lambda a: str(a.get("rel_dir") or ""))
            merged = dict(members_sorted[0])
            tracks: list[dict[str, Any]] = []
            dropped_paths: list[str] = []

            def _disc(track: dict[str, Any]) -> int:
                d = track.get("disc_no")
                return int(d) if isinstance(d, int) and not isinstance(d, bool) else 1

            def _tno(track: dict[str, Any]) -> int | None:
                n = track.get("track_no")
                return int(n) if isinstance(n, int) and not isinstance(n, bool) else None

            def _dup_title_key(track: dict[str, Any]) -> str:
                # Título para dedupe: sin artículo inicial ("A la luna…"
                # y "La luna…" son la misma pista en rips distintos).
                folded = _unicodedata.normalize(
                    "NFKD", str(track.get("title") or "")
                )
                ascii_txt = "".join(
                    c for c in folded if not _unicodedata.combining(c)
                ).lower()
                words = _re.findall(r"[a-z0-9]+", ascii_txt)
                while words and words[0] in {
                    "el", "la", "los", "las", "a", "un", "una",
                }:
                    words.pop(0)
                return "".join(words)

            for member in members_sorted:
                for t in (member.get("tracks") or []):
                    track = dict(t)
                    # Duplicada si ya hay una copia con mismo disco y
                    # título y (mismo nº, o alguna de las dos sin nº):
                    # la copia buena a veces no lleva nº en el nombre.
                    is_dup = any(
                        _disc(kept) == _disc(track)
                        and _dup_title_key(kept) == _dup_title_key(track)
                        and (
                            _tno(kept) is None
                            or _tno(track) is None
                            or _tno(kept) == _tno(track)
                        )
                        for kept in tracks
                    )
                    if is_dup:
                        dropped_paths.append(str(track.get("path") or ""))
                        continue
                    tracks.append(track)
            tracks.sort(key=_merged_track_order)
            merged["tracks"] = tracks
            if dropped_paths:
                merged["dropped_paths"] = dropped_paths
            merged["track_count"] = len(tracks)
            merged["subtitle"] = (
                f"🎵 {len(tracks)} {'canción' if len(tracks) == 1 else 'canciones'}"
            )
            merged["disc_dirs"] = [
                str(m.get("rel_dir") or "") for m in members_sorted
            ]
            cover = next((t.get("cover") for t in tracks if t.get("cover")), None)
            if cover:
                merged["cover"] = cover
                merged["poster"] = cover
            fy = next(
                (m.get("folder_year") for m in members_sorted
                 if isinstance(m.get("folder_year"), int)
                 and not isinstance(m.get("folder_year"), bool)),
                None,
            )
            if fy:
                merged["folder_year"] = fy
            out.append(merged)
        out.sort(
            key=lambda a: (
                str(a.get("rel_dir") or "") != "",
                str(a.get("rel_dir") or "").lower(),
            )
        )
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:_merge_duplicate_albums fallo ignorado: %r", exc)
        return albums


def build_music_library(
    tracks: list[dict[str, Any]],
    root_name: str = "",
) -> dict[str, Any]:
    """Agrupa por cantante: ``{artists, collections, singles, albums}``.

    - ``artists``: 1 tarjeta por cantante real con sus álbumes (grupos
      ``musicdir``) ordenados por año y sus sueltas.
    - ``collections``: tarjetas ``musiccollection`` por raíz-género
      (Dance, Bachata, Reggaeton…): mismos campos que un cantante pero
      sin fingir que son una persona. Se detectan por nombre conocido
      o por diversidad de artistas propios (tags/nombre) en la carpeta.
    - ``singles``: pistas sin cantante resolvible fuera de todo álbum
      (normalmente la raíz). Suelen ser pocas.
    - ``albums``: todos los grupos ``musicdir`` (compatibilidad),
      con CD1/CD2 fusionados y álbumes reagrupados por tag si el mismo
      disco aparece en varias carpetas.
    """
    albums = build_music_groups(tracks, root_name=root_name)
    albums = _regroup_by_album_tag(albums)
    albums = _merge_disc_albums(albums)
    collection_tops = _collection_tops(tracks)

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
        if years:
            album["album_year"] = max(set(years), key=years.count)
        else:
            fy = album.get("folder_year")
            album["album_year"] = (
                fy if isinstance(fy, int) and not isinstance(fy, bool)
                and 1900 <= fy <= 2100 else None
            )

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

    # Álbumes duplicados del mismo artista (carpeta copia): uno solo.
    albums = _merge_duplicate_albums(albums)

    # Artista visible por pista: muchas pistas no traen artista propio
    # (sin tag ni "Artista -" en el nombre) y sin esto la vista de
    # Canciones y su buscador no pueden mostrarlo ni encontrarlo.
    # Se anota el resuelto del álbum cuando coincide con el de la
    # pista; en su defecto, el resuelto propio de la pista.
    for album in albums:
        akey = str(album.get("artist_key") or "")
        adisp = str(album.get("artist") or "")
        for t in (album.get("tracks") or []):
            try:
                if t.get("display_artist"):
                    continue
                tk, tdisp = resolve_track_artist(t)
                chosen = ""
                if tk and tk == akey and tdisp:
                    chosen = tdisp
                elif adisp and tk and tk == akey:
                    chosen = adisp
                elif tdisp and tk == akey:
                    chosen = tdisp
                elif not akey and tdisp:
                    chosen = tdisp
                if chosen:
                    t["display_artist"] = chosen
            except Exception as exc:  # noqa: BLE001 - nunca lanza: pista sin anotar
                logger.debug("core/music_manager.py:display_artist fallo ignorado: %r", exc)
                continue

    # Pistas sueltas de la raíz sin cantante -> "Varios".
    artists_map: dict[str, dict[str, Any]] = {}
    collections_map: dict[str, dict[str, Any]] = {}
    singles: list[dict[str, Any]] = []

    def _ensure(key: str, disp: str, *, collection: bool = False) -> dict[str, Any]:
        target = collections_map if collection else artists_map
        if key not in target:
            kind = "musiccollection" if collection else "musicartist"
            target[key] = {
                "id": f"{kind}:{key}",
                "kind": kind,
                "title": disp or key,
                "artist_key": key,
                "artist": disp or key,
                "albums": [],
                "loose_tracks": [],
                "track_count": 0,
                "album_count": 0,
                "duration_ms": None,
                "poster": None,
                "cover": None,
            }
        return target[key]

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
                key = _artist_key(_strip_container_words(top)) or _artist_key(top)
                disp = _strip_container_words(top) or top
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
                key, disp = "", ""
            if key:
                album["artist_key"] = key
                album["artist"] = disp
            else:
                continue
        # Raíz-género (Dance/Bachata/…): colección, no cantante. El álbum
        # conserva su artista propio votado si lo tiene; si el voto era
        # la propia colección, se vacía para no fingir una persona.
        top_key = _norm_key(Path(rel).parts[0]) if rel and Path(rel).parts else ""
        if rel and top_key in collection_tops:
            if str(album.get("artist_key") or "") == top_key:
                album["artist_key"] = ""
                album["artist"] = ""
            entry = _ensure(top_key, collection_tops[top_key], collection=True)
            entry["albums"].append(album)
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
        # Copias descartadas al fusionar duplicados: ya están
        # representadas por su copia buena; no resurrectarlas.
        for dropped in (album.get("dropped_paths") or []):
            grouped_paths.add(str(dropped or ""))
    for t in (tracks or []):
        try:
            if str(t.get("path") or "") not in grouped_paths:
                singles.append(t)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_manager.py:<módulo> fallo ignorado: %r", exc)
            continue

    # Sueltas sin album: anotar su artista resuelto propio si falta.
    for t in singles:
        try:
            if not t.get("display_artist"):
                _tk, _tdisp = resolve_track_artist(t)
                if _tdisp:
                    t["display_artist"] = _tdisp
        except Exception as exc:  # noqa: BLE001 - nunca lanza: pista sin anotar
            logger.debug("core/music_manager.py:display_artist fallo ignorado: %r", exc)
            continue

    # Sueltas sin cantante (raíz u huérfanas) -> tarjeta "Varios".
    if singles:
        varios = _ensure("varios", "Varios")
        varios["loose_tracks"].extend(singles)

    def _finish(entries: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        finished: list[dict[str, Any]] = []
        for _key, entry in entries.items():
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
            # Duración total solo si hay duraciones reales conocidas.
            total_ms = 0
            known = 0
            for t in flat:
                d = t.get("duration_ms")
                if isinstance(d, int) and not isinstance(d, bool) and d > 0:
                    total_ms += d
                    known += 1
            entry["duration_ms"] = total_ms if known else None
            # Nombre visible = variante más frecuente entre sus pistas
            # (con la clave ya unificada: "Kiko & Shara" 11 gana a
            # "KiKo Y SaRa" 10). Solo cantantes reales, no colecciones.
            try:
                if entry.get("kind") == "musicartist" and _key and _key != "varios":
                    counts: dict[str, int] = {}
                    first_seen: dict[str, int] = {}
                    for t in flat:
                        for cand in (
                            t.get("artist"), t.get("album_artist"), t.get("display_artist"),
                        ):
                            name = _clean_artist_name(str(cand or ""))
                            if name and _artist_key(name) == _key:
                                if name not in counts:
                                    first_seen[name] = len(first_seen)
                                counts[name] = counts.get(name, 0) + 1
                                break
                    if counts:
                        best = max(counts, key=lambda n: (counts[n], -first_seen[n]))
                        entry["title"] = best
                        entry["artist"] = best
            except Exception as exc:  # noqa: BLE001 - nunca lanza: se queda el primer nombre
                logger.debug("core/music_manager.py:_finish fallo ignorado: %r", exc)
            n_alb = entry["album_count"]
            n_tr = entry["track_count"]
            icon = "📁" if entry.get("kind") == "musiccollection" else "🎤"
            if n_alb and n_tr:
                entry["subtitle"] = (
                    f"{icon} {n_alb} {'álbum' if n_alb == 1 else 'álbumes'} · "
                    f"🎵 {n_tr} {'canción' if n_tr == 1 else 'canciones'}"
                )
            elif n_alb:
                entry["subtitle"] = f"{icon} {n_alb} {'álbum' if n_alb == 1 else 'álbumes'}"
            else:
                entry["subtitle"] = f"🎵 {n_tr} {'canción' if n_tr == 1 else 'canciones'}"
            for album in entry["albums"]:
                cover = album.get("cover") or album.get("poster")
                if cover and not entry.get("cover"):
                    entry["cover"] = cover
                    entry["poster"] = cover
                    break
            finished.append(entry)
        finished.sort(key=lambda a: str(a.get("title") or "").lower())
        return finished

    artists = _finish(artists_map)
    collections = _finish(collections_map)
    return {
        "artists": artists,
        "collections": collections,
        "singles": singles,
        "albums": albums,
    }


def load_music_playlists(
    root: str | Path,
    tracks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Playlists ``.m3u/.m3u8`` bajo la raíz, cruzadas con las pistas.

    Devuelve tarjetas ``musicplaylist`` (misma forma que un cantante:
    ``albums=[]``, ``loose_tracks=[…]``) para que la página de Música
    las muestre en Colecciones. Las entradas no encontradas en la
    biblioteca se ignoran; nunca lanza.
    """
    try:
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            return []
        by_path: dict[str, dict[str, Any]] = {}
        # Fallback por nombre ACOTADO a la carpeta: antes emparejaba
        # CUALQUIER pista homónima de la biblioteca («01 - Tema.mp3» de
        # otro álbum cruzaba), ni siquiera la de la carpeta de la lista.
        by_name: dict[str, dict[str, Any]] = {}
        for t in tracks or []:
            p = str(t.get("path") or "")
            if not p:
                continue
            by_path[p] = t
            by_name.setdefault(
                str(Path(p).parent) + "|" + Path(p).name.lower(), t)
        playlists: list[dict[str, Any]] = []
        seen_files: set[str] = set()
        # rglob es case-sensitive en Linux: un pase con filtro por
        # sufijo en minúsculas para cazar también .M3U/.M3U8.
        playlist_files = sorted(
            (p for p in root_path.rglob("*")
             if p.is_file() and p.suffix.lower() in (".m3u", ".m3u8")),
            key=lambda p: str(p),
        )
        for playlist_path in playlist_files:
            try:
                if str(playlist_path) in seen_files:
                    continue
                seen_files.add(str(playlist_path))
                with playlist_path.open("rb") as handle:
                    raw_playlist = handle.read(_MAX_PLAYLIST_BYTES + 1)
                if len(raw_playlist) > _MAX_PLAYLIST_BYTES:
                    continue
                text = raw_playlist.decode("utf-8", errors="ignore")
            except OSError:
                continue
            matched: list[dict[str, Any]] = []
            seen_tracks: set[str] = set()
            for line in text.splitlines():
                entry = line.strip().strip('"')
                if not entry or entry.startswith("#"):
                    continue
                candidate = Path(entry)
                if not candidate.is_absolute():
                    candidate = playlist_path.parent / candidate
                try:
                    key = str(candidate)
                    track = by_path.get(key)
                    if track is None:
                        track = by_name.get(
                            str(candidate.parent) + "|" + candidate.name.lower())
                except Exception:  # noqa: BLE001 - defensivo por línea
                    track = None
                if track is None:
                    continue
                tkey = str(track.get("path") or "")
                if tkey in seen_tracks:
                    continue
                seen_tracks.add(tkey)
                matched.append(track)
            if not matched:
                continue
            total_ms = sum(
                int(t["duration_ms"]) for t in matched
                if isinstance(t.get("duration_ms"), int) and t.get("duration_ms")
            )
            cover = next((t.get("cover") for t in matched if t.get("cover")), None)
            title = _clean_album_display_name(playlist_path.stem) or playlist_path.stem
            # Quitar el típico "00 - " de los .m3u de descarga.
            title = _re.sub(r"^\d{2}\s*[-–—·]\s*", "", title).strip() or playlist_path.stem
            playlists.append({
                "id": f"musicplaylist:{_norm_key(title) or playlist_path.stem}",
                "kind": "musicplaylist",
                "title": title,
                "artist_key": "",
                "artist": "",
                "albums": [],
                "loose_tracks": matched,
                "track_count": len(matched),
                "album_count": 0,
                "duration_ms": total_ms or None,
                "subtitle": f"🎵 {len(matched)} {'canción' if len(matched) == 1 else 'canciones'}",
                "poster": cover,
                "cover": cover,
                "source_path": str(playlist_path),
            })
        playlists.sort(key=lambda p: str(p.get("title") or "").lower())
        return playlists
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_manager.py:load_music_playlists fallo ignorado: %r", exc)
        return []


def _sanitize_playlist_name(name: str) -> str:
    """Nombre de fichero seguro para una playlist (sin rutas ni saltos)."""
    try:
        clean = _re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", str(name or "")).strip()
        clean = _re.sub(r"\s+", " ", clean).strip(" .")
        return clean[:80]
    except Exception:  # noqa: BLE001 - nunca lanza
        return ""


def save_music_playlist(
    root: str | Path,
    name: str,
    tracks: list[dict[str, Any]],
    *,
    overwrite: bool = False,
) -> Path | None:
    """Escribe ``<root>/<nombre>.m3u8`` (UTF-8) con las pistas dadas.

    Rutas relativas a ``root`` cuando la pista vive bajo ella (la
    lista sigue funcionando si se mueve la carpeta entera) y
    absolutas en caso contrario. Devuelve la ruta escrita o ``None``
    si el nombre es inválido, la raíz no existe o ya hay una lista
    con ese nombre sin ``overwrite``. Nunca lanza.
    """
    try:
        clean = _sanitize_playlist_name(name)
        if not clean:
            return None
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            return None
        dest = root_path / f"{clean}.m3u8"
        if dest.exists() and not overwrite:
            return None
        try:
            root_resolved = root_path.resolve()
        except Exception:  # noqa: BLE001 - seguir con la ruta tal cual
            root_resolved = root_path
        lines = ["#EXTM3U"]
        for t in tracks or []:
            if not isinstance(t, dict):
                continue
            raw_path = str(t.get("path") or "")
            if not raw_path:
                continue
            dur_ms = t.get("duration_ms")
            dur_s = (
                int(round(dur_ms / 1000))
                if isinstance(dur_ms, int) and not isinstance(dur_ms, bool)
                and dur_ms > 0
                else -1
            )
            artist = str(
                t.get("artist") or t.get("display_artist") or "").strip()
            title = str(t.get("title") or Path(raw_path).stem).strip()
            label = f"{artist} - {title}" if artist else title
            lines.append(f"#EXTINF:{dur_s},{label}")
            try:
                rel = Path(raw_path).resolve().relative_to(root_resolved)
                lines.append(rel.as_posix())
            except Exception:  # noqa: BLE001 - fuera de la raíz: absoluta
                lines.append(raw_path)
        dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return dest
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin lista si falla
        logger.debug("core/music_manager.py:save_music_playlist fallo ignorado: %r", exc)
        return None


def rename_music_playlist(source_path: str | Path, new_name: str) -> Path | None:
    """Renombra el fichero de una playlist conservando la extensión.

    Devuelve la ruta nueva o ``None`` (nombre inválido, origen
    inexistente o destino ocupado). Nunca lanza.
    """
    try:
        clean = _sanitize_playlist_name(new_name)
        if not clean:
            return None
        src = Path(source_path)
        if not src.is_file():
            return None
        dest = src.with_name(clean + (src.suffix or ".m3u8"))
        if dest == src:
            return src
        if dest.exists():
            return None
        src.rename(dest)
        return dest
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_manager.py:rename_music_playlist fallo ignorado: %r", exc)
        return None


def delete_music_playlist(source_path: str | Path) -> bool:
    """Borra el fichero de una playlist. True si se borró. Nunca lanza."""
    try:
        path = Path(source_path)
        if not path.is_file():
            return False
        path.unlink()
        return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_manager.py:delete_music_playlist fallo ignorado: %r", exc)
        return False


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
        *,
        cover_cache_dir: Path | None = None,
    ) -> list[dict[str, Any]]:
        tracks: list[dict[str, Any]] = []
        # Caché de portadas embebidas: DATA_DIR/music_covers por defecto.
        _tags_cover_dir: Path | None = cover_cache_dir
        if _tags_cover_dir is None:
            try:
                from core.music_tags import has_mutagen as _has_mutagen

                if _has_mutagen():
                    from core.config import DATA_DIR as _DATA_DIR

                    _tags_cover_dir = Path(_DATA_DIR) / "music_covers"
            except Exception as exc:  # noqa: BLE001 - sin tags, modo histórico
                logger.debug("core/music_manager.py:scan_folder fallo ignorado: %r", exc)
                _tags_cover_dir = None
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
        # Portada embebida memoizada por (carpeta, álbum): la ruta si
        # la primera pista del álbum tenía cover; None si se comprobó
        # que no tiene (antes el negativo no se guardaba y CADA pista
        # sin cover volvía a parsear dos veces con mutagen).
        _embedded_cover_memo: dict[str, str | None] = {}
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
                # Tags del fichero (si hay lector): mandan sobre el nombre.
                tags: dict[str, Any] = {}
                album_tag = ""
                album_artist_tag = ""
                genre_tag = ""
                disc_no_tag: int | None = None
                try:
                    from core.music_tags import read_music_tags

                    if is_cancelled is not None and seen % 200 == 0 and is_cancelled():
                        break
                    # Portada embebida POR ÁLBUM: primera lectura sin
                    # portada (barata); la extracción (bytes+sha+disco)
                    # solo se repite para la primera pista de cada
                    # (carpeta, álbum de tags). Así las recopilaciones
                    # con portada distinta por canción no heredan la
                    # portada de la primera pista de la carpeta.
                    _memo_rel = ""
                    try:
                        _memo_rel = str(audio_path.parent.relative_to(root).as_posix())
                        if _memo_rel == ".":
                            _memo_rel = ""
                    except Exception:  # noqa: BLE001 - sin memo si falla
                        _memo_rel = ""
                    tags = read_music_tags(audio_path, cover_cache_dir=None)
                    _memo_key = _memo_rel + "|" + _norm_key(str(tags.get("album") or ""))
                    if _memo_key in _embedded_cover_memo:
                        _memo_cover = _embedded_cover_memo[_memo_key]
                        if _memo_cover:
                            tags["cover_path"] = _memo_cover
                    elif _tags_cover_dir is not None:
                        _tags_cover = read_music_tags(
                            audio_path, cover_cache_dir=_tags_cover_dir
                        )
                        _found_cover = _tags_cover.get("cover_path")
                        # Memoizar también el negativo: la inmensa
                        # mayoría de álbumes no trae cover embebida y
                        # sin esto cada pista pagaba la doble lectura.
                        # (Una recopilación con portada distinta por
                        # canción hereda la de la primera pista —como
                        # ya pasaba con el memo positivo— y el
                        # descargador de portadas rellena lo que falte.)
                        _embedded_cover_memo[_memo_key] = (
                            str(_found_cover) if _found_cover else None
                        )
                        if _found_cover:
                            tags["cover_path"] = _found_cover
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_manager.py:scan_folder fallo ignorado: %r", exc)
                    tags = {}
                if tags.get("has_tags"):
                    if str(tags.get("artist") or "").strip():
                        artist = str(tags["artist"]).strip()
                    album_artist_tag = str(tags.get("album_artist") or "").strip()
                    if album_artist_tag and not str(tags.get("artist") or "").strip():
                        artist = album_artist_tag
                    tag_title = str(tags.get("title") or "").strip()
                    if tag_title and not _re.fullmatch(r"(?i)track\s*\d+", tag_title):
                        _tn, tag_title_clean = parse_track_no(tag_title)
                        title = tag_title_clean or tag_title
                    if isinstance(tags.get("year"), int):
                        year = tags["year"]
                    if isinstance(tags.get("track_no"), int) and tags["track_no"] > 0:
                        track_no = tags["track_no"]
                    if isinstance(tags.get("disc_no"), int) and tags["disc_no"] > 0:
                        disc_no_tag = tags["disc_no"]
                    album_tag = str(tags.get("album") or "").strip()
                    genre_tag = str(tags.get("genre") or "").strip()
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
                embedded_cover = str(tags.get("cover_path") or "") or None
                tag_duration = tags.get("duration_ms")
                item = {
                    "id": _stable_id(audio_path),
                    "path": str(audio_path),
                    "title": title or audio_path.stem,
                    "artist": artist,
                    "album_artist": album_artist_tag,
                    "album": album_tag,
                    "genre": genre_tag,
                    "disc_no": disc_no_tag,
                    "tags": bool(tags.get("has_tags")),
                    "kind": "music",
                    "folder": audio_path.parent.name or _scan_public_name(root),
                    "rel_dir": rel_dir,
                    "depth": depth,
                    "track_no": track_no,
                    "poster": embedded_cover,
                    "cover": embedded_cover,
                    "year": year,
                    "subtitle": artist,
                    "progress_ms": record.get("progress_ms") if record else None,
                    "duration_ms": (
                        tag_duration if isinstance(tag_duration, int) and tag_duration > 0
                        else (record.get("duration_ms") if record else None)
                        ),
                    "watched_at": record.get("watched_at") if record else None,
                }
                tracks.append(item)
                if on_progress is not None and seen % 50 == 0:
                    on_progress(seen, len(tracks))
        # Carátulas por carpeta (un stat por directorio, no por pista).
        try:
            cover_cache: dict[str, str | None] = {}
            for t in tracks:
                if t.get("cover"):
                    # Portada embebida (tags): manda sobre la de carpeta.
                    t["poster"] = t["cover"]
                    continue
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
        leaf = Path(rel_dir).name or rel_dir
        return _clean_album_display_name(leaf, root_name)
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
        gid = f"musicdir:{rel or '.'}"
        if cover is None:
            # Respaldo: portada descargada en MEDIA_POSTERS_DIR por el
            # botón «Descargar portadas → Música» (si existe).
            try:
                from core.music_cover_downloader import downloaded_music_cover

                cover = downloaded_music_cover(gid)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin respaldo
                logger.debug(
                    "core/music_manager.py:downloaded_music_cover fallo ignorado: %r", exc
                )
                cover = None
        count = len(items)
        # Año de la carpeta ("1994 - LAGRIMAS…") como reserva: el título
        # visible lo limpia, pero el año no debe perderse si ninguna
        # pista trae año propio.
        folder_year: int | None = None
        try:
            _ym = _re.match(r"\s*((?:19|20)\d{2})\b", Path(rel).name) if rel else None
            folder_year = int(_ym.group(1)) if _ym else None
        except Exception:  # noqa: BLE001 - sin año de carpeta si falla
            folder_year = None
        groups.append(
            {
                "id": gid,
                "kind": "musicdir",
                "title": _group_display_name(rel, root_name),
                "folder_year": folder_year,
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
