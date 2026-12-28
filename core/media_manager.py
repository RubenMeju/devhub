"""Media library scanner and watch history for the Ocio tab.

The module walks a user-configured folder looking for common video files,
extracts a clean title, resolves a local poster when available and keeps
a small JSON history of the items that have been played together with
the playback progress in milliseconds.

Progress reporting is supported via signals so the UI can show incremental
results without freezing or leaving the "Scanning..." button stuck.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time

from core.filelock import fdopen_owning, file_lock
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

from PySide6.QtCore import QThread, Signal

from core.config import MEDIA_HISTORY_FILE, MEDIA_POSTERS_DIR, MEDIA_TMDB_CACHE_FILE

# Contenedores que el backend FFmpeg de Qt Multimedia sabe abrir.
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".webm",
    ".mov", ".m4v", ".wmv", ".mpg", ".mpeg",
    ".ts", ".m2ts", ".ogv", ".3gp", ".flv", ".f4v",
}
POSTER_NAMES = {"poster.jpg", "poster.jpeg", "poster.png", "folder.jpg", "folder.jpeg", "cover.jpg", "cover.png"}
EPISODE_PATTERN = re.compile(r"[\[(]?s(\d+)[e \-_](\d+)[\])]?", re.IGNORECASE)
HISTORY_VERSION = 1
ID_LENGTH = 16
# Tope duro de entradas en disco (Fase 1): el límite de Ajustes solo
# trocea la vista, así que sin poda el fichero crecía sin límite y cada
# guardado periódico lo reescribía entero. 5000 = ventana que ya usa
# la búsqueda de resume en OcioTab.
HISTORY_MAX_ENTRIES = 5000


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------
# Filename -> clean title parsing (Fase 1)
#
# Release filenames look like:
#   "BraveHeart.(1995).(Spanish.English.Subs).nHD.1080p.x264-AC3.by.X.mkv"
#   "Terminator 3 La Rebelion de las Maquinas [BDremux 1080p][DTS-HD ...]/"
# The clean title is almost always the LEFTMOST part; everything after
# the first quality/codec/audio/language/year/release marker is garbage.
# Strategy: strip bracket groups that carry metadata, cut the string at
# the first "hard boundary" marker, then drop leftover soft-noise words.
# ------------------------------------------------------------------

# Stems that carry no title information: fall back to the parent folder.
_GENERIC_STEMS = frozenset(
    {
        "cd1", "cd2", "cd3", "cd4", "dvd1", "dvd2", "disc1", "disc2",
        "disk1", "disk2", "part1", "part2", "parte1", "parte2",
        "video_ts", "video ts", "sample", "trailer", "trailers",
        "extras", "feature", "featurette", "movie", "film", "pelicula",
        "película", "video", "play",
    }
)
_GENERIC_STEM_RE = re.compile(r"^(?:cd|dvd|disc|disk|part(?:e)?|episodio|capitulo|capítulo)\s*\d+$", re.IGNORECASE)

# Domains / URLs left in release names.
#
# NOTE: short 2-letter TLDs (.es/.se/.de/.la/...) are deliberately NOT matched
# on bare "word.tld" (no www prefix): dotted Spanish titles like
# "El.peque.se.va.de.marcha" would otherwise lose "peque.se" / "va.de".
_SITE_WORDS = (
    r"newpct\d*|pctnew|pctmix\d*|pctfenix|pctestrenos|elitetorrent|taquilladivx|"
    r"lokotorrents|torrentmas|torrentlocura|tumejortorrent|divxatope|hispashare|"
    r"atomixhq?|nucleohd|maxitorrent|descargas\d*|emulesonic|todotorrente|"
    r"divxtotal|portorrent|pelisinfantiles|wolfma+x\d*k|dontorrent|mejortorrent|"
    r"grantorrent|pctseries|pctv|elitefreak|newpct1|pctnew\d*"
)
_DOMAIN_RE = re.compile(
    r"(?:https?://)?(?:www\d?\.)[\w\-]+(?:\.[\w\-]+)*\.[a-z]{2,}(?:/[\w\-.~]*)?"
    rf"|\b[\w\-]*?(?:{_SITE_WORDS})[\w\-]*\.[a-z]{{2,}}(?:/[\w\-.~]*)?"
    r"|\b[\w\-]{3,}\.(?:com|net|org|info|biz)(?:/[\w\-.~]*)?",
    re.IGNORECASE,
)
# Typo variant "www.lokotorrents,com" (comma instead of dot).
_COMMA_TLD_RE = re.compile(r",(?=(?:com|net|org|es|tv|nl|info|biz)\b)", re.IGNORECASE)

# A 4-digit year candidate (further validated to 1900-2100).
_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")

# "Hard boundary" markers: once one appears, the title is over.
# Order matters only for readability; the leftmost match in the string wins.
_CUT_PATTERNS = (
    # Year (handled positionally too, but it is also a hard cut)
    r"(?<!\d)(?:19|20)\d{2}(?!\d)",
    # Resolutions / quality
    r"\b\d{3,4}\s?(?:p|px|i)\b", r"\bm\s?\d{3,4}\s?p?\b", r"\bbd\s?\d{2,4}\b",
    r"\b(?:2160|1080|720|576|480)\b",
    r"\b(?:4k|8k|uhd|full-?hd|fhd|qhd|micro-?hd|mhd|nhd|micro\s?\d*k)\b",
    # Source / method
    r"\b(?:bluray|blu[\s\-]?ray|brrip|bdrip|bdremux|remux|hdtv|hd[\s\-]?rip|dvd[\s\-]?rip|dvd[\s\-]?scr|screener|"
    r"web[\s\-]?dl|web[\s\-]?rip|hdcam|cam[\s\-]?rip|telesync|telecine|vhsrip|tvrip|r5|tdt(?:-?rip)?)\b",
    r"\bdvd\b",
    # Codecs / video props
    r"\b(?:x264|x265|h264|h265|hevc|avc|av1|vp9|xvid|divx|mpeg2?|wmv9?)\b",
    r"\b\d+\s?bits?\b", r"\b10b\b", r"\b8b\b",
    r"\bhdr(?:10)?\b", r"\bdolby(?:vision)?\b", r"\bvisionplus\b", r"\batmos\b",
    # Audio
    r"\b(?:ac-?3|eac-?3|dts(?:-?hd)?|true-?hd|ddp|dd|aac|flac|lpcm|opus|mp3)\b",
    r"\b[257]\.[01]\b", r"\b2\.0\b",
    # Languages / subs (whole words; bare "es"/"en" are NOT cut: "En que...",
    # "Esto es..." are real title words)
    r"\b(?:castellano|español|espanol|spanish|english|ingl[eé]s|latino|latina|"
    r"french|franc[eé]s|german|alem[aá]n|italian|italiano|portugu[eé]s|polish|polaco|"
    r"subs?|subbed|dubbed|vose?|vo|cc)\b",
    r"\b(?:esp|spa|eng|fre|ger|ita)(?![a-záéíóúñ])",
    r"\b[a-z]{2}\s?[-+]\s?[a-z]{2}\b",  # ES-EN, ES+EN ...
    # Editions
    r"\b(?:extendida|extended|ext|unrated|remasterizada|remastered|remaster|"
    r"director'?s?(?:\s+cut)?|theatrical|uncut|uncensored|proper|repack|rerip|rerelease|"
    r"limited|dual|multi(?:-?audio)?|version|vers[ií]on)\b",
    # Release groups / sites
    r"(?:^|[\s._\-])by[\s._\-]",
    r"\bwww\d?\b",
    r"\.(?:com|net|org|es|tv|nl|io|cc|info|biz|online|site|live|fun)\b",
    r"\b(?:newpct\d*|pctnew|pctfenix|pctmix|elitetorrent|taquilladivx|lokotorrents|"
    r"torrentmas|torrentazos|hispashare|atomixhq?|nucleohd|maxitorrent|descargas\d*|emulesonic|"
    r"todotorrente|divxtotal|wolfma+x\d*k|visionplus|dontorrent|mejortorrent|grantorrent|"
    r"toni\d*|yts|yify|rarbg|rartv|ettv|sbt|tdx|mnt|faidhd|ctrlhd|haguchi|mck|lagartish|xula|jonkar|"
    r"nocturniap2p|hispashare|ac3d|dxd|chd|framestor|atmos|dtsma)\b",
)
_CUT_RE = re.compile("|".join(f"(?:{p})" for p in _CUT_PATTERNS), re.IGNORECASE)

# Genres sometimes shipped as "[Drama]" style tags.
_GENRE_WORDS = frozenset(
    {
        "drama", "comedia", "comedy", "accion", "acción", "action", "thriller",
        "terror", "horror", "romance", "aventura", "adventure", "scifi",
        "ciencia", "ficcion", "ficción", "crimen", "crime", "misterio", "mystery",
        "documental", "documentary", "fantasia", "fantasía", "fantasy",
        "animacion", "animación", "animation", "animada", "musical", "belica",
        "belica", "guerra", "war", "western", "oeste", "infantil", "familiar",
        "family", "suspense", "intriga",
    }
)

# Leftover single words that may survive the cut (e.g. "Ejecutivo Agresivo Dvdrip"
# is already cut, but "Peli XYZ Rip" without dashes still leaves "Rip").
_SOFT_NOISE = frozenset(
    {
        "rip", "hd", "sd", "uhd", "fhd", "qhd", "cam", "ts", "tc", "r5",
        "proper", "repack", "rerip", "limited", "dual", "multi",
        "sub", "subs", "subbed", "dubbed", "vose", "vo", "cc",
        "castellano", "espanol", "español", "spanish", "english",
        "latino", "latina", "extendida", "extended", "ext",
        "dvb", "tdt",
        "unrated", "remasterizada", "remastered", "remaster",
        "version", "versión", "ver", "cut", "directors", "directores",
        "ac3", "dts", "aac", "eac3", "truehd", "flac", "mp3",
        "x264", "x265", "h264", "h265", "hevc", "xvid", "divx",
        "bluray", "blu", "ray", "bdrip", "brrip", "remux",
        "webdl", "webrip", "hdtv", "hdrip", "dvdrip", "dvd",
        "yts", "yify", "rarbg", "sbt", "tdx", "mnt",
        "www", "com", "net", "org", "esp", "spa", "eng",
        "completa", "completo", "completos", "completas", "complete",
        "pack", "serie", "series",
    }
)

# Minor Spanish/English words kept lowercase by the title-caser.
_MINOR_WORDS = frozenset(
    {
        "y", "e", "o", "u", "ni", "que", "de", "del", "el", "la", "los",
        "las", "un", "una", "unos", "unas", "en", "a", "al", "con",
        "por", "para", "sin", "sobre", "tras", "su", "sus", "se",
        "of", "the", "and", "to",
    }
)

_GROUP_RE = re.compile(r"\[([^\[\]]*)\]|\(([^()]*)\)")


def _group_is_metadata(text: str, rest_exists: bool) -> bool:
    """Decide whether a ``[...]`` / ``(...)`` group is metadata to drop."""
    t = text.strip()
    if not t:
        return True
    if _YEAR_RE.search(t):
        return True
    if _DOMAIN_RE.search(t):
        return True
    low = t.lower()
    # Any known marker word inside -> metadata
    if _CUT_RE.search(t):
        return True
    words = [w for w in re.split(r"[\s._\-/+,;|]+", low) if w]
    if words and all(w in _GENRE_WORDS or w in _SOFT_NOISE for w in words):
        return True
    # Cast / alternative titles ("Geena Davis", "Forever.Young",
    # "Chicos monsters", "Desafio Total"): 2-3 words starting with a
    # capital, rest lowercase or capitalized -> drop.
    # Bare numbers are Cap codes, upload counters or years ("[101]").
    if re.fullmatch(r"\d{1,4}", t):
        return True
    flat = re.sub(r"[\s._\-/]+", " ", t).strip()
    flat_words = [w for w in flat.split() if w]
    if (
        2 <= len(flat_words) <= 3
        and re.fullmatch(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]*", flat_words[0])
        and all(re.fullmatch(r"[a-záéíóúñü]+|[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+", w) for w in flat_words[1:])
    ):
        return True
    # Single Title-case word next to real content is an uploader/release tag
    # ("[Ash]", "[Torrente]"); all-caps singletons like "[REC]" are kept.
    if (
        rest_exists
        and len(flat_words) == 1
        and re.fullmatch(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,}", flat_words[0])
    ):
        return True
    # Single lowercase token with trailing digits is an uploader tag
    # ("[toni32]", "[pctmix1]"). Title-styled leet ("Se7en", "TAK3N")
    # does not match: it neither ends with digits nor is all-lowercase.
    if (
        rest_exists
        and len(words) == 1
        and re.fullmatch(r"[a-z]{3,}\d{1,4}", words[0])
    ):
        return True
    # Long parentheticals are alternative titles / tag lists -> drop
    if len(words) > 3:
        return True
    # ALL-CAPS group next to real content is a release group ("[MEGATRON]")
    stripped = re.sub(r"[\s._\-+]+", "", t)
    if rest_exists and stripped.isupper() and len(stripped) > 4 and re.fullmatch(r"[A-Z0-9]+", stripped):
        return True
    # Language pairs like ES-EN / ES+EN
    if re.fullmatch(r"[a-zA-Z]{2}\s?[-+]\s?[a-zA-Z]{2}", t):
        return True
    return False


def _strip_metadata_groups(name: str) -> str:
    """Remove ``[...]`` / ``(...)`` groups that look like release metadata."""
    # Decide removals on the original string first (rest_exists check),
    # then remove them; repeat once for groups left unbalanced ("...Rip][...").
    for _ in range(2):
        matches = list(_GROUP_RE.finditer(name))
        if not matches:
            break
        removable = []
        for m in matches:
            inner = m.group(1) if m.group(1) is not None else m.group(2)
            outside = (name[: m.start()] + name[m.end():]).strip(" ._-")
            if _group_is_metadata(inner, bool(outside)):
                removable.append((m.start(), m.end()))
        if not removable:
            break
        parts: list[str] = []
        last = 0
        for start, end in removable:
            parts.append(name[last:start])
            last = end
        parts.append(name[last:])
        name = " ".join(parts)
    return name


# Markers that may appear glued to normal words ("ConAirM1080",
# "4Kwebrip2160", "ExtendidaBD1080", "Terminator 2 4Krip2160"):
# split them off before looking for the cut point. Short ambiguous words
# (rip, aac, sub, esp...) are deliberately excluded ("Ripley", "Isaac",
# "Crespo" must survive).
_GLUED_MARKER_RE = re.compile(
    r"(?<=[A-Za-záéíóúñü])"
    r"(4k|8k|uhd|2160p?|1080p?|720p?|576p?|480p?|m\d{3,4}p?|bd\d{2,4}|"
    r"bluray|brrip|bdrip|bdremux|remux|web-?dl|web-?rip|hdtv|hdrip|dvdrip|"
    r"dvdscr|microhd?|mhd|nhd|x264|x265|h264|h265|hevc|vp9|xvid|divx|"
    r"hdr10?|atmos|truehd|eac3|ac3|dts-?hd?|flac|mp3|screener|hdcam|"
    r"camrip|telesync|telecine)",
    re.IGNORECASE,
)
_GLUED_AFTER_UHD_RE = re.compile(r"(?i)\b(4k|8k|uhd)(?=[a-z0-9])")
_GLUED_DIGITS_RE = re.compile(r"(?<=[A-Za-záéíóúñü])(\d{3,4}p?)(?![0-9])")

# First parts that are not separate words ("MacGyver", "BluRay" stay glued).
# Note: 2-letter particles (De, Di, Mc, O...) can never match _CAMEL_RE.
_CAMEL_KEEP = frozenset({"mac", "blu"})
_CAMEL_RE = re.compile(
    r"([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,})([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,})"
)


def _split_glued_words(name: str) -> str:
    """Split glued words ("ConAir" -> "Con Air", "pasaMary" -> "pasa Mary").

    Keeps "MacGyver"/"McClane" glued: the lowercase run before the capital
    is too short to be a standalone word there.
    """

    def _fix(match: re.Match) -> str:
        first, second = match.group(1), match.group(2)
        if first.lower() in _CAMEL_KEEP:
            return match.group(0)
        return f"{first} {second}"

    name = _CAMEL_RE.sub(_fix, name)
    # lowercase run (3+) + Capitalized word ("pasaMary", "algoPasa").
    name = re.sub(
        r"([a-záéíóúñü]{3,})([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2})",
        r"\1 \2",
        name,
    )
    # The X-Men franchise, glued or not ("XMenDías..." -> "X Men Días...").
    # The negative lookarounds keep "XMenudo"-style words glued.
    name = re.sub(
        r"(?<![A-Za-záéíóúñü])X[Mm]en(?![a-záéíóúñü])",
        "X Men",
        name,
    )
    return name


# Vocabulary for splitting fully-glued lowercase titles
# ("Yoyomismoyirene" -> "Yo yo mismo y Irene"). Deliberately WITHOUT words
# like "super"/"detective" so franchise singletons ("Superdetective") stay
# glued, and without short ambiguous fragments.
_GLUED_VOCAB = frozenset(
    {
        # Articles, prepositions, conjunctions
        "el", "la", "los", "las", "un", "una", "unos", "unas", "lo", "al",
        "del", "a", "ante", "bajo", "con", "contra", "de", "desde", "en",
        "entre", "hacia", "hasta", "para", "por", "segun", "sin", "sobre",
        "tras", "durante", "mediante", "via", "y", "e", "o", "u", "ni",
        "pero", "aunque", "porque", "pues", "como", "que", "si",
        # Pronouns, possessives, demonstratives
        "yo", "tu", "el", "ella", "ello", "nosotros", "vosotros", "ellos",
        "ellas", "me", "te", "se", "nos", "os", "les", "le", "mi", "mis",
        "tus", "su", "sus", "nuestro", "nuestra", "vuestro", "este", "esta",
        "estos", "estas", "ese", "esa", "esos", "esas", "aquel", "aquella",
        "esto", "eso", "aquello", "quien", "quienes", "cual", "cuales",
        "cuanto", "cuantos", "donde", "cuando",
        # Common verb forms
        "soy", "eres", "somos", "son", "era", "eran", "ser",
        "estoy", "estas", "esta", "estamos", "estan", "estar",
        "tengo", "tienes", "tiene", "tenemos", "tienen", "tener",
        "hay", "hago", "haces", "hace", "hacemos", "hacen", "hacer",
        "digo", "dices", "dice", "dicen", "decir",
        "voy", "vas", "vamos", "van",
        "veo", "ves", "vemos", "ven", "ver",
        "doy", "das", "damos", "dan", "dar",
        "sabe", "sabes", "saben", "saber",
        "quiero", "quieres", "quiere", "quieren", "querer",
        "puedo", "puedes", "puede", "pueden", "poder",
        "pongo", "pone", "ponen", "poner",
        "creo", "cree", "creen", "creer",
        "parece", "parecen", "sigue", "siguen", "seguir",
        "queda", "quedan", "quedar",
        "llama", "llaman", "llamo", "vive", "viven", "vivir",
        "muere", "mueren", "morir", "muerto", "muerta", "muertos",
        "mata", "matan", "matar", "corre", "corren", "correr",
        # People
        "hombre", "hombres", "mujer", "mujeres", "nino", "nina", "ninos",
        "ninas", "chico", "chica", "chicos", "chicas", "bebe",
        "padre", "madre", "padres", "hijo", "hija", "hijos", "hijas",
        "hermano", "hermana", "hermanos", "familia", "amigo", "amiga",
        "amigos", "amigas", "rey", "reina", "principe", "princesa",
        "senor", "senora", "doctor", "doctora", "capitan", "agente",
        "soldado", "guerrero", "heroe", "villano", "monstruo", "fantasma",
        "vampiro", "zombi", "robot", "amante",
        # World / things
        "vida", "muerte", "amor", "odio", "guerra", "paz", "noche",
        "dia", "dias", "manana", "tarde", "tiempo", "hora", "momento",
        "mundo", "tierra", "pais", "ciudad", "pueblo", "calle", "casa",
        "hogar", "puerta", "coche", "tren", "avion", "barco", "isla",
        "mar", "playa", "montana", "rio", "lago", "bosque", "desierto",
        "torre", "torres", "llama", "llamas", "papel", "anillo", "anillos",
        "galaxia", "mago", "magos",
        "cielo", "infierno", "sol", "luna", "estrella", "estrellas",
        "fuego", "agua", "aire", "sangre", "corazon", "alma", "cuerpo",
        "mente", "sueno", "suenos", "pesadilla", "sombra", "sombras",
        "luz", "oscuridad", "secreto", "secretos", "mentira", "verdad",
        "misterio", "historia", "historias", "leyenda", "aventura",
        "viaje", "camino", "destino", "futuro", "pasado", "presente",
        "origen", "origenes", "final", "finales", "principio", "regreso",
        "retorno", "venganza", "justicia", "honor", "gloria", "victoria",
        "batalla", "lucha", "juego", "juegos", "juguete", "fiesta",
        "boda", "navidad", "verano", "invierno", "primavera", "otono",
        "semana", "fin", "nombre", "nombres", "cosa", "cosas",
        # Adjectives
        "gran", "grande", "grandes", "pequeno", "pequena", "pequenos",
        "nuevo", "nueva", "nuevos", "nuevas", "viejo", "vieja", "viejos",
        "joven", "jovenes", "bueno", "buena", "buenos", "malo", "mala",
        "malos", "mejor", "mejores", "peor", "primero", "primera",
        "primer", "ultimo", "ultima", "ultimos", "unico", "unica",
        "solo", "sola", "solos", "mismo", "misma", "mismos", "mismas",
        "otro", "otra", "otros", "otras", "todo", "toda", "todos",
        "todas", "mucho", "mucha", "muchos", "poco", "poca", "cada",
        "tanto", "tanta", "tal", "rojo", "roja", "negro", "negra",
        "blanco", "blanca", "verde", "azul", "dorado", "dorada",
        "oscuro", "oscura", "eterno", "eterna", "infinito", "infinita",
        "imposible", "increible", "invisible", "invencible",
        "perdido", "perdida", "perdidos", "perdidas", "salvaje",
        "dulce", "feliz", "felices", "triste", "tristes", "loco", "loca",
        "rico", "rica", "pobre", "pobres", "vivo", "viva", "vivos",
        "falso", "falsa", "verdadero", "verdadera", "proximo", "proxima",
        # Adverbs
        "muy", "mas", "menos", "tan", "siempre", "nunca", "jamas",
        "hoy", "ayer", "aqui", "alli", "ahi", "asi", "bien", "mal",
        "casi", "ademas", "tambien", "tampoco", "encima", "debajo",
        "dentro", "fuera", "lejos", "cerca", "arriba", "abajo",
        "juntos", "juntas",
        # Release-shaped words
        "saga", "trilogia", "parte", "partes", "episodio", "capitulo",
        "temporada", "version", "pelicula", "peliculas", "cine",
        "estreno", "estrenos", "secuela", "precuela", "continuacion",
        # Numbers (words and roman numerals)
        "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete",
        "ocho", "nueve", "diez", "once", "doce", "trece", "catorce",
        "quince", "cien", "ciento", "mil", "millon",
        "ii", "iii", "iv", "vi", "vii", "viii", "ix", "xi", "xii",
        # Frequent English title words (releases mix languages)
        "the", "of", "and", "to", "for", "vs", "man", "men", "woman",
        "women", "boy", "boys", "girl", "girls", "child", "kids",
        "night", "nights", "day", "days", "dead", "death", "love",
        "life", "lives", "world", "worlds", "war", "wars", "home",
        "house", "story", "stories", "time", "end", "final", "lost",
        "last", "first", "full", "star", "stars", "red", "black",
        "white", "dark", "darkness", "new", "old", "young", "good",
        "bad", "big", "little", "great", "american", "secret",
        "secrets", "shadow", "shadows", "ghost", "ghosts", "vampire",
        "zombie", "zombies", "robot", "robots", "alien", "aliens",
        "monster", "monsters", "hero", "heroes", "soldier", "king",
        "queen", "doctor", "captain", "agent", "agents", "murder",
        "killer", "killers", "hate", "fire", "water", "blood",
        "heart", "soul", "dream", "dreams", "legend", "legends",
        "adventure", "journey", "future", "past", "return", "revenge",
        "justice", "honor", "glory", "game", "games", "wedding",
        "christmas", "summer", "winter", "name", "city", "street",
        "car", "island", "sea", "mountain", "sky", "sun", "moon",
    }
)
# One-letter words allowed inside glued segmentation.
_GLUED_SINGLES = frozenset({"a", "o", "u", "x", "y"})
# Accent folding (1:1 so slicing indices are preserved).
_ACCENT_MAP = str.maketrans(
    "áéíóúüñÁÉÍÓÚÜÑ",
    "aeiouunAEIOUUN",
)
_GLUED_MIN_LEN = 10
_GLUED_MAX_UNKNOWN_RATIO = 0.4
_GLUED_MIN_PIECES = 3


def _load_spanish_wordset() -> frozenset[str]:
    """Load system hunspell Spanish stems as an already-a-word oracle.

    Used to avoid splitting genuine single words ("eternamente",
    "medianoche") when segmenting glued runs. Missing dictionary ->
    empty set (segmentation falls back to its structural guards).

    Linux only: en Windows no hay /usr/share/hunspell (fase 2: diccionario
    embebido opcional). Retorna vacío sin tocar disco.
    """
    from core.platform_utils import is_windows

    if is_windows():
        return frozenset()
    for candidate in (
        "/usr/share/hunspell/es_ES.dic",
        "/usr/share/hunspell/es_MX.dic",
        "/usr/share/myspell/es_ES.dic",
    ):
        try:
            words: set[str] = set()
            with open(candidate, encoding="utf-8", errors="ignore") as handle:
                for lineno, line in enumerate(handle):
                    if lineno == 0 and line.strip().isdigit():
                        continue  # hunspell entry count header
                    stem = line.split("/", 1)[0].strip().lower()
                    if stem:
                        words.add(stem)
            if words:
                return frozenset(words)
        except OSError:
            continue
    return frozenset()


_SPANISH_WORDS = _load_spanish_wordset()
# Two-letter words after which an unknown residue is still plausible
# ("la casa de Papel"); other len-2 + unknown adjacencies ("ir Ene")
# mean the segmentation went wrong.
_GLUED_SAFE_BEFORE_UNKNOWN = frozenset({"de", "la", "el", "los", "las", "del", "al", "en"})


def _segment_glued(token: str) -> list[str] | None:
    """Split a fully-glued word run using the vocabulary ("Yoyomismoyirene"
    -> ["Yo", "yo", "mismo", "y", "Irene"]).

    Returns None when the token does not look segmentable: fewer than two
    known words, a known word shorter than 3 letters missing, too much
    unknown residue, or a tiny (<3 chars) unknown fragment.
    """
    if not token or len(token) < _GLUED_MIN_LEN or not token.isalpha():
        return None
    folded = token.translate(_ACCENT_MAP).lower()
    # Already a genuine word ("eternamente", "medianoche", "convivencias")
    # -> keep glued. hunspell only stores base forms, so also try the
    # singular when the token ends in a plural suffix.
    candidates = [folded]
    if folded.endswith("es") and len(folded) > 4:
        candidates.append(folded[:-2])
    if folded.endswith("s") and len(folded) > 3:
        candidates.append(folded[:-1])
    if any(c in _SPANISH_WORDS or c in _GLUED_VOCAB for c in candidates):
        return None
    n = len(folded)
    pieces: list[tuple[int, int, bool]] = []
    i = 0
    while i < n:
        match: tuple[int, int, bool] | None = None
        for j in range(min(n, i + 20), i, -1):
            word = folded[i:j]
            if word in _GLUED_VOCAB and (len(word) > 1 or word in _GLUED_SINGLES):
                match = (i, j, True)
                break
        if match is None:
            # Unknown residue (likely a proper noun): extend until a known
            # word of 3+ letters starts (or the end). Short matches like
            # the "en" inside "irene" must NOT cut the residue.
            j = i + 1
            while j < n:
                starts_known = False
                for k in range(min(n, j + 20), j, -1):
                    word = folded[j:k]
                    if len(word) >= 3 and word in _GLUED_VOCAB:
                        starts_known = True
                        break
                if starts_known:
                    break
                j += 1
            match = (i, j, False)
        pieces.append(match)
        i = match[1]

    known = [p for p in pieces if p[2]]
    unknown = [p for p in pieces if not p[2]]
    if len(pieces) < _GLUED_MIN_PIECES:
        return None
    if len(known) < 2:
        return None
    if not any(e - s >= 3 for s, e, _k in known):
        return None
    unknown_chars = sum(e - s for s, e, _k in unknown)
    if unknown and unknown_chars / n > _GLUED_MAX_UNKNOWN_RATIO:
        return None
    if any(e - s < 3 for s, e, _k in unknown):
        return None
    # An unknown chunk after a short word other than a safe connector
    # ("ir Ene") means a fragment was wrongly promoted to word.
    for pos, (start, _end, _k) in enumerate(pieces):
        if pos == 0 or pieces[pos][2]:
            continue
        prev_start, prev_end, _prev_k = pieces[pos - 1]
        prev_word = folded[prev_start:prev_end]
        if prev_end - prev_start == 2 and prev_word not in _GLUED_SAFE_BEFORE_UNKNOWN:
            return None

    words: list[str] = []
    for idx, (start, end, is_known) in enumerate(pieces):
        chunk = token[start:end]
        if is_known:
            words.append(chunk.lower())
        else:
            # Likely a proper noun ("Irene"): capitalize it.
            words.append(chunk[:1].upper() + chunk[1:].lower())
    words[0] = words[0][:1].upper() + words[0][1:]
    return words


def _is_generic_stem(stem: str) -> bool:
    stripped = stem.strip()
    low = stripped.lower()
    if not low or len(stripped) <= 1 or low in _GENERIC_STEMS:
        return True
    return bool(_GENERIC_STEM_RE.match(low))


def _resolve_source_name(path: Path) -> str:
    """Return the most meaningful name for a video: file stem, or a parent
    folder when the file stem is generic (CD1, VIDEO_TS, ...)."""
    stem = path.stem.strip()
    if not _is_generic_stem(stem):
        return stem
    for parent in path.parents:
        candidate = parent.name.strip()
        if candidate and not _is_generic_stem(candidate):
            return candidate
    return stem


def _smart_titlecase(text: str) -> str:
    """Produce natural Spanish display casing.

    - ALL-UPPER / all-lower text -> sentence case ("MEMORIA LETAL" ->
      "Memoria letal"), preserving short acronyms ("REC").
    - Sentence-case text ("El peque se va de marcha") -> untouched.
    - Other mixed text -> only repair a lowercase word that follows a
      capitalized one ("Tu a Londres..." keeps "yo"; proper nouns after
      names get fixed). Remaining proper-noun casing ("Steve jobs") is
      left for the TMDB canonical title to correct.
    """
    if not text:
        return text
    words = text.split()
    if not words:
        return text

    if text != text.lower() and text != text.upper():
        rest_lower = all(w == w.lower() for w in words[1:])
        if rest_lower:
            # Sentence case already ("Steve jobs", "El peque se va...").
            return text
        fixed = []
        for i, word in enumerate(words):
            if (
                word.islower()
                and len(word) > 2
                and word not in _MINOR_WORDS
                and i > 0
                and words[i - 1][:1].isupper()
            ):
                fixed.append(word[:1].upper() + word[1:])
            else:
                fixed.append(word)
        return " ".join(fixed)
    # ALL-UPPER or all-lower text -> sentence case, preserving short
    # acronyms ("REC", "III", "4K") and lone letters ("X men" -> "X Men").
    out: list[str] = []
    first_done = False
    for word in words:
        bare = word.strip("[]()")
        if bare.isupper() and len(bare) <= 4 and bare.isalpha():
            out.append(word)
            continue
        low = word.lower()
        if len(low) == 1 and low.isalpha() and low not in _MINOR_WORDS:
            out.append(low.upper())
            continue
        if not first_done and any(ch.isalpha() for ch in low):
            idx = next(k for k, ch in enumerate(low) if ch.isalpha())
            low = low[:idx] + low[idx].upper() + low[idx + 1 :]
            first_done = True
        out.append(low)
    return " ".join(out)


def parse_filename(filename: str | Path) -> tuple[str, int | None]:
    """Parse a release filename into ``(clean_title, year)``.

    The title contains only the human-readable name (no year, resolution,
    codec, language, edition or site tags); the year is returned separately
    so callers can show it and/or use it for TMDB searches.
    """
    path = Path(str(filename))
    raw = _resolve_source_name(path)

    name = _COMMA_TLD_RE.sub(".", raw)
    name = _DOMAIN_RE.sub(" ", name)
    # Year: first plausible 4-digit candidate once domains are gone
    # ("descargas2020.com" must not contribute its 2020), except when the
    # name itself STARTS with it ("1996 - Memoria Letal") -> then it is
    # both year and stripped prefix.
    year: int | None = None
    for m in _YEAR_RE.finditer(name):
        candidate = int(m.group(0))
        if 1900 <= candidate <= 2100:
            year = candidate
            break
    if year is None:
        # Fall back to the immediate parent folder ("Torrente 2.avi" inside
        # "Torrente 2 (2001)/"). Grandparents are library roots: ignored.
        for m in _YEAR_RE.finditer(path.parent.name):
            candidate = int(m.group(0))
            if 1900 <= candidate <= 2100:
                year = candidate
                break
    name = _strip_metadata_groups(name)
    # Split glued capitalized words ("ConAir" -> "Con Air", "BraveHeart" ->
    # "Brave Heart") except name particles ("McClane", "MacGyver", "DeNiro").
    name = _split_glued_words(name)
    # Split edition suffixes glued to a source marker ("BluRayRIP" ->
    # "BluRay RIP" so the cut below triggers). Safe: only after a marker,
    # so "Ripley"/"Trip"/"Stripes" are untouched.
    name = re.sub(
        r"(?i)(bluray|brrip|bdrip|web[\s\-]?dl|web[\s\-]?rip|hdtv|dvd[\s\-]?rip|microhd?|remux|tdt)(rip|raw)(?![a-z])",
        r"\1 \2",
        name,
    )
    # Split markers stuck to words ("ConAirM1080", "4Kwebrip2160").
    name = _GLUED_MARKER_RE.sub(r" \1", name)
    name = _GLUED_AFTER_UHD_RE.sub(r"\1 ", name)
    name = _GLUED_DIGITS_RE.sub(r" \1", name)

    # Leading year ("1996 - Memoria Letal") is a prefix, not a boundary.
    name = re.sub(r"^\s*(?:19|20)\d{2}\s*[-–_.:;|/\\]*\s*", " ", name)

    # Cut at the first hard-boundary marker (but never at position 0:
    # titles like "2001", "2012" or "Cam" must survive).
    cut = _CUT_RE.search(name)
    while cut is not None and cut.start() == 0:
        name = name[cut.end():]
        cut = _CUT_RE.search(name)
    if cut is not None:
        name = name[: cut.start()]

    # Glued words may survive the cut ("ConAir" from "ConAirM1080").
    name = _split_glued_words(name)

    # Episode markers (series files landing in movie folders and vice versa).
    name = EPISODE_PATTERN.sub(" ", name)

    tokens = [t for t in re.split(r"[\s._\-–—,:;|/\\+*~\"'!¡?¿]+", name) if t]
    # Drop stray brackets that survived (kept groups like "[REC]").
    tokens = [t.strip("[]()") for t in tokens]
    tokens = [t for t in tokens if t]
    kept = [t for t in tokens if t.lower() not in _SOFT_NOISE]
    # Fully-glued runs ("Yoyomismoyirene", "Díasdelfuturopasado"):
    # split them with the vocabulary before casing.
    segmented: list[str] = []
    for token in kept:
        pieces = _segment_glued(token)
        if pieces:
            segmented.extend(pieces)
        else:
            segmented.append(token)
    kept = segmented
    # A trailing частично... drop trailing numbers that look like leftovers
    # of tags is unsafe ("Terminator 2", "Malasaña 32"), so keep them all.
    title = _smart_titlecase(re.sub(r"\s+", " ", " ".join(kept)).strip(" -_."))

    if not title:
        fallback = re.sub(r"\s+", " ", re.sub(r"[._\-]+", " ", path.stem)).strip()
        title = fallback or path.name
    return title, year


def clean_title(filename: str) -> str:
    """Turn a video filename into a human readable title (no garbage tags)."""
    title, _year = parse_filename(filename)
    return title or Path(filename).name


def extract_year(filename: str) -> int | None:
    """Extract a 4-digit year from a filename, if present (e.g. 1900-2100)."""
    _title, year = parse_filename(filename)
    return year


def normalize_title(filename: str) -> str:
    """Extract a clean movie/series title from a filename.

    Removes year, resolution, codecs, release tags and common garbage,
    leaving just the human-readable title.
    """
    return clean_title(filename)


def is_episode(filename: str) -> bool:
    if EPISODE_PATTERN.search(filename):
        return True
    stem = Path(filename).stem
    if _NXN_RE.search(stem) or _CAP3_RE.search(stem):
        return True
    # "Show - 01 Episode title" style.
    return bool(re.search(r"\s+-\s+\d{1,2}(?:\s|[._]|$)", stem))


# ------------------------------------------------------------------
# Series episode parsing (Fase 3).
#
# Spanish scene releases mix several notations in the same library:
#   "friends.s01e01...", "Malcolm 1x04 Vergüenza...",
#   "Aida - 1x01 - Una nueva vida.mp4",
#   "House - Temporada 1 [HDTV][Cap.101]...",
#   "Fuller House 3x01 www.DivxTotaL.com.avi",
#   "Cosas de gemelas - 01 La nueva canguro.avi" (bare number),
#   "FH113 [www.newpct1.com].avi" (show code + S1E13),
#   "El_Principe_De_Bel-Air_1x01_El_Proyecto...avi".
# Season also comes from folders: temp1, t1, temporada2, "aida temp 9",
# "Friends - Temporada 1 COMPLETA [...]".
# ------------------------------------------------------------------

# "1x04" with boundaries. Underscores count as separators ("2x12_Eddie");
# resolutions ("1920x1080") never match (3-4 digit groups).
_NXN_RE = re.compile(r"(?<![A-Za-z0-9])(\d{1,2})[xX](\d{1,2})(?![A-Za-z0-9])", re.IGNORECASE)
# "Cap.101" / "Cap 113" / "Capitulo 5": 3 digits = S+EE absolute, 1-2 digits
# = episode number (season comes from the folder). Ranges ("Cap.201_224")
# describe season packs, never single files.
_CAP3_RE = re.compile(r"\b[Cc]ap(?:itulo|ítulo)?\.?\s*(\d{3,4})(?![\d_\-])", re.IGNORECASE)
_CAPN_RE = re.compile(r"\b[Cc]ap(?:itulo|ítulo)?\.?\s*(\d{1,2})(?!\d)", re.IGNORECASE)
# Compact "FH113" (show code + S1E13): letters + exactly 3 digits as the
# whole stem once groups/domains are gone.
_COMPACT_EP_RE = re.compile(r"^([A-Za-z]{1,6})(\d)(\d{2})$")
# Aspect ratios are never episodes ("movie 16x9", "film 4x3").
_ASPECT_PAIRS = frozenset({(16, 9), (4, 3), (21, 9), (32, 9), (16, 10), (5, 4)})
# "Cap.101_122" ranges describe season packs, never single episodes.
_CAP_RANGE_RE = re.compile(r"\b[Cc]ap\.?\s*\d{3,4}\s*[-_]\s*\d{3,4}\b")
_CAP_ANY_RE = re.compile(r"\b[Cc]ap(?:itulo|ítulo)?\.?\s*\d{1,4}\b")


def _is_aspect(season: int, episode: int) -> bool:
    return (season, episode) in _ASPECT_PAIRS
# Bare "Show - 01 Title" / "Show - 01. Title" and bare "01 Title".
_DASHED_NUM_RE = re.compile(r"^(.*?)\s+-\s+(\d{1,2})[\s.]+(.+)$")
_BARE_NUM_RE = re.compile(r"^(\d{1,2})\s+(.+)$")
# Trailing bare number with leading zero ("The Big Bang Theory 01"):
# show + episode. Unpadded numbers ("X-Men 3", "Terminator 2") are
# sequels/titles, never episodes.
_TRAILING_NUM_RE = re.compile(r"^(.*?)[\s._\-]+(0\d)$")
# Season references inside show names/folders.
_SEASON_WORD_RE = re.compile(
    r"[\s._\-(\[]*(?:temporada|temp|season)\s*\.?-?\s*(\d{1,2})\b[\s._\-)\]]*",
    re.IGNORECASE,
)
_SEASON_SHORT_RE = re.compile(r"(?:^|[\s._\-(\[])[tTsS]\s*\.?-?\s*(\d{1,2})(?:[\s._\-)\]]|$)")
# Trailing short uploader suffix in folder-derived names ("... - Pgg").
_UPLOADER_SUFFIX_RE = re.compile(r"\s+-\s+[A-Za-z]{2,4}\s*$")
# Query title for TMDB: drop trailing volume numbers ("... hollywood 1").
_SHOW_SEARCH_TRIM_RE = re.compile(
    r"\s+(?:\d{1,2}|[IVX]{1,4}|parte\s+\d{1,2}|vol(?:umen)?\.?\s*\d{1,2})$",
    re.IGNORECASE,
)


def _strip_season_words(text: str) -> str:
    """Remove season references ("Temporada 1", "temp2") from a show name."""
    text = _SEASON_WORD_RE.sub(" ", text)
    # Lone "t1"/"s2" tokens left over.
    text = re.sub(r"(?<![A-Za-z0-9])[tTsS]\s*(\d{1,2})(?![0-9])", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -_.")
    text = re.sub(r"\(\s*\)|\[\s*\]", "", text).strip()
    return text


def show_search_title(show: str) -> str:
    """Show name variant used for TMDB queries (no trailing volume number)."""
    return _SHOW_SEARCH_TRIM_RE.sub("", show).strip() or show


# Aliases ES <-> EN de una misma serie (clave ya normalizada -> canónica).
# Sin TMDB no hay forma de saber que "Hijos de la anarquía" y
# "Sons of Anarchy" son la misma obra: este mapa las fusiona en una
# única carpeta/grupo en Descargadas y en la biblioteca.
_SHOW_ALIASES = {
    "hijosdelaanarquia": "sonsofanarchy",
}


def _canonical_show_key(key: str) -> str:
    """Map a normalized key to its canonical alias (if any)."""
    try:
        return _SHOW_ALIASES.get(str(key or ""), str(key or ""))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/media_manager.py:_canonical_show_key fallo ignorado: %r", exc)
        return key


def show_key(show: str) -> str:
    """Normalized grouping key: accent-folded alphanumeric, lowercased.

    Applies :data:`_SHOW_ALIASES` so Spanish/English titles of the same
    series share one key (e.g. "Hijos de la anarquía" -> "sonsofanarchy").
    """
    folded = show.translate(_ACCENT_MAP).lower()
    key = re.sub(r"[^a-z0-9]+", "", folded)
    return _canonical_show_key(key)


def _clean_show_name(raw: str) -> str:
    """Clean a show-name candidate reusing the movie title pipeline."""
    name = _COMMA_TLD_RE.sub(".", raw)
    # Scene upload prefix ("2019-05-03_Danny_Aida - ...").
    name = re.sub(
        r"^\d{4}[-_]\d{2}[-_]\d{2}[-_\s]+[A-Za-záéíóúñü]{2,12}[-_]",
        " ",
        name,
    )
    name = _DOMAIN_RE.sub(" ", name)
    name = _strip_metadata_groups(name)
    name = _CAP_RANGE_RE.sub(" ", name)
    name = _CAP_ANY_RE.sub(" ", name)
    name = _UPLOADER_SUFFIX_RE.sub("", name)
    name = _strip_season_words(name)
    # Show names never carry quality tags: cut at the first marker
    # ("The Big Bang Theory 720p" -> "The Big Bang Theory").
    cut = _CUT_RE.search(name)
    if cut is not None and cut.start() > 0:
        name = name[: cut.start()]
    name = _split_glued_words(name)
    tokens = [t for t in re.split(r"[\s._\-–—,:;|/\\+*~\"'!¡?¿]+", name) if t]
    tokens = [t.strip("[]()") for t in tokens if t.strip("[]()")]
    kept = [t for t in tokens if t.lower() not in _SOFT_NOISE]
    return _smart_titlecase(re.sub(r"\s+", " ", " ".join(kept)).strip(" -_."))


def _season_from_folder(name: str) -> int | None:
    """Season number from a single folder name, if it carries one."""
    m = re.search(r"(?:temporada|temp|season)\s*\.?-?\s*(\d{1,2})\b", name, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"\s*[tTsS]\s*\.?-?\s*(\d{1,2})\s*", name)
    if m:
        return int(m.group(1))
    # Bare-number season folders ("6"); years are larger than any season.
    m = re.fullmatch(r"\s*(\d{1,2})\s*", name)
    if m and 1 <= int(m.group(1)) <= 30:
        return int(m.group(1))
    return None


def parse_episode(
    path: str | Path,
    root: str | Path | None = None,
    *,
    _resolved_root: Path | None = None,
    _resolved_parent: Path | None = None,
) -> dict[str, Any]:
    """Split a series file path into show/season/episode/episode-title.

    Returns {"show", "show_key", "season" (int|None), "episode" (int|None),
    "episode_title"}. Callers default a missing season to 1 and number
    episodes without one by order within their (show, season).
    """
    video_path = Path(str(path))
    stem = video_path.stem

    season: int | None = None
    episode: int | None = None
    show_raw: str | None = None
    ep_title_raw = ""

    m = EPISODE_PATTERN.search(stem)
    if m:
        season, episode = int(m.group(1)), int(m.group(2))
        show_raw = stem[: m.start()]
        ep_title_raw = stem[m.end():]
    else:
        # Spaced "1x04" is always an episode here (series context; the old
        # behaviour). Aspect ratios only confuse the glued variant below.
        m = _NXN_RE.search(stem)
        if m:
            season, episode = int(m.group(1)), int(m.group(2))
            show_raw = stem[: m.start()]
            ep_title_raw = stem[m.end():]
        else:
            # Glued "aida9x32" / "p11x01" (show stuck to the numbers), but
            # never aspect ratios ("rarbg16x9"). A 1-letter prefix ("p")
            # yields no usable show: folders take over below.
            m = re.search(r"([A-Za-záéíóúñü]+)(\d{1,2})[xX](\d{1,2})(?![\w])", stem)
            if m and not _is_aspect(int(m.group(2)), int(m.group(3))):
                season, episode = int(m.group(2)), int(m.group(3))
                show_raw = m.group(1)
                ep_title_raw = stem[m.end():]
            else:
                # Quality-embedded Cap code ("Friends720p701" -> Cap 701).
                m = re.search(r"(?i)(?:720p|1080p|2160p|480p|576p)\s*(\d{3})(?![\d])", stem)
                if m:
                    digits = m.group(1)
                    season, episode = int(digits[0]), int(digits[1:])
                    show_raw = stem[: m.start()]
                    ep_title_raw = ""
                else:
                    m = _CAP3_RE.search(stem)
                    if m:
                        digits = m.group(1)
                        if len(digits) == 3:
                            season, episode = int(digits[0]), int(digits[1:])
                        else:
                            season, episode = int(digits[:2]), int(digits[2:])
                        show_raw = stem[: m.start()]
                        ep_title_raw = stem[m.end():]
                    else:
                        cleaned = _strip_metadata_groups(_COMMA_TLD_RE.sub(".", stem))
                        cleaned = _DOMAIN_RE.sub(" ", cleaned).strip()
                        m = _COMPACT_EP_RE.match(re.sub(r"[\s._\-]+", "", cleaned))
                        if m:
                            season, episode = int(m.group(2)), int(m.group(3))
                            show_raw = None  # show code only: use folders
                        else:
                            m = _CAPN_RE.search(cleaned)
                            if m and not _CAP3_RE.search(cleaned):
                                episode = int(m.group(1))
                                show_raw = cleaned[: m.start()]
                                ep_title_raw = cleaned[m.end():]
                            else:
                                m = _DASHED_NUM_RE.match(cleaned)
                                if m:
                                    show_raw, episode = m.group(1), int(m.group(2))
                                    ep_title_raw = m.group(3)
                                else:
                                    m = _BARE_NUM_RE.match(cleaned)
                                    if m:
                                        episode = int(m.group(1))
                                        ep_title_raw = m.group(2)
                                        show_raw = None  # "01 Title": use folders
                                    else:
                                        m = _TRAILING_NUM_RE.match(cleaned)
                                        if m and m.group(1).strip():
                                            # "The Big Bang Theory 01": show + episode.
                                            show_raw, episode = m.group(1), int(m.group(2))
                                            ep_title_raw = ""

    # Season from the folder chain (innermost season-labelled folder wins).
    if root is not None:
        # _resolved_root/_resolved_parent: el escáner los pasa ya
        # resueltos (una vez por carpeta) para no re-resolver por
        # episodio; el resultado es idéntico al resolve() por fichero.
        stop = _resolved_root if _resolved_root is not None else Path(str(root)).resolve()
    else:
        stop = None
    folder_season: int | None = None
    folder_cap: tuple[int, int] | None = None
    folder_names: list[str] = []
    current = _resolved_parent if _resolved_parent is not None else video_path.parent.resolve()
    while True:
        # The library root itself is never a show/season candidate.
        if stop is not None and current == stop:
            break
        folder_names.append(current.name)
        found = _season_from_folder(current.name)
        if found is not None and folder_season is None:
            folder_season = found
        if folder_cap is None:
            # Single Cap.NNN only ("Cap.720"); _CAP3_RE already excludes
            # pack ranges ("Cap.101_122") via its lookahead.
            cap = _CAP3_RE.search(current.name)
            if cap:
                digits = cap.group(1)
                if len(digits) == 3:
                    folder_cap = (int(digits[0]), int(digits[1:]))
                else:
                    folder_cap = (int(digits[:2]), int(digits[2:]))
        if current.parent == current:
            break
        if stop is None and len(folder_names) >= 4:
            break
        current = current.parent
    if season is None:
        season = folder_season
    # Cap code from the folder ("ThBgBgThrproper615.avi" inside "[Cap.615]").
    if episode is None and folder_cap is not None:
        season, episode = folder_cap

    # Show name: filename prefix first, then folder chain. A 1-2 char
    # prefix ("p" from "p11x01") is junk: use the folders instead.
    show = ""
    if show_raw:
        if episode is not None:
            # Track-numbered prefix ("04 Cosas de casa" next to 8x04).
            show_raw = re.sub(r"^\d{1,2}[\s._\-]+", "", show_raw)
        show = _clean_show_name(show_raw)
        if len(show) <= 2:
            show = ""
    # Folder-chain candidate (innermost non-season folder wins). It is
    # the fallback when the filename gave no usable show, and it also
    # wins over a short all-caps/digit code prefix ("SOA 7x01..." inside
    # "Hijos de la anarquía/T7"): those codes are season-pack shorthand,
    # not the show title, and keeping them split T7 into a phantom
    # "SOA" series apart from T1-T6 (grouping requires keys of >= 4
    # chars to prefix-merge). Legit short titles keep the filename
    # candidate unless a longer folder name says otherwise.
    folder_show = ""
    for folder in folder_names:
        if _season_from_folder(folder) is not None and not _clean_show_name(
            _strip_season_words(folder)
        ):
            continue  # season-only folder ("temp1", "t10")
        candidate = _clean_show_name(folder)
        if candidate and len(candidate) > 2:
            folder_show = candidate
            break
    if not show:
        show = folder_show
    elif (
        folder_show
        and len(folder_show) > len(show)
        and len(show) <= 3
        and " " not in show
        and (show.isupper() or show.isdigit())
    ):
        show = folder_show
    if not show:
        show, _year = parse_filename(video_path)

    ep_title = ""
    # NOTE: only separators are stripped here; brackets must stay intact
    # so group removal still pairs them. A dummy extension is appended so
    # Path.stem never swallows the last word ("...de.Danny" -> "Danny" is
    # not an extension).
    cleaned_ep = ep_title_raw.strip(" ._-")
    if cleaned_ep:
        ep_title, _year = parse_filename(cleaned_ep + ".avi")
        # Leftover tags or digit/symbol soup mean there was no real
        # episode title ("HDTV XviD", "❤❤❤ 2656176761324751").
        if (
            _CUT_RE.search(ep_title)
            or _DOMAIN_RE.search(ep_title)
            or "[" in ep_title
            or "]" in ep_title
            or not re.search(r"[A-Za-záéíóúñü]{2,}", ep_title)
        ):
            ep_title = ""

    key = show_key(show) if show else ""
    return {
        "show": show,
        "show_key": key,
        "season": season,
        "episode": episode,
        "episode_title": ep_title,
    }


_LEADING_ARTICLE_RE = re.compile(r"^(the|el|la|los|las|un|una)(.+)$")


def _merge_show_key(key: str) -> str:
    """Grouping key merging article variants ("thebigbang" ~ "bigbang")."""
    m = _LEADING_ARTICLE_RE.match(key)
    if m and len(m.group(2)) >= 3:
        return m.group(2)
    return key


def _finalize_series_episodes(episodes: list[dict[str, Any]]) -> None:
    """Default missing seasons to 1 and attach display labels.

    Episodes without a number keep episode=None (films inside saga folders,
    specials): no invented numbering, they sort first and show just their
    title.
    """
    for ep in episodes:
        if ep.get("season") is None:
            ep["season"] = 1
        if not ep.get("show_key"):
            ep["show_key"] = show_key(str(ep.get("title") or ""))
        season = int(ep.get("season") or 1)
        number = ep.get("episode")
        parts: list[str] = []
        if number is not None:
            parts.append(f"S{season:02d}E{int(number):02d}")
        if ep.get("episode_title"):
            parts.append(str(ep["episode_title"]))
        ep["episode_label"] = " · ".join(parts) if parts else f"Temporada {season}"


def build_series_groups(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group flat episode dicts into one card-item per show.

    Merges article variants ("Big Bang" ~ "The Big Bang") via a merge key,
    prefix variants ("bigbang" ~ "bigbangtheory"), known ES<->EN aliases
    (via :func:`show_key`, e.g. "Hijos de la anarquía" ~ "Sons of Anarchy")
    and episodes sharing the same TMDB id (post-póster, títulos ya
    oficiales pero con claves antiguas distintas).
    """
    from collections import Counter

    by_key: dict[str, list[dict[str, Any]]] = {}
    for ep in episodes:
        if ep.get("kind") != "series":
            continue
        raw_key = str(ep.get("show_key") or show_key(str(ep.get("title") or "")))
        by_key.setdefault(_canonical_show_key(raw_key), []).append(ep)
    # TMDB ids per key (canonically resolved): same tmdb_id => same show
    # even when the normalized keys differ (ES/EN titles resolved separately).
    tmdb_by_key: dict[str, set[Any]] = {}
    for key, eps in by_key.items():
        ids: set[Any] = set()
        for e in eps:
            try:
                tid = e.get("tmdb_id")
            except AttributeError:
                tid = None
            if tid is not None:
                ids.add(tid)
        tmdb_by_key[key] = ids
    # Merge: same article-stripped key, or one key prefixing the other,
    # or shared tmdb_id.
    primary: dict[str, str] = {}

    def _root(k: str) -> str:
        seen: set[str] = set()
        while primary.get(k, k) != k and k not in seen:
            seen.add(k)
            k = primary[k]
        return k

    def _similar(a: str, b: str) -> bool:
        a_ids, b_ids = tmdb_by_key.get(a, set()), tmdb_by_key.get(b, set())
        if a_ids and b_ids and (a_ids & b_ids):
            return True
        a_merge, b_merge = _merge_show_key(a), _merge_show_key(b)
        if a_merge == b_merge:
            return True
        return (
            len(a_merge) >= 4
            and len(b_merge) >= 4
            and (a_merge.startswith(b_merge) or b_merge.startswith(a_merge))
        )

    keys = sorted(by_key, key=lambda k: (-len(by_key[k]), k))
    for key in keys:
        merged_into: str | None = None
        for other in keys:
            if other == key or other not in primary:
                continue
            if _similar(key, _root(other)):
                merged_into = _root(other)
                break
        primary[key] = merged_into or key

    grouped: dict[str, list[dict[str, Any]]] = {}
    for key, eps in by_key.items():
        grouped.setdefault(_root(key), []).extend(eps)

    shows: list[dict[str, Any]] = []
    for rep_key, eps in grouped.items():
        names = Counter(str(e.get("show") or e.get("title") or "") for e in eps)
        display = names.most_common(1)[0][0] if names else ""
        if not display:
            continue
        # Prefer the longest display name on ties (fuller title wins).
        top_count = names.most_common(1)[0][1]
        candidates = sorted({n for n, c in names.items() if c == top_count}, key=len, reverse=True)
        display = candidates[0]
        poster: str | None = None
        for e in eps:
            local = e.get("poster")
            if local and Path(str(local)).is_file() and "show_" not in str(local):
                poster = str(local)
                break
        if poster is None:
            poster = downloaded_show_poster(rep_key)
        if poster is None:
            # Merged groups (alias/tmdb_id) may keep the poster under any
            # of the original keys: try them all before giving up.
            try:
                member_keys = {
                    _canonical_show_key(
                        str(e.get("show_key") or show_key(str(e.get("title") or "")))
                    )
                    for e in eps
                    if isinstance(e, dict)
                }
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/media_manager.py:build_series_groups fallo ignorado: %r", exc)
                member_keys = set()
            for alt in sorted(member_keys):
                if alt == rep_key:
                    continue
                poster = downloaded_show_poster(alt)
                if poster is not None:
                    break
        if poster is None:
            for e in eps:
                local = e.get("poster")
                if local and Path(str(local)).is_file():
                    poster = str(local)
                    break
        seasons: dict[int, list[dict[str, Any]]] = {}
        for e in sorted(eps, key=lambda x: (int(x.get("season") or 1), int(x.get("episode") or 0))):
            seasons.setdefault(int(e.get("season") or 1), []).append(e)
        year = next((e.get("year") for e in eps if e.get("year") is not None), None)
        shows.append(
            {
                "id": f"show:{rep_key}",
                "kind": "series",
                "title": display,
                "show": display,
                "show_key": rep_key,
                "poster": poster,
                "year": year,
                "seasons": seasons,
                "episode_count": len(eps),
                "season_count": len(seasons),
            }
        )
    shows.sort(key=lambda s: str(s.get("title") or "").lower())
    return shows


def _as_text(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    return str(value)


def _as_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class MediaError(Exception):
    """Base class for media manager errors."""


class MediaHistoryError(MediaError):
    """Raised when the history file cannot be read or parsed."""


_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


def _local_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _LOCAL_LOCKS_GUARD:
        lock = _LOCAL_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCAL_LOCKS[key] = lock
        return lock


def _find_poster(video_path: Path) -> str | None:
    """Look for a poster next to the video, otherwise fall back to same-name image,
    or to a previously downloaded poster in MEDIA_POSTERS_DIR."""
    # Local poster names
    directory = video_path.parent
    for name in POSTER_NAMES:
        candidate = directory / name
        if candidate.is_file():
            return str(candidate)

    for suffix in (".jpg", ".jpeg", ".png"):
        candidate = video_path.with_suffix(suffix)
        if candidate.is_file():
            return str(candidate)

    # Fall back to previously downloaded poster in cache
    item_id = _build_id(video_path)
    return downloaded_poster(item_id)


@lru_cache(maxsize=8192)
def _stable_id_str(path_str: str) -> str:
    """ID estable para una ruta ya en texto (cacheado por cadena).

    ``Path.resolve()`` por registro dominaba el coste de
    ``get_history`` (medido: ~160 ms por 5000 entradas frente a
    ~9 ms del parse JSON — S1, auditoría 2026-12). La caché por
    cadena de entrada es segura salvo re-apuntado de symlinks en
    caliente (acotada a 8192; un reinicio recalcula todo).
    """
    abspath = str(Path(path_str).resolve()).lower()
    return hashlib.sha1(abspath.encode("utf-8")).hexdigest()[:ID_LENGTH]  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad


def _stable_id(video_path: Path) -> str:
    """Return a stable hash ID based on the lowercase absolute path.
    Unlike hash(), this works the same on every Python start."""
    return _stable_id_str(str(video_path))


def _build_id(video_path: Path) -> str:
    """Compat alias: same as _stable_id for backward reads."""
    return _stable_id(video_path)


def downloaded_poster(item_id: str) -> str | None:
    """Return the path to a previously downloaded poster, if any."""
    # Mismo confinamiento que el descargador: un id con separadores
    # jamás debe resolver fuera del directorio de pósters.
    import re as _re

    if not isinstance(item_id, str) or not _re.fullmatch(r"[A-Za-z0-9_-]+", item_id):
        return None
    candidate = Path(MEDIA_POSTERS_DIR) / f"{item_id}.jpg"
    try:
        if not candidate.resolve().is_relative_to(
            Path(MEDIA_POSTERS_DIR).resolve()
        ):
            return None
    except OSError:
        return None
    if candidate.is_file():
        return str(candidate)
    return None


def show_cache_key(show_key: str) -> str:
    """TMDB cache key for a whole series (shared by its episodes)."""
    return f"show:{show_key}"


def show_poster_path(show_key: str, base: str | Path | None = None) -> Path:
    """Deterministic poster file for a series, shared by its episodes."""
    digest = hashlib.sha1(f"show:{show_key}".encode("utf-8")).hexdigest()[:ID_LENGTH]  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad
    root = Path(base).expanduser() if base else Path(MEDIA_POSTERS_DIR)
    return root / f"show_{digest}.jpg"


def downloaded_show_poster(show_key: str, base: str | Path | None = None) -> str | None:
    """Return the path to a previously downloaded series poster, if any."""
    candidate = show_poster_path(show_key, base)
    if candidate.is_file():
        return str(candidate)
    return None


# ------------------------------------------------------------------
# TMDB canonical metadata cache (Fase 2 + P1).
#
# Maps stable item id -> {"tmdb_id","title","year","overview","rating",
# "genres","poster_url","updated_at"}. Lets the grid/history show the
# official TMDB title + details without hammering the API on every scan.
#
# Concurrencia P1 — orden obligatorio de adquisición (nunca inverso):
#   1. ``_TMDB_CACHE_LOCK`` (hilos del proceso)
#   2. ``file_lock`` sobre ``media_tmdb_cache.lock`` (procesos)
# La sección crítica abarca la operación completa de
# lectura-modificación-escritura. Este módulo nunca adquiere
# ``_persist_gate``, ``config_lock`` ni locks de historial dentro de la
# sección de caché; los llamantes (p. ej. ``poster_downloader`` vía
# ``run_if_generation_current``) mantienen ``_persist_gate`` por fuera,
# coherente con la jerarquía documentada en ``core/config_lock.py``.
# ------------------------------------------------------------------
_TMDB_CACHE_LOCK = threading.Lock()

_logger = logging.getLogger(__name__)

# Estado de la última lectura de disco: "unknown" | "ok" | "missing"
# | "corrupt" | "unreadable". Solo informativo + guarda de escritura:
# con "corrupt"/"unreadable" se rechaza el guardado para no destruir el
# original. Nunca se renombra, mueve ni borra el archivo corrupto.
_TMDB_CACHE_STATE: str = "unknown"
_TMDB_CACHE_DETAIL: str | None = None

# In-memory TMDB cache (Paso 1): the JSON file is parsed at most once and
# then reused while the process runs. Guarded by _TMDB_CACHE_LOCK together
# with a file signature (path + mtime + size) so external changes are
# picked up and no stale data survives a save.
_TMDB_MEMORY_CACHE: dict[str, Any] | None = None
_TMDB_MEMORY_STAT: tuple[int, int] | None = None
_TMDB_MEMORY_PATH: str | None = None


def _tmdb_cache_file() -> Path:
    return Path(MEDIA_TMDB_CACHE_FILE)


def _tmdb_cache_lock_file() -> Path:
    """Ruta del lock interproceso (misma convención que el historial)."""
    path = _tmdb_cache_file()
    return path.with_name(path.stem + ".lock")


@contextlib.contextmanager
def _tmdb_locked() -> Iterator[None]:
    """Sección crítica de caché: hilo -> proceso (orden obligatorio)."""
    path = _tmdb_cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    if os.name != "nt":
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
    with _TMDB_CACHE_LOCK:
        with file_lock(_tmdb_cache_lock_file()):
            yield


def _note_tmdb_cache_state(state: str, detail: str | None = None) -> None:
    """Registra el estado de lectura y avisa una vez por episodio."""
    global _TMDB_CACHE_STATE, _TMDB_CACHE_DETAIL
    previous = _TMDB_CACHE_STATE
    _TMDB_CACHE_STATE = state
    _TMDB_CACHE_DETAIL = detail
    if state in ("corrupt", "unreadable") and previous != state:
        _logger.warning("caché TMDB no legible (%s); se conserva el original", state)


def _read_tmdb_cache_file() -> tuple[dict[str, Any], str, str | None]:
    """Lee y clasifica el archivo sin usar ni tocar la memoria.

    Retorna ``(datos, estado, detalle)`` con estado en "ok" | "missing" |
    "corrupt" | "unreadable". El llamante debe mantener los bloqueos.
    Nunca escribe, renombra ni elimina el original.
    """
    path = _tmdb_cache_file()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, "missing", None
    except OSError as exc:
        return {}, "unreadable", f"{type(exc).__name__}: {exc}"
    if not raw.strip():
        return {}, "corrupt", "archivo vacío"
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        return {}, "corrupt", f"JSON no válido: {exc}"
    if not isinstance(data, dict):
        return {}, "corrupt", "la raíz no es un objeto"
    return data, "ok", None


def _load_tmdb_cache_unlocked() -> dict[str, Any]:
    """Fresh read of the TMDB cache file (one read + one JSON parse).

    Does not consult the in-memory cache. Callers must hold
    ``_TMDB_CACHE_LOCK`` (y ``file_lock`` en las rutas nuevas).
    Un archivo inexistente produce ``{}``; uno corrupto o ilegible
    también produce ``{}`` en memoria pero queda registrado en
    ``_TMDB_CACHE_STATE`` para que el guardado lo preserve.
    """
    data, state, detail = _read_tmdb_cache_file()
    _note_tmdb_cache_state(state, detail)
    return data


def _tmdb_cache_signature(path: Path) -> tuple[int, int] | None:
    """Cheap file identity check (no reads). ``None`` when stat fails."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _get_tmdb_cache_shared() -> dict[str, Any]:
    """Return the shared in-memory TMDB data, reloading only when needed.

    The file is re-read and re-parsed only when there is no usable memory
    copy (cold start, cleared cache, different file, changed file, or a
    file that appeared/disappeared). Callers must hold ``_TMDB_CACHE_LOCK``
    and ``file_lock`` (vía ``_tmdb_locked``).
    """
    global _TMDB_MEMORY_CACHE, _TMDB_MEMORY_STAT, _TMDB_MEMORY_PATH
    path = _tmdb_cache_file()
    key = str(path)
    signature = _tmdb_cache_signature(path)
    if (
        _TMDB_MEMORY_CACHE is not None
        and _TMDB_MEMORY_PATH == key
        and _TMDB_MEMORY_STAT == signature
    ):
        return _TMDB_MEMORY_CACHE
    data = _load_tmdb_cache_unlocked()
    _TMDB_MEMORY_CACHE = data
    _TMDB_MEMORY_STAT = signature
    _TMDB_MEMORY_PATH = key
    return data


def tmdb_cache_state() -> tuple[str, str | None]:
    """Estado de la última lectura de disco (diagnóstico, sin E/S)."""
    with _TMDB_CACHE_LOCK:
        return _TMDB_CACHE_STATE, _TMDB_CACHE_DETAIL


def _clear_tmdb_memory_cache() -> None:
    """Forget the in-memory TMDB data (test hook).

    The next query reloads from disk. Never touches the cache file.
    """
    global _TMDB_MEMORY_CACHE, _TMDB_MEMORY_STAT, _TMDB_MEMORY_PATH
    global _TMDB_CACHE_STATE, _TMDB_CACHE_DETAIL
    with _TMDB_CACHE_LOCK:
        _TMDB_MEMORY_CACHE = None
        _TMDB_MEMORY_STAT = None
        _TMDB_MEMORY_PATH = None
        _TMDB_CACHE_STATE = "unknown"
        _TMDB_CACHE_DETAIL = None


def _fsync_parent_dir(path: Path) -> None:
    """Best-effort fsync del directorio tras ``os.replace``.

    En Windows (o filesystems sin soporte) se omite silenciosamente:
    la escritura sigue siendo atómica, solo con menor garantía de
    durabilidad ante caída del SO.
    """
    from core.filelock import fsync_parent_dir

    fsync_parent_dir(path)


def get_tmdb_record(item_id: str) -> dict[str, Any] | None:
    """Return the cached TMDB record for a library item, if any.

    Reuses the in-memory cache; at most a cheap ``stat`` per call, no
    file reads or JSON parses while the file is unchanged. La lectura se
    realiza bajo ambos bloqueos para no observar un reemplazo a medias
    desde otro proceso (``os.replace`` es atómico, pero la firma + memoria
    deben actualizarse de forma coherente).
    """
    with _tmdb_locked():
        record = _get_tmdb_cache_shared().get(item_id)
    return dict(record) if isinstance(record, dict) else None


def _tmdb_cache_snapshot() -> dict[str, dict[str, Any]]:
    """Foto completa de la caché TMDB bajo una sola sección crítica.

    Para recorridos masivos (escaneo de biblioteca, historial): una
    adquisición de locks por recorrido en vez de una por registro
    (``get_tmdb_record`` adquiere hilo+proceso en cada llamada).
    Devuelve copias superficiales de los registros, igual que
    ``get_tmdb_record``. Ante cualquier fallo devuelve ``{}``: el
    llamante degrada a metadatos locales sin romper el recorrido.
    """
    try:
        with _tmdb_locked():
            data = _get_tmdb_cache_shared()
            return {
                str(key): dict(record)
                for key, record in list(data.items())
                if isinstance(record, dict)
            }
    except Exception as exc:  # pragma: no cover - degradación defensiva  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/media_manager.py:_tmdb_cache_snapshot fallo ignorado: %r", exc)
        return {}


def save_tmdb_record(item_id: str, record: dict[str, Any]) -> bool:
    """Persist a TMDB record for a library item (atomic write).

    Lectura-modificación-escritura completa bajo ambos bloqueos, con
    relectura del archivo bajo el lock antes de modificar: dos procesos
    que parten de snapshots distintos no pierden actualizaciones.
    Copy-on-write: la memoria compartida solo se reemplaza tras confirmar
    el archivo en disco. Retorna True si persistió, False si se rechazó
    (entrada inválida, caché corrupta/ilegible preservada, o fallo de
    E/S) sin lanzar y sin alterar el original.
    """
    if not item_id or not isinstance(record, dict):
        return False
    payload = dict(record)
    payload["updated_at"] = now_iso()
    with _tmdb_locked():
        path = _tmdb_cache_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            pass
        cache = _get_tmdb_cache_shared()
        if _TMDB_CACHE_STATE in ("corrupt", "unreadable"):
            _logger.warning(
                "caché TMDB no legible (%s); guardado omitido, original preservado",
                _TMDB_CACHE_STATE,
            )
            return False
        updated = dict(cache)
        updated[item_id] = payload
        try:
            text = json.dumps(updated, indent=2, ensure_ascii=False) + "\n"
        except (TypeError, ValueError):
            return False
        try:
            descriptor, temporary = tempfile.mkstemp(
                prefix=f".{path.name}.",
                suffix=".tmp",
                dir=str(path.parent),
            )
        except OSError:
            _logger.warning("caché TMDB: no se pudo crear el archivo temporal")
            return False
        try:
            try:
                with fdopen_owning(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError:
                _logger.warning("caché TMDB: fallo al escribir el archivo temporal")
                return False
            if os.name != "nt":
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
            try:
                os.replace(temporary, path)
            except OSError:
                _logger.warning("caché TMDB: fallo al reemplazar el archivo")
                return False
            _fsync_parent_dir(path.parent)
            if os.name != "nt":
                try:
                    path.chmod(0o600)
                except OSError:
                    pass
        finally:
            try:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            except OSError:
                pass
        global _TMDB_MEMORY_CACHE, _TMDB_MEMORY_STAT, _TMDB_MEMORY_PATH
        _TMDB_MEMORY_CACHE = updated
        _TMDB_MEMORY_STAT = _tmdb_cache_signature(path)
        _TMDB_MEMORY_PATH = str(path)
        return True


def apply_tmdb_record(item: dict[str, Any], record: dict[str, Any]) -> bool:
    """Overlay cached/fresh TMDB data onto a library item dict.

    Returns True when the displayed title changed.
    """
    if not isinstance(record, dict):
        return False
    before = item.get("title", "")
    official = str(record.get("title") or "").strip()
    if official:
        item["title"] = official
    if record.get("year") is not None:
        try:
            item["year"] = int(record["year"])
        except (TypeError, ValueError):
            pass
    for key in ("overview", "rating", "genres", "tmdb_id"):
        if record.get(key) is not None:
            item[key] = record[key]
    return bool(official) and item.get("title", "") != before


class _ScanCancelled(Exception):
    """El escaneo se canceló cooperativamente (requestInterruption)."""


class _ScanError(Exception):
    """Fallo fatal del escaneo (Fase 1, F2).

    ``code``: "missing" (no existe) | "not_dir" (no es carpeta) |
    "unreadable" (no se puede leer ni el primer nivel) |
    "permission" (sin permiso) | "io" (error de E/S).
    ``public_message`` ya está saneado para la UI: solo el nombre base
    de la carpeta, nunca rutas absolutas ni trazas.
    """

    def __init__(self, code: str, public_message: str):
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message


#: Prefijo que distingue un escaneo parcial (resultados válidos pero con
#: subdirectorios ilegibles) de un error fatal. Viaja en
#: ``MediaScanThread.results[2]`` y en la señal ``scan_completed``.
PARTIAL_PREFIX = "partial:"


def _scan_public_name(folder: Path) -> str:
    """Nombre base seguro para mensajes (sin rutas absolutas)."""
    try:
        name = folder.name or str(folder)
    except OSError:
        name = "la carpeta"
    return name or "la carpeta"


def _build_mark_record(
    path: str,
    title: str,
    kind: str,
    *,
    progress_ms: int | None = None,
    duration_ms: int | None = None,
    watched_at: str | None = None,
    year: int | None = None,
    subtitle: str | None = None,
    restart: bool = False,
) -> dict[str, Any]:
    """Registro de historial normalizado (misma forma que mark_watched)."""
    record: dict[str, Any] = {
        "path": path,
        "title": title,
        "kind": kind,
        "progress_ms": _as_optional_int(progress_ms) or 0,
        "duration_ms": _as_optional_int(duration_ms),
        "watched_at": watched_at or now_iso(),
    }
    parsed_year = _as_optional_int(year)
    if parsed_year is not None:
        record["year"] = parsed_year
    if subtitle:
        record["subtitle"] = str(subtitle)
    if restart:
        record["restart"] = True
    return record


def _apply_mark_record(
    items: list[dict[str, Any]], record: dict[str, Any]
) -> dict[str, Any]:
    """Aplica un registro sobre ``items`` in-place; devuelve el resultado.

    Misma semántica histórica de ``mark_watched`` (anti-guardado-vacío
    R2 y limpieza de la marca restart en guardados normales).
    """
    path = record.get("path")
    new_progress = _as_optional_int(record.get("progress_ms")) or 0
    new_duration = _as_optional_int(record.get("duration_ms"))
    restart = bool(record.get("restart"))
    for existing in items:
        if existing.get("path") == path:
            if new_progress == 0 and new_duration is None:
                old_progress = _as_optional_int(existing.get("progress_ms")) or 0
                if old_progress > 0:
                    record["progress_ms"] = old_progress
                    record["duration_ms"] = _as_optional_int(
                        existing.get("duration_ms")
                    )
            if not restart and not (new_progress == 0 and new_duration is None):
                # Un guardado normal rehabilita el resume: la
                # marca de Detener solo vive hasta la reapertura.
                # El guardado vacío inicial (0, None) no la toca:
                # aún no hay reproducción nueva que reanudar.
                existing.pop("restart", None)
            existing.update(record)
            return dict(existing)
    items.insert(0, record)
    return dict(record)


def _prune_history_items(items: list[dict[str, Any]]) -> None:
    """Poda acotada (Fase 1): conserva las HISTORY_MAX_ENTRIES más
    recientes por watched_at; solo actúa al superar el tope."""
    try:
        if len(items) > HISTORY_MAX_ENTRIES:
            items.sort(
                key=lambda r: str(r.get("watched_at") or ""),
                reverse=True,
            )
            del items[HISTORY_MAX_ENTRIES:]
    except Exception as exc:  # noqa: BLE001 - la poda nunca rompe el guardado
        _logger.debug("core/media_manager.py:_prune_history_items fallo ignorado: %r", exc)


class MediaManager:
    """Scan a media folder and keep a JSON watch history."""

    def __init__(self, history_path: Path | str | None = None):
        self.path = Path(history_path) if history_path is not None else Path(MEDIA_HISTORY_FILE)
        self._thread_lock = _local_lock(self.path)
        # Cola de guardados en fondo (S2): el worker aplica los
        # mark_watched encolados por lotes (un solo rewrite+fsync por
        # lote) fuera del hilo GUI. Ver queue_mark_watched.
        self._save_pending: list[dict[str, Any]] = []
        self._save_cond = threading.Condition()
        self._save_event = threading.Event()
        self._save_thread: threading.Thread | None = None
        self._save_stop = False
        self._save_applying = False

    # ------------------------------------------------------------------
    # History low level IO
    # ------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self):
        from core.platform_utils import is_windows as _is_win

        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not _is_win():
            try:
                self.path.parent.chmod(0o700)
            except OSError:
                pass

        with self._thread_lock:
            with file_lock(self.path.with_name(self.path.stem + ".lock")):
                yield

    def _read_unlocked(self, repair: bool = False) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_document()

        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise MediaHistoryError(f"No se pudo leer media_history.json: {exc}") from exc

        if not raw.strip():
            return self._empty_document()

        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise MediaHistoryError(f"media_history.json no es un JSON válido: {exc}") from exc

        if not isinstance(document, dict) or not isinstance(document.get("items"), list):
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise MediaHistoryError("media_history.json no tiene el formato esperado.")

        items = [item for item in document["items"] if isinstance(item, dict)]
        return {
            "version": _as_optional_int(document.get("version")) or HISTORY_VERSION,
            "updated_at": _as_text(document.get("updated_at")) or now_iso(),
            "items": items,
        }

    def _write_unlocked(self, document: dict[str, Any]) -> None:
        payload = json.dumps(
            {
                "version": HISTORY_VERSION,
                "updated_at": now_iso(),
                "items": document.get("items", []),
            },
            indent=2,
            ensure_ascii=False,
        ) + "\n"

        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with fdopen_owning(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            from core.platform_utils import is_windows as _is_win2

            if not _is_win2():
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
            os.replace(temporary, self.path)
            if not _is_win2():
                try:
                    self.path.chmod(0o600)
                except OSError:
                    pass
        finally:
            try:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            except OSError:
                pass

    def _backup_corrupt_unlocked(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}")
        try:
            os.replace(self.path, backup)
            from core.platform_utils import is_windows as _is_win3

            if not _is_win3():
                try:
                    backup.chmod(0o600)
                except OSError:
                    pass
            return backup
        except OSError as exc:
            raise MediaHistoryError(f"No se pudo respaldar media_history.json: {exc}") from exc

    def _mutate(self, function):
        with self._locked():
            document = self._read_unlocked(repair=True)
            result = function(document["items"])
            self._write_unlocked(document)
            return result

    @staticmethod
    def _empty_document() -> dict[str, Any]:
        return {"version": HISTORY_VERSION, "updated_at": now_iso(), "items": []}

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------
    def scan_folder(
        self,
        folder: str | Path,
        on_progress=None,
        kind: str | None = None,
        is_cancelled=None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Walk ``folder`` looking for video files and return (movies, series).

        ``is_cancelled`` es un predicado opcional sin argumentos (p. ej.
        ``QThread.isInterruptionRequested``): se consulta periódicamente y,
        si devuelve True, se aborta lanzando :class:`_ScanCancelled` sin
        emitir resultados parciales. Sin predicado el comportamiento no
        cambia.

        ``kind`` fuerza cada archivo encontrado a un tipo específico ("movie" o
        "series"), ignorando el detector por nombre de archivo ``is_episode``.
        Si es ``None``, se mantiene la detección normal de episodios.

        Fase 1 (F2): la carpeta inexistente / no-carpeta / ilegible lanza
        :class:`_ScanError` (no se confunde con carpeta vacía, que retorna
        ``([], [])``). Los subdirectorios ilegibles no descartan lo válido:
        se conservan los resultados y el llamante puede consultar el
        informe con :meth:`scan_folder_with_report`.
        """
        movies, series, _report = self.scan_folder_with_report(
            folder, on_progress=on_progress, kind=kind,
            is_cancelled=is_cancelled,
        )
        return movies, series

    def scan_folder_with_report(
        self,
        folder: str | Path,
        on_progress=None,
        kind: str | None = None,
        is_cancelled=None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        """Como :meth:`scan_folder` más informe ``report`` (Fase 1, F2).

        ``report``: ``{"partial": bool, "error_count": int,
        "errors": [mensajes públicos sin rutas absolutas],
        "files_seen": int}``. ``partial`` es True cuando hubo
        subdirectorios ilegibles pero se conservaron resultados válidos.
        El caso fatal (nada legible) lanza :class:`_ScanError`.
        """
        root = Path(folder).expanduser()
        short = _scan_public_name(root)
        if not root.exists():
            raise _ScanError("missing", f"«{short}» ya no existe o no es accesible.")
        if not root.is_dir():
            raise _ScanError("not_dir", f"«{short}» no es una carpeta válida.")
        try:
            probe = os.access(str(root), os.R_OK | os.X_OK)
        except OSError:
            probe = False
        if not probe:
            raise _ScanError("permission", f"Sin permiso de lectura en «{short}».")

        history_by_path = {
            str(record.get("path")): record
            for record in self._history_records()
        }

        # Recorrido masivo: una sola foto de la caché TMDB y memos por
        # carpeta/serie (los episodios comparten directorio y registro
        # de serie; antes eran ~2 locks + ~10 stat por capítulo).
        tmdb_snapshot = _tmdb_cache_snapshot()
        _root_resolved = root.resolve()
        _show_record_memo: dict[str, dict[str, Any] | None] = {}
        _folder_poster_cache: dict[str, str | None] = {}
        _resolved_dir_cache: dict[str, str] = {}

        movies: list[dict[str, Any]] = []
        series: list[dict[str, Any]] = []
        files_seen = 0
        partial_errors: list[str] = []

        def _on_walk_error(exc: OSError) -> None:
            # os.walk delega aquí los directorios ilegibles: se registran
            # con el nombre base (sin rutas absolutas) y el escaneo continúa.
            try:
                culprit = getattr(exc, "filename", "") or ""
                base = Path(str(culprit)).name if culprit else short
            except OSError:
                base = short
            partial_errors.append(f"no se pudo leer «{base or short}»")

        for directory, _, files in os.walk(root, onerror=_on_walk_error):
            if is_cancelled is not None and is_cancelled():
                raise _ScanCancelled()
            try:
                for name in sorted(files):
                    files_seen += 1
                    if (
                        is_cancelled is not None
                        and files_seen % 200 == 0
                        and is_cancelled()
                    ):
                        raise _ScanCancelled()
                    video_path = Path(directory) / name
                    if video_path.suffix.lower() not in VIDEO_EXTENSIONS:
                        if on_progress is not None and files_seen % 200 == 0:
                            on_progress(files_seen, len(movies), len(series))
                        continue
                    # Descargas incompletas (eMule/gestores): nunca entran
                    # en la biblioteca ni en Descargadas.
                    try:
                        _low = name.lower()
                        if _low.endswith((".part", ".tmp", ".!ut", ".bc!")):
                            continue
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        _logger.debug("core/media_manager.py:<módulo> fallo ignorado: %r", exc)

                    # Póster e id con memo por carpeta. El id resultante
                    # es idéntico a _stable_id (mismo hash de la ruta
                    # resuelta): los ficheros que *son* symlink usan la
                    # ruta completa; el resto reutiliza el resolve() del
                    # directorio. El fallback a póster descargado reusa
                    # el id ya calculado (antes se resolvía dos veces).
                    _dir_key = str(directory)
                    if _dir_key not in _folder_poster_cache:
                        _folder_poster_found: str | None = None
                        for _pname in POSTER_NAMES:
                            _candidate = Path(directory) / _pname
                            if _candidate.is_file():
                                _folder_poster_found = str(_candidate)
                                break
                        _folder_poster_cache[_dir_key] = _folder_poster_found
                    poster = _folder_poster_cache[_dir_key]
                    if poster is None:
                        for _suffix in (".jpg", ".jpeg", ".png"):
                            _candidate = video_path.with_suffix(_suffix)
                            if _candidate.is_file():
                                poster = str(_candidate)
                                break
                    if video_path.is_symlink():
                        item_id = _stable_id(video_path)
                    else:
                        if _dir_key not in _resolved_dir_cache:
                            _resolved_dir_cache[_dir_key] = str(
                                Path(directory).resolve()
                            )
                        _resolved_path = str(
                            Path(_resolved_dir_cache[_dir_key]) / name
                        )
                        item_id = hashlib.sha1(  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad
                            _resolved_path.lower().encode("utf-8")
                        ).hexdigest()[:ID_LENGTH]
                    if poster is None:
                        poster = downloaded_poster(item_id)
                    record = history_by_path.get(str(video_path))

                    # Solo "movie"/"series" fuerzan el tipo; cualquier otro
                    # valor (p. ej. "movies" en plural o "") se ignora y se
                    # autodetecta por nombre (is_episode). Sin esto, un kind
                    # inválido caía en series por la rama else de abajo.
                    forced_kind = kind if kind in ("movie", "series") else None
                    if forced_kind is not None:
                        detected_kind = forced_kind
                    else:
                        detected_kind = "series" if is_episode(name) else "movie"

                    clean_name, parsed_year = parse_filename(video_path)

                    item = {
                        "id": item_id,
                        "path": str(video_path),
                        "title": clean_name,
                        "kind": detected_kind,
                        "folder": video_path.parent.name or str(root),
                        "poster": poster,
                        "year": parsed_year,
                        "progress_ms": _as_optional_int(record.get("progress_ms")) if record else None,
                        "duration_ms": _as_optional_int(record.get("duration_ms")) if record else None,
                        "watched_at": record.get("watched_at") if record else None,
                    }

                    if detected_kind == "series":
                        if _dir_key not in _resolved_dir_cache:
                            _resolved_dir_cache[_dir_key] = str(
                                Path(directory).resolve()
                            )
                        parsed = parse_episode(
                            video_path,
                            root,
                            _resolved_root=_root_resolved,
                            _resolved_parent=Path(_resolved_dir_cache[_dir_key]),
                        )
                        item["show"] = parsed["show"] or clean_name
                        item["show_key"] = parsed["show_key"] or show_key(clean_name)
                        item["season"] = parsed["season"]
                        item["episode"] = parsed["episode"]
                        item["episode_title"] = parsed["episode_title"]
                        item["title"] = item["show"]

                    # Si TMDB ya resolvió este archivo (o su serie), mostrar
                    # el título oficial y sus datos sin consultar la red.
                    cached = tmdb_snapshot.get(item_id)
                    if cached:
                        apply_tmdb_record(item, cached)
                    elif detected_kind == "series" and item.get("show_key"):
                        _show_key_str = str(item["show_key"])
                        if _show_key_str not in _show_record_memo:
                            _show_record_memo[_show_key_str] = tmdb_snapshot.get(
                                show_cache_key(_show_key_str)
                            )
                        show_cached = _show_record_memo[_show_key_str]
                        if show_cached:
                            apply_tmdb_record(item, show_cached)
                            if not item.get("poster"):
                                show_poster = downloaded_show_poster(str(item["show_key"]))
                                if show_poster:
                                    item["poster"] = show_poster
                    if detected_kind == "series":
                        # title == show name for episodes (official if known).
                        item["show"] = item.get("title", item.get("show"))

                    if detected_kind == "movie":
                        movies.append(item)
                    else:
                        series.append(item)
            except OSError:
                # Fichero ilegible a mitad del escaneo: no se descarta lo
                # válido; se cuenta como parcial con nombre base (sin rutas).
                try:
                    culprit = Path(directory) / name
                    base = culprit.name or short
                except OSError:
                    base = short
                partial_errors.append(f"no se pudo leer «{base}»")
                continue

            if on_progress is not None:
                on_progress(files_seen, len(movies), len(series))

        # Nada legible y hubo errores: fatal (no confundir con vacía).
        if not movies and not series and partial_errors:
            first = partial_errors[0]
            raise _ScanError("io", first)

        _finalize_series_episodes(series)

        movies.sort(key=lambda item: (item["folder"].lower(), item["title"].lower()))
        def _series_order(item: dict[str, Any]) -> tuple:
            episode = item.get("episode")
            return (
                str(item.get("show") or item.get("title") or "").lower(),
                int(item.get("season") or 1),
                int(episode) if episode is not None else 10**6,
                str(item.get("path") or ""),
            )

        series.sort(key=_series_order)
        report = {
            "partial": bool(partial_errors and (movies or series)),
            "error_count": len(partial_errors),
            "errors": list(partial_errors[:5]),
            "files_seen": files_seen,
        }
        return movies, series, report

    # ------------------------------------------------------------------
    # History API
    # ------------------------------------------------------------------
    def _history_records(self) -> list[dict[str, Any]]:
        # S2: toda lectura ve los guardados encolados ya aplicados
        # (flush sin pendientes = no-op inmediato; el worker aplica
        # por lotes en ~decenas de ms). Sin esto, un resume/stats
        # podría leer un progreso obsoleto tras un guardado reciente.
        # Espera ACOTADA (1 s): con un disco colgado, esperar los 10 s
        # por defecto congelaba el hilo GUI en cada lectura; al vencer
        # se lee tal cual (el guardado sigue vivo en la cola del
        # worker y la siguiente lectura ya lo verá).
        self.flush_pending_saves(timeout_s=1.0)
        try:
            return self._read_unlocked(repair=True).get("items", [])
        except MediaHistoryError:
            return []

    def get_history(self, limit: int = 200) -> list[dict[str, Any]]:
        """Return history entries ordered by most recent first.

        Entries are overlaid with cached TMDB titles so old rows also show
        the official name once posters/details have been downloaded.

        S1 (auditoría 2026-12): se ordena y recorta ANTES del overlay
        TMDB (el overlay no afecta a la clave de ordenación), así un
        ``limit`` pequeño no paga el recorrido completo. Los ids se
        calculan vía la caché de ``_stable_id_str``.
        """
        records = self._history_records()
        records.sort(
            key=lambda record: record.get("watched_at") or "",
            reverse=True,
        )
        records = records[: max(0, int(limit))]
        if not records:
            return records
        # Una foto TMDB para el tramo devuelto (antes: lock por registro).
        _tmdb_snapshot = _tmdb_cache_snapshot()
        for record in records:
            path = record.get("path")
            if not path:
                continue
            try:
                cached = _tmdb_snapshot.get(_stable_id(Path(str(path))))
            except OSError:
                cached = None
            if cached:
                official = str(cached.get("title") or "").strip()
                if official:
                    record["title"] = official
                if cached.get("year") is not None:
                    record["year"] = cached["year"]
        return records

    def history_paths(self, limit: int = HISTORY_MAX_ENTRIES) -> set[str]:
        """Rutas del historial sin overlay TMDB (barato: parse + strings).

        Para consumidores que solo necesitan el conjunto de rutas
        (marcas de visto en Ocio): antes pagaban el recorrido completo
        de ``get_history`` (overlay + ids) solo para extraer ``path``.
        """
        try:
            records = self._history_records()
        except Exception:  # noqa: BLE001 - degradar a vacío, nunca lanzar
            return set()
        records.sort(
            key=lambda record: record.get("watched_at") or "",
            reverse=True,
        )
        return {
            str(r.get("path") or "")
            for r in records[: max(0, int(limit))]
        }

    def mark_watched(
        self,
        path: str,
        title: str,
        kind: str,
        *,
        progress_ms: int | None = None,
        duration_ms: int | None = None,
        watched_at: str | None = None,
        year: int | None = None,
        subtitle: str | None = None,
        restart: bool = False,
    ) -> dict[str, Any]:
        """Insert or update a watch history entry.

        ``subtitle`` holds the episode label for series ("S01E03 · Title")
        so history rows distinguish episodes of the same show.

        R2: a vacuous open ``(progress 0, no duration)`` never destroys a
        valid saved progress. Reopening a video resolves its resume first;
        when the lookup yields nothing (stale flag, unknown file, finished
        video) the player still emits an initial ``(0, None)`` save. That
        save refreshes recency/metadata but keeps the previous
        ``progress_ms``/``duration_ms`` so resume keeps working. Explicit
        restarts carry a known duration ``(0, known)`` and still reset.
        Deliberate wipes use :meth:`clear_history`/:meth:`delete_history_entry`.

        ``restart=True`` (Detener expreso, Fase 1): persiste la marca
        ``restart`` en el registro para que la siguiente apertura
        empiece de cero incluso tras reiniciar la app. Cualquier
        guardado normal posterior la elimina (el contenido vuelve a
        ser reanudable desde el progreso que genere).
        """
        record = _build_mark_record(
            path, title, kind,
            progress_ms=progress_ms, duration_ms=duration_ms,
            watched_at=watched_at, year=year, subtitle=subtitle,
            restart=restart,
        )

        def mutation(items: list[dict[str, Any]]) -> dict[str, Any]:
            result = _apply_mark_record(items, record)
            _prune_history_items(items)
            return result

        return self._mutate(mutation)

    # -- Guardados en segundo plano (S2) --------------------------------
    # mark_watched síncrono reescribe el JSON entero + fsync (~28 ms
    # con 5000 entradas): en el hilo GUI cada ≥7 s de reproducción
    # era un hitch visible. La cola conserva el ORDEN de llegada
    # (sin coalescing: fusionar dos guardados de la misma ruta antes
    # de aplicar el primero rompería la protección anti-vacío R2) y
    # el worker aplica el lote con UN solo _mutate. Las lecturas
    # críticas deben llamar flush_pending_saves() antes de leer;
    # _history_records ya lo hace por defecto.

    def queue_mark_watched(
        self,
        path: str,
        title: str,
        kind: str,
        *,
        progress_ms: int | None = None,
        duration_ms: int | None = None,
        watched_at: str | None = None,
        year: int | None = None,
        subtitle: str | None = None,
        restart: bool = False,
    ) -> None:
        """Encola un guardado de progreso sin bloquear al llamante."""
        record = _build_mark_record(
            path, title, kind,
            progress_ms=progress_ms, duration_ms=duration_ms,
            watched_at=watched_at, year=year, subtitle=subtitle,
            restart=restart,
        )
        with self._save_cond:
            self._save_pending.append(record)
            if self._save_thread is None or not self._save_thread.is_alive():
                self._save_stop = False
                self._save_thread = threading.Thread(
                    target=self._save_worker_loop,
                    name="media-history-saves",
                    daemon=True,
                )
                self._save_thread.start()
        self._save_event.set()

    def _apply_mark_records(self, records: list[dict[str, Any]]) -> int:
        def mutation(items: list[dict[str, Any]]) -> int:
            for record in records:
                _apply_mark_record(items, record)
            _prune_history_items(items)
            return len(records)

        return self._mutate(mutation)

    def _apply_mark_records_with_retry(self, records: list[dict[str, Any]]) -> int:
        """Aplica el lote con reintentos cortos ante fallos transitorios.

        Un USB extraído a medias o un disco que parpadea no deben
        costar el progreso: 3 intentos con backoff antes de rendirse
        (el llamante reencola el lote si aun así falla).
        """
        attempts = 0
        while True:
            try:
                return self._apply_mark_records(records)
            except Exception:
                attempts += 1
                if attempts >= 3:
                    raise
                time.sleep(0.15 * attempts)

    def _save_worker_loop(self) -> None:
        while True:
            self._save_event.wait()
            self._save_event.clear()
            with self._save_cond:
                if self._save_stop and not self._save_pending:
                    return
                batch = list(self._save_pending)
                self._save_pending.clear()
                self._save_applying = True
            try:
                if batch:
                    self._apply_mark_records_with_retry(batch)
            except Exception as exc:  # noqa: BLE001 - el worker nunca muere
                # Lote no aplicado ni con reintentos: NO se descarta.
                # Vuelve al frente de la cola (conserva el orden de
                # llegada) y se reintentará en el siguiente ciclo: un
                # disco caído retrasa el guardado, no lo pierde. El
                # aviso va a warning (fallo accionable: USB extraído,
                # disco lleno), no a debug invisible en producción.
                _logger.warning(
                    "guardado en fondo falló (%s); lote reencolado",
                    type(exc).__name__,
                )
                with self._save_cond:
                    self._save_pending[0:0] = batch
                # Enfriamiento: sin pausa, un disco muerto haría girar
                # el worker reintentando sin parar.
                time.sleep(2.0)
                self._save_event.set()
            finally:
                with self._save_cond:
                    self._save_applying = False
                    self._save_cond.notify_all()

    def flush_pending_saves(self, timeout_s: float = 10.0) -> bool:
        """Espera a que la cola de guardados se aplique. True si quedó vacía."""
        with self._save_cond:
            thread = self._save_thread
            if thread is None:
                return True
            if thread is threading.current_thread():
                return False  # el propio worker no puede esperarse
            self._save_event.set()
            return bool(self._save_cond.wait_for(
                lambda: not self._save_pending and not self._save_applying,
                timeout=timeout_s,
            ))

    def shutdown_saves(self, timeout_s: float = 10.0) -> None:
        """Aplica lo pendiente y detiene el worker (reutilizable tras esto)."""
        self.flush_pending_saves(timeout_s=timeout_s)
        with self._save_cond:
            self._save_stop = True
            thread = self._save_thread
            self._save_thread = None
        self._save_event.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout_s)

    def clear_history(self) -> int:
        """Remove every history entry and return how many were dropped."""
        # Orden con la cola de guardados: primero lo encolado (S2).
        self.flush_pending_saves()

        def mutation(items: list[dict[str, Any]]) -> int:
            removed = len(items)
            items.clear()
            return removed

        return self._mutate(mutation)

    def delete_history_entry(self, path: str) -> bool:
        self.flush_pending_saves()

        def mutation(items: list[dict[str, Any]]) -> bool:
            for index, item in enumerate(items):
                if item.get("path") == path:
                    del items[index]
                    return True
            return False

        return self._mutate(mutation)

    def delete_history_entries(self, paths: Any) -> int:
        """Borra varias entradas por ``path`` en una sola escritura atómica.

        Pensado para «quitar del historial» de una serie completa y para
        la limpieza por ámbitos de la vista de Historial. Devuelve el
        número de entradas realmente eliminadas.
        """
        self.flush_pending_saves()
        try:
            wanted = {str(p) for p in (paths or []) if p}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/media_manager.py:delete_history_entries fallo ignorado: %r", exc)
            return 0
        if not wanted:
            return 0

        def mutation(items: list[dict[str, Any]]) -> int:
            kept = [it for it in items if str(it.get("path") or "") not in wanted]
            removed = len(items) - len(kept)
            items[:] = kept
            return removed

        return int(self._mutate(mutation) or 0)

    def restore_history_entries(self, records: Any) -> int:
        """Restaura registros (snapshot de Deshacer) preservando sus datos.

        Cada registro válido (con ``path``) se inserta o sustituye por su
        ``path`` conservando ``watched_at``, progreso y duración tal cual
        venían en el snapshot: deshacer no mueve el título al presente
        ni inventa progreso. Aplica la misma poda dura de disco
        (``HISTORY_MAX_ENTRIES``) que ``mark_watched``. Devuelve cuántos
        registros se aplicaron.
        """
        self.flush_pending_saves()
        try:
            incoming = [
                dict(r) for r in (records or []) if isinstance(r, dict) and r.get("path")
            ]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/media_manager.py:restore_history_entries fallo ignorado: %r", exc)
            return 0
        if not incoming:
            return 0

        def mutation(items: list[dict[str, Any]]) -> int:
            applied = 0
            for record in incoming:
                path = str(record.get("path") or "")
                for index, existing in enumerate(items):
                    if str(existing.get("path") or "") == path:
                        items[index] = dict(record)
                        applied += 1
                        break
                else:
                    items.insert(0, dict(record))
                    applied += 1
            try:
                if len(items) > HISTORY_MAX_ENTRIES:
                    items.sort(
                        key=lambda r: str(r.get("watched_at") or ""),
                        reverse=True,
                    )
                    del items[HISTORY_MAX_ENTRIES:]
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/media_manager.py:mutation fallo ignorado: %r", exc)
            return applied

        return int(self._mutate(mutation) or 0)


class MediaScanThread(QThread):
    """Background thread that scans a media folder without blocking the GUI.

    Emits ``progress(files_seen, movies_found, series_found)`` incrementally
    and finally ``scan_completed(error)``. Los resultados viajan por el
    atributo :attr:`results`, NUNCA por la señal: emitir listas grandes por
    queued connection corrompe el heap en el wheel PySide6 cp310 del bundle
    AppImage (cuelgue none_dealloc). La señal solo transporta el error
    (``None`` si todo fue bien).
    """

    progress = Signal(int, int, int)  # files_seen, movies_found, series_found
    scan_completed = Signal(object)  # error: str | None

    def __init__(
        self,
        manager: MediaManager,
        folder: str | Path,
        parent=None,
        kind: str | None = None,
    ):
        super().__init__(parent)
        self._manager = manager
        self._folder = Path(folder).expanduser()
        # Force every video found to this kind ("movie"/"series"/None).
        self._kind = kind
        self.results: tuple[list[dict[str, Any]], list[dict[str, Any]], str | None] | None = None

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            movies, series, report = self._manager.scan_folder_with_report(
                self._folder,
                on_progress=lambda seen, m, s: self.progress.emit(seen, m, s),
                kind=self._kind,
                is_cancelled=self.isInterruptionRequested,
            )
        except _ScanCancelled:
            # Cancelación cooperativa (p. ej. cleanup durante el apagado):
            # no emitir resultados parciales a una UI en desmontaje.
            return
        except _ScanError as exc:
            # Error fatal tipado: mensaje público ya saneado (sin rutas).
            # Detalle técnico limitado al código (sin rutas) en el registro.
            _logger.warning("escaneo fallido [%s]", exc.code)
            self.results = ([], [], str(exc.public_message))
            self.scan_completed.emit(self.results[2])
            return
        except Exception as exc:  # pragma: no cover - defensive  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/media_manager.py:run fallo ignorado: %r", exc)
            self.results = ([], [], f"Error al escanear la carpeta: {exc}")
            self.scan_completed.emit(self.results[2])
            return

        if self.isInterruptionRequested():
            return
        # Parcial: se conservan los resultados y el aviso viaja con el
        # prefijo PARTIAL_PREFIX (los resultados siguen en .results).
        partial_msg: str | None = None
        try:
            if isinstance(report, dict) and report.get("partial"):
                errors = report.get("errors") or []
                first = str(errors[0]) if errors else "algunas carpetas no se pudieron leer"
                extra = "" if len(errors) <= 1 else f" (+{len(errors) - 1} más)"
                partial_msg = f"{PARTIAL_PREFIX} {first}{extra}"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/media_manager.py:run fallo ignorado: %r", exc)
            partial_msg = None
        self.results = (movies, series, partial_msg)
        self.scan_completed.emit(partial_msg)
