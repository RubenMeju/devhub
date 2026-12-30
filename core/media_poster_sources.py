"""Fuentes públicas de pósters sin API key (IMDb y TVmaze).

TMDB sigue siendo la fuente preferente cuando hay clave en la bóveda,
pero algunas películas/series no aparecen allí o no tienen póster. Para
esos casos se consultan endpoints públicos sin autenticación:

- **IMDb** (endpoint de sugerencias que usa su buscador) para películas
  y series. Devuelve el póster en el CDN de Amazon (``m.media-amazon.com``).
- **TVmaze** (API pública oficial) como respaldo para series, con
  pósters en ``static.tvmaze.com``.

Toda la red es defensiva: allowlist de hosts (JSON y CDN), HTTPS
estricto, redirects revalidados, lectura acotada con deadline y firma de
imagen comprobada. Un fallo de red o un JSON raro devuelve ``None``; la
única excepción que se propaga es la de la guarda cooperativa
``on_request`` (para cancelar antes de cada petición).
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from core import http_body
from core.atomic_write import atomic_write_bytes
from core.config import MEDIA_TMDB_CACHE_FILE
from core.http_body import (
    deadline_after,
    host_is_allowed,
    host_of,
    image_signature_ok,
    read_body_bounded,
)
from core.textutils import fold_ascii

logger = logging.getLogger(__name__)

IMDB_SUGGESTION_URL = "https://v3.sg.media-imdb.com/suggestion/x"
IMDB_JSON_HOST = "v3.sg.media-imdb.com"
IMDB_IMAGE_HOST = "m.media-amazon.com"
TVMAZE_SEARCH_URL = "https://api.tvmaze.com/search/shows"
TVMAZE_JSON_HOST = "api.tvmaze.com"
TVMAZE_IMAGE_HOST = "static.tvmaze.com"

_JSON_ALLOWED_HOSTS = (IMDB_JSON_HOST, TVMAZE_JSON_HOST)
_IMAGE_ALLOWED_HOSTS = (IMDB_IMAGE_HOST, TVMAZE_IMAGE_HOST)
_USER_AGENT = "DevHub/1.0 (posters)"
_JSON_LIMIT_BYTES = 512 * 1024
_IMAGE_LIMIT_BYTES = 10 * 1024 * 1024
_MATCH_THRESHOLD = 0.72
_CACHE_FILE_NAME = "media_poster_sources.json"
_CACHE_TTL_SECONDS = 30 * 24 * 3600
_NEGATIVE_CACHE_TTL_SECONDS = 7 * 24 * 3600
_CACHE_MAX_ENTRIES = 500

_MOVIE_QIDS = frozenset({"movie", "tvmovie"})
_SERIES_QIDS = frozenset({"tvseries", "tvminiseries"})

_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class PublicPosterHit:
    """Resultado de una búsqueda de póster en una fuente pública."""

    url: str
    source: str  # "imdb" | "tvmaze"
    title: str
    year: int | None = None


def _fold_title(text: object) -> str:
    """Título normalizado (sin tildes, minúsculas, solo alfanumérico)."""
    folded = fold_ascii(text)
    cleaned = re.sub(r"[^a-z0-9]+", " ", folded).strip()
    return cleaned


def _title_score(a: object, b: object) -> float:
    left = _fold_title(a)
    right = _fold_title(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def _extract_year(value: object) -> int | None:
    try:
        match = re.search(r"(?:19|20)\d{2}", str(value or ""))
        if not match:
            return None
        year = int(match.group(0))
        return year if 1900 <= year <= 2100 else None
    except (TypeError, ValueError):
        return None


def _year_matches(want: int | None, have: int | None) -> bool:
    """Año compatible (±1 para estrenos/estrenos en otro país)."""
    if want is None or have is None:
        return True
    try:
        return abs(int(want) - int(have)) <= 1
    except (TypeError, ValueError):
        return True


def upgrade_imdb_image_url(url: str) -> str:
    """Pide la imagen de IMDb a ~500 px de ancho en vez del original."""
    try:
        raw = str(url or "")
        if "._V1_.jpg" in raw:
            return raw.replace("._V1_.jpg", "._V1_UX500_.jpg", 1)
        if "._V1_.png" in raw:
            return raw.replace("._V1_.png", "._V1_UX500_.png", 1)
        return raw
    except Exception:  # noqa: BLE001 - nunca lanza: URL tal cual
        return str(url or "")


def _clean_title(title: object) -> str:
    return re.sub(r"\s+", " ", str(title or "")).strip()


def pick_imdb_result(
    results: object,
    title: str,
    year: int | None,
    kind: str,
) -> dict[str, Any] | None:
    """Elige el resultado IMDb que mejor casa con título, año y tipo.

    IMDb sugiere por alias (títulos localizados incluidos), así que si
    ningún resultado tiene un título parecido se acepta el primer
    resultado compatible en orden de relevancia (con año compatible si
    se conoce). Nunca se mezcla una película con una serie.
    """
    if not isinstance(results, list):
        return None
    allowed_qids = _SERIES_QIDS if kind == "series" else _MOVIE_QIDS
    compatible: list[tuple[float, int, dict[str, Any]]] = []
    first_compatible: dict[str, Any] | None = None
    for index, raw in enumerate(results):
        if not isinstance(raw, dict):
            continue
        qid = str(raw.get("qid") or "").lower()
        if qid not in allowed_qids:
            continue
        image = raw.get("i")
        image_url = ""
        if isinstance(image, dict):
            image_url = str(image.get("imageUrl") or "")
        if not is_allowed_poster_image_url(image_url):
            continue
        shown_title = str(raw.get("l") or "")
        if not shown_title:
            continue
        have_year = _extract_year(raw.get("y")) or _extract_year(raw.get("yr"))
        if not _year_matches(year, have_year):
            continue
        if first_compatible is None:
            first_compatible = raw
        score = _title_score(title, shown_title)
        compatible.append((score, -index, raw))
    if not compatible:
        return None
    compatible.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    best_score, _neg_index, best = compatible[0]
    if best_score >= _MATCH_THRESHOLD:
        return best
    # Alias localizado: IMDb devolvió este resultado como primera
    # coincidencia relevante aunque el título mostrado esté en inglés.
    return first_compatible


def pick_tvmaze_result(
    results: object,
    title: str,
    year: int | None,
) -> dict[str, Any] | None:
    """Elige la serie de TVmaze con título/año suficientemente parecidos."""
    if not isinstance(results, list):
        return None
    best: dict[str, Any] | None = None
    best_score = 0.0
    for raw in results:
        if not isinstance(raw, dict):
            continue
        show = raw.get("show")
        if not isinstance(show, dict):
            continue
        name = str(show.get("name") or "")
        if not name:
            continue
        image = show.get("image")
        if not isinstance(image, dict):
            continue
        image_url = str(image.get("original") or image.get("medium") or "")
        if not is_allowed_poster_image_url(image_url):
            continue
        premiered = _extract_year(show.get("premiered"))
        if not _year_matches(year, premiered):
            continue
        score = _title_score(title, name)
        if score >= _MATCH_THRESHOLD and score > best_score:
            best_score = score
            best = show
    return best


def is_allowed_poster_image_url(url: object) -> bool:
    """True si la URL es HTTPS a un CDN de pósters público permitido."""
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urllib.parse.urlparse(url)
    except (TypeError, ValueError):
        return False
    if parsed.scheme != "https":
        return False
    return host_is_allowed(parsed.hostname or "", _IMAGE_ALLOWED_HOSTS)


def _is_allowed_json_url(url: str, allowed_hosts: tuple[str, ...]) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
    except (TypeError, ValueError):
        return False
    if parsed.scheme != "https":
        return False
    return host_is_allowed(parsed.hostname or "", allowed_hosts)


def _http_get_json(
    url: str,
    allowed_hosts: tuple[str, ...],
    timeout: float,
    on_request: Callable[[], None] | None = None,
) -> Any:
    """GET JSON acotado y con allowlist. Devuelve None ante cualquier fallo."""
    if not _is_allowed_json_url(url, allowed_hosts):
        return None
    if on_request is not None:
        on_request()
    try:
        request = urllib.request.Request(  # noqa: S310 - URL validada contra allowlist exacta y HTTPS
            url, headers={"User-Agent": _USER_AGENT}
        )
        with http_body.open_allowed_url(
            request, timeout=timeout, allowed_hosts=allowed_hosts
        ) as response:
            if getattr(response, "status", 200) != 200:
                return None
            data = read_body_bounded(
                response,
                _JSON_LIMIT_BYTES,
                deadline=deadline_after(timeout * 2),
            )
        if len(data) > _JSON_LIMIT_BYTES:
            return None
        return json.loads(data.decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin resultados
        logger.debug("core/media_poster_sources.py:_http_get_json fallo ignorado: %r", exc)
        return None


def download_public_poster(
    hit: PublicPosterHit | None,
    timeout: float = 15.0,
    on_request: Callable[[], None] | None = None,
) -> bytes | None:
    """Descarga los bytes de la imagen del hit, validando host y firma."""
    if hit is None:
        return None
    url = str(hit.url or "")
    if not is_allowed_poster_image_url(url):
        return None
    if on_request is not None:
        on_request()
    try:
        request = urllib.request.Request(  # noqa: S310 - URL validada con is_allowed_poster_image_url
            url, headers={"User-Agent": _USER_AGENT}
        )
        with http_body.open_allowed_url(
            request, timeout=timeout, allowed_hosts=(host_of(url),)
        ) as response:
            if getattr(response, "status", 200) != 200:
                return None
            ctype = ""
            try:
                ctype = (response.headers.get_content_type() or "").lower()
            except (AttributeError, TypeError, ValueError):
                ctype = ""
            if ctype and not ctype.startswith("image/"):
                return None
            data = read_body_bounded(
                response,
                _IMAGE_LIMIT_BYTES,
                deadline=deadline_after(timeout * 2),
            )
        if len(data) > _IMAGE_LIMIT_BYTES:
            return None
        return data if image_signature_ok(data) else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin imagen
        logger.debug(
            "core/media_poster_sources.py:download_public_poster fallo ignorado: %r",
            exc,
        )
        return None


def find_imdb_poster(
    kind: str,
    title: str,
    year: int | None = None,
    timeout: float = 8.0,
    on_request: Callable[[], None] | None = None,
) -> PublicPosterHit | None:
    """Busca el póster en el endpoint público de sugerencias de IMDb."""
    query = _clean_title(title)
    if not query:
        return None
    encoded = urllib.parse.quote(query, safe="")
    url = f"{IMDB_SUGGESTION_URL}/{encoded}.json?includeVideos=0"
    payload = _http_get_json(url, (IMDB_JSON_HOST,), timeout, on_request=on_request)
    results = payload.get("d") if isinstance(payload, dict) else None
    best = pick_imdb_result(results, query, year, kind)
    if best is None:
        return None
    image = best.get("i")
    image_url = str(image.get("imageUrl") or "") if isinstance(image, dict) else ""
    shown_title = str(best.get("l") or "")
    have_year = _extract_year(best.get("y")) or _extract_year(best.get("yr"))
    return PublicPosterHit(
        url=upgrade_imdb_image_url(image_url),
        source="imdb",
        title=shown_title,
        year=have_year,
    )


def find_tvmaze_poster(
    title: str,
    year: int | None = None,
    timeout: float = 8.0,
    on_request: Callable[[], None] | None = None,
) -> PublicPosterHit | None:
    """Busca el póster de una serie en la API pública de TVmaze."""
    query = _clean_title(title)
    if not query:
        return None
    url = f"{TVMAZE_SEARCH_URL}?{urllib.parse.urlencode({'q': query})}"
    payload = _http_get_json(url, (TVMAZE_JSON_HOST,), timeout, on_request=on_request)
    best = pick_tvmaze_result(payload, query, year)
    if best is None:
        return None
    image = best.get("image")
    if not isinstance(image, dict):
        return None
    image_url = str(image.get("original") or image.get("medium") or "")
    return PublicPosterHit(
        url=image_url,
        source="tvmaze",
        title=str(best.get("name") or ""),
        year=_extract_year(best.get("premiered")),
    )


# ------------------------------------------------------------------
# Caché ligera de búsquedas (positiva y negativa)
# ------------------------------------------------------------------
def _cache_path() -> Path:
    return Path(MEDIA_TMDB_CACHE_FILE).with_name(_CACHE_FILE_NAME)


def _cache_key(kind: str, title: str, year: int | None) -> str:
    return f"{kind}:{_fold_title(title)}:{year if isinstance(year, int) else ''}"


def _read_cache_file() -> dict[str, Any]:
    try:
        path = _cache_path()
        if not path.is_file():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # noqa: BLE001 - caché corrupta: se ignora
        logger.debug("core/media_poster_sources.py:_read_cache_file fallo ignorado: %r", exc)
        return {}


def _hit_from_cache_entry(entry: object) -> PublicPosterHit | None:
    if not isinstance(entry, dict) or not entry.get("url"):
        return None
    url = str(entry.get("url") or "")
    if not is_allowed_poster_image_url(url):
        return None
    source = str(entry.get("source") or "")
    if source not in ("imdb", "tvmaze"):
        return None
    year = entry.get("year")
    return PublicPosterHit(
        url=url,
        source=source,
        title=str(entry.get("title") or ""),
        year=year if isinstance(year, int) and not isinstance(year, bool) else None,
    )


def _cache_get(key: str) -> tuple[bool, PublicPosterHit | None]:
    now = time.time()
    with _CACHE_LOCK:
        data = _read_cache_file()
        entry = data.get(key)
        if not isinstance(entry, dict):
            return False, None
        tried_at = entry.get("at")
        if not isinstance(tried_at, (int, float)) or isinstance(tried_at, bool):
            return False, None
        ttl = _CACHE_TTL_SECONDS if entry.get("url") else _NEGATIVE_CACHE_TTL_SECONDS
        if now - float(tried_at) > ttl:
            return False, None
        if not entry.get("url"):
            return True, None
        hit = _hit_from_cache_entry(entry)
        return (True, hit) if hit is not None else (False, None)


def _cache_put(key: str, hit: PublicPosterHit | None) -> None:
    entry: dict[str, Any] = {
        "at": int(time.time()),
        "url": hit.url if hit is not None else None,
        "source": hit.source if hit is not None else None,
        "title": hit.title if hit is not None else "",
        "year": hit.year if hit is not None else None,
    }
    with _CACHE_LOCK:
        data = _read_cache_file()
        data[key] = entry
        if len(data) > _CACHE_MAX_ENTRIES:
            ordered = sorted(
                data.items(),
                key=lambda item: item[1].get("at", 0) if isinstance(item[1], dict) else 0,
                reverse=True,
            )[:_CACHE_MAX_ENTRIES]
            data = dict(ordered)
        try:
            payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            atomic_write_bytes(_cache_path(), payload.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - caché best-effort
            logger.debug("core/media_poster_sources.py:_cache_put fallo ignorado: %r", exc)


def find_public_poster(
    kind: str,
    title: str,
    year: int | None = None,
    timeout: float = 8.0,
    on_request: Callable[[], None] | None = None,
) -> PublicPosterHit | None:
    """Busca póster sin clave: IMDb y, para series, TVmaze de respaldo.

    Usa una caché ligera (``media_poster_sources.json``) con resultados
    positivos y negativos para no repetir búsquedas fallidas en cada
    lote, también cuando se pasa ``on_request`` (el flujo con sesión
    TMDB): la guarda solo se ejecuta antes de cada petición de red, no
    para consultar la caché local. Las excepciones de ``on_request`` se
    propagan (cancelación cooperativa) y en ese caso no se cachea.
    """
    clean = _clean_title(title)
    if not clean:
        return None
    normalized_kind = "series" if kind == "series" else "movie"
    key = _cache_key(normalized_kind, clean, year)
    found, cached = _cache_get(key)
    if found:
        return cached

    def _lookup() -> PublicPosterHit | None:
        hit = find_imdb_poster(normalized_kind, clean, year, timeout=timeout, on_request=on_request)
        if hit is None and normalized_kind == "series":
            hit = find_tvmaze_poster(clean, year, timeout=timeout, on_request=on_request)
        return hit

    hit = _lookup()
    _cache_put(key, hit)
    return hit
