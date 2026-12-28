"""Heurísticas de texto de la biblioteca musical: normalización
de nombres/artistas y estructura de carpetas.

Extraído de ``core.music_manager`` (Fase 3) sin cambio de
comportamiento: ``core.music_manager`` re-exporta la API.
"""

from __future__ import annotations

import logging
import re as _re
from pathlib import Path

from core.textutils import fold_ascii

logger = logging.getLogger(__name__)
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

_FEAT_RE = _re.compile(r"(?i)\b(?:feat\.?|ft\.?|featuring)\b.*$")

def _norm_key(text: str) -> str:
    """Clave de agrupado v2: minúsculas, sin tildes, solo alfanumérico.

    Unifica las variantes reales de la biblioteca: ``&`` y la palabra
    ``and`` equivalen a ``y`` ("Andy & Lucas" == "Andy y lucas",
    "Fito & Fitipaldis" == "Fito y Fitipaldis") y se recorta lo que
    sigue a un feat. ("X feat. Y" agrupa con X).
    """
    try:
        # Núcleo compartido (NFKD sin marcas + minúsculas); aquí
        # encima: recorte de feat. y unificación &/and → y.
        low = fold_ascii(text)
        # Recortar featuring antes de cualquier otra cosa.
        low = _FEAT_RE.split(low, maxsplit=1)[0] if "feat" in low or "ft" in low else low
        low = low.replace("&", " y ")
        low = _re.sub(r"\band\b", "y", low)
        return _re.sub(r"[^a-z0-9]+", "", low)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_text.py:_norm_key fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_clean_album_display_name fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_clean_artist_name fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_artist_key fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_is_disc_segment fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_strip_container_words fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_is_generic_folder fallo ignorado: %r", exc)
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
        logger.debug("core/music_text.py:_folder_artist_candidate fallo ignorado: %r", exc)
        return "", ""
