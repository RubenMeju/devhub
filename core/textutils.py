"""Utilidades de texto puras compartidas (core/UI, sin Qt).

Viven en core para que las usen tanto la biblioteca musical
(subtítulos de tarjetas) como la UI (contadores de cola/vistas):
antes la pluralización «canción/canciones» y el plegado sin
tildes estaban copiados en una veintena de sitios.
"""

from __future__ import annotations

import unicodedata


def fold_ascii(text: object) -> str:
    """NFKD sin marcas combinantes, minúsculas (buscar sin tildes)."""
    try:
        folded = unicodedata.normalize("NFKD", str(text or ""))
        ascii_txt = "".join(c for c in folded if not unicodedata.combining(c))
        return ascii_txt.lower()
    except Exception:  # noqa: BLE001 - nunca lanza
        return str(text or "").lower()


def _count(n: object) -> int:
    if isinstance(n, (int, float)):
        return int(n)
    try:
        return int(str(n))
    except (TypeError, ValueError):
        return 0


def songs_label(n: object) -> str:
    """«1 canción» / «N canciones»."""
    count = _count(n)
    return "1 canción" if count == 1 else f"{count} canciones"


def albums_label(n: object) -> str:
    """«1 álbum» / «N álbumes»."""
    count = _count(n)
    return "1 álbum" if count == 1 else f"{count} álbumes"


def queue_count_text(n: object) -> str:
    """Texto de contador de cola compartido (panel y mini-player).

    «Cola vacía» si no hay nada; si no, «N canciones» (el panel le
    antepone «Cola de reproducción · » por su cuenta).
    """
    count = _count(n)
    return "Cola vacía" if count == 0 else songs_label(count)
