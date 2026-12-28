"""Descarga de portadas de álbumes que faltan (fuente iTunes, sin clave).

Las portadas de música no están en TMDB: para los álbumes sin
carátula de carpeta ni embebida se busca el álbum en la iTunes
Search API (gratuita, sin clave) y se guarda la carátula en
``MEDIA_POSTERS_DIR`` con nombre derivada del id del grupo, para
que el escaneo la recupere como respaldo (`downloaded_music_cover`).

Todo es defensivo: sin red, sin resultados o con una respuesta
rara se cuenta como error del álbum y se sigue. Nunca lanza.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from core.atomic_write import atomic_write_bytes
from core.http_body import (
    deadline_after,
    host_is_allowed,
    image_signature_ok,
    open_allowed_url,
    read_body_bounded,
)
from core.music_schema import is_int_no_bool
from core.textutils import fold_ascii

logger = logging.getLogger(__name__)

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
DEEZER_SEARCH_URL = "https://api.deezer.com/search/album"
_USER_AGENT = "DevHub/1.0 (music covers)"
_MAX_BYTES = 8 * 1024 * 1024
# Hosts desde los que se aceptan búsquedas y carátulas. Las URLs de
# imagen vienen en el JSON de terceros (iTunes/Deezer): sin allowlist,
# una respuesta comprometida podría dirigir peticiones a la LAN o a
# metadatos cloud (SSRF). Los CDN usan subdominios variables: sufijo.
_ALLOWED_COVER_HOSTS = (
    "itunes.apple.com",
    "api.deezer.com",
    "*.mzstatic.com",
    "*.dzcdn.net",
)


def music_cover_filename(album_id: str) -> str:
    """Nombre de fichero seguro para la portada de un grupo musical."""
    digest = hashlib.sha1(str(album_id or "").encode("utf-8", "ignore")).hexdigest()[:20]  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad
    return f"music_{digest}.jpg"


def downloaded_music_cover(album_id: str, base: str | Path | None = None) -> str | None:
    """Ruta de la portada descargada para este álbum, o None."""
    try:
        from core.config import MEDIA_POSTERS_DIR

        root = Path(base) if base is not None else Path(MEDIA_POSTERS_DIR)
        candidate = root / music_cover_filename(album_id)
        return str(candidate) if candidate.is_file() else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_cover_downloader.py:downloaded_music_cover fallo ignorado: %r", exc)
        return None


def save_music_cover(album_id: str, data: bytes, base: str | Path) -> str | None:
    """Guarda los bytes de la portada con la escritura atómica canónica.

    ``atomic_write_bytes`` usa ``mkstemp`` (O_EXCL, nombre impredecible),
    ``fsync`` y reemplazo atómico: una interrupción no deja un destino
    truncado ni sigue symlinks en el destino.
    """
    try:
        if not data:
            return None
        root = Path(base)
        dest = root / music_cover_filename(album_id)
        return str(atomic_write_bytes(dest, bytes(data)))
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_cover_downloader.py:save_music_cover fallo ignorado: %r", exc)
        return None


def _fold(text: str) -> str:
    # Núcleo compartido con el resto de la app (textutils.fold_ascii);
    # aquí solo se recorta además todo lo no [a-z0-9] para comparar.
    try:
        return re.sub(r"[^a-z0-9]+", "", fold_ascii(text or ""))
    except Exception:  # noqa: BLE001 - defensivo
        return ""


def pick_best_result(
    results: list[dict[str, Any]],
    album_title: str,
    artist: str = "",
) -> dict[str, Any] | None:
    """Elige el resultado de iTunes que mejor casa con el álbum.

    Exige coincidencia alta de título (``collectionName``); el
    artista (`artistName`) suma como desempate. Umbral deliberado
    para no descargar la portada de otro disco.
    """
    try:
        target = _fold(album_title)
        if not target or not results:
            return None
        want_artist = _fold(artist)
        best: dict[str, Any] | None = None
        best_score = 0.0
        for result in results:
            if not isinstance(result, dict):
                continue
            name = _fold(str(result.get("collectionName") or ""))
            if not name:
                continue
            if name == target:
                score = 1.0
            else:
                score = difflib.SequenceMatcher(None, target, name).ratio()
            if want_artist and _fold(str(result.get("artistName") or "")) == want_artist:
                score += 0.05
            if score > best_score:
                best_score = score
                best = result
        return best if best_score >= 0.72 else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_cover_downloader.py:pick_best_result fallo ignorado: %r", exc)
        return None


def upgrade_artwork_url(url: str) -> str:
    """iTunes sirve la carátula pedida (100x100bb) → pedimos 600x600bb."""
    try:
        return re.sub(r"\d{2,4}x\d{2,4}bb\.jpg$", "600x600bb.jpg", str(url or ""))
    except Exception:  # noqa: BLE001 - defensivo
        return str(url or "")


def _check_cover_url(url: str) -> str:
    """Valida esquema/host de una URL de búsqueda o carátula (SSRF).

    Exige HTTPS y host en ``_ALLOWED_COVER_HOSTS`` ANTES de abrir: el
    handler de ``http_body`` solo revalida los redirects, no la URL
    inicial, que aquí procede de JSON de terceros.
    """
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme.lower() != "https":
        raise ValueError("url de carátula no https")
    if not host_is_allowed(parsed.hostname or "", _ALLOWED_COVER_HOSTS):
        raise ValueError("host de carátula no permitido")
    return str(url)


def _http_get_bytes(url: str, timeout: float, deadline: float | None = None) -> bytes:
    """GET endurecido: allowlist + redirects revalidados + deadline total.

    ``timeout`` acota cada operación de socket (urllib); ``deadline``
    (monotónico) acota la descarga completa, así un servidor que
    gotee bytes no retiene el hilo indefinidamente.
    """
    checked = _check_cover_url(url)
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("descarga de carátula fuera de plazo")
    effective_deadline = deadline if deadline is not None else deadline_after(timeout * 2)
    request = urllib.request.Request(checked, headers={"User-Agent": _USER_AGENT})  # noqa: S310 - URL validada con _check_cover_url (allowlist)
    with open_allowed_url(request, timeout=timeout, allowed_hosts=_ALLOWED_COVER_HOSTS) as response:
        data = read_body_bounded(response, _MAX_BYTES, deadline=effective_deadline)
    if len(data) > _MAX_BYTES:
        raise ValueError("respuesta demasiado grande")
    return data


def _http_get_bytes_retry(url: str, timeout: float, attempts: int = 3) -> bytes:
    """GET con reintentos ante 403/429 (iTunes limita por ráfaga).

    Los 403 en lote son frecuentes tras muchas consultas seguidas;
    esperar unos segundos y reintentar recupera la mayoría sin
    martillear el servicio. El deadline total cubre todos los
    intentos + esperas: sin él, 3×15 s×(goteo) retenía el hilo.
    """
    n_attempts = max(1, int(attempts))
    overall_deadline = deadline_after(timeout * 2 * n_attempts + 3 * n_attempts)
    last: Exception | None = None
    for attempt in range(n_attempts):
        try:
            return _http_get_bytes(url, timeout, deadline=overall_deadline)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (403, 429) and attempt < n_attempts - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise
    # attempts>=1: o devuelve, o lanza, o queda ``last`` del reintento.
    if last is None:
        raise RuntimeError("descarga sin intentos")
    raise last


def best_album_tag(album: dict[str, Any]) -> str:
    """Álbum más frecuente en las tags de las pistas (título real).

    La carpeta miente a menudo ("ANTONIO_OROZCO___UN_RELOJ_Y_UN",
    "Carlos Baute" como álbum); las tags de las canciones no.
    """
    try:
        counts: dict[str, int] = {}
        order: list[str] = []
        for track in (album.get("tracks") or []):
            if not isinstance(track, dict):
                continue
            tag = str(track.get("album") or "").strip()
            if not tag:
                continue
            if tag not in counts:
                order.append(tag)
            counts[tag] = counts.get(tag, 0) + 1
        if not counts:
            return ""
        return max(order, key=lambda t: counts[t])
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_cover_downloader.py:best_album_tag fallo ignorado: %r", exc)
        return ""


def enrich_album_search_fields(album: dict[str, Any]) -> dict[str, Any]:
    """Copia con ``search_title``/``year`` listos para buscar portada."""
    try:
        enriched = dict(album)
        tag = best_album_tag(album)
        title = str(album.get("title") or "").strip()
        enriched["search_title"] = tag or title
        year = album.get("album_year") or album.get("folder_year") or album.get("year")
        enriched["year"] = (
            int(year) if is_int_no_bool(year) else None
        )
        return enriched
    except Exception as exc:  # noqa: BLE001 - nunca lanza: copia tal cual
        logger.debug(
            "core/music_cover_downloader.py:enrich_album_search_fields fallo ignorado: %r", exc
        )
        return dict(album)


def _deezer_search(term: str, timeout: float) -> list[dict[str, Any]]:
    try:
        query = urllib.parse.urlencode({"q": term})
        raw = _http_get_bytes_retry(f"{DEEZER_SEARCH_URL}?{query}", timeout)
        payload = json.loads(raw.decode("utf-8", "ignore"))
        data = payload.get("data") if isinstance(payload, dict) else None
        return [r for r in (data or []) if isinstance(r, dict)]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin resultados
        logger.debug("core/music_cover_downloader.py:_deezer_search fallo ignorado: %r", exc)
        return []


def _deezer_artist_name(result: dict[str, Any]) -> str:
    try:
        artist = result.get("artist")
        if isinstance(artist, dict):
            return str(artist.get("name") or "")
        return str(artist or "")
    except Exception:  # noqa: BLE001 - defensivo
        return ""


def _deezer_year(result: dict[str, Any]) -> int | None:
    try:
        raw = str(result.get("release_date") or "")
        match = re.match(r"((?:19|20)\d{2})", raw)
        return int(match.group(1)) if match else None
    except Exception:  # noqa: BLE001 - defensivo
        return None


def pick_deezer_result(
    results: list[dict[str, Any]],
    album_title: str,
    artist: str = "",
    year: int | None = None,
) -> dict[str, Any] | None:
    """Elige el álbum de Deezer correcto, o None si no hay certeza.

    Estricto: artista coincidente (exacto o fuzzy alto) **y** título
    exacto/fuzzy ≥0,8. Rescate por año: si el título no casa (la
    carpeta era «Orozco» a secas) pero hay **un único** título del
    artista en el año buscado, se acepta ese.
    """
    try:
        target = _fold(album_title)
        want_artist = _fold(artist)
        if not results:
            return None

        def _artist_ok(result: dict[str, Any]) -> bool:
            if not want_artist:
                return False
            have = _fold(_deezer_artist_name(result))
            if not have:
                return False
            return have == want_artist or (
                difflib.SequenceMatcher(None, want_artist, have).ratio() >= 0.85
            )

        best: dict[str, Any] | None = None
        best_score = 0.0
        for result in results:
            name = _fold(str(result.get("title") or ""))
            if not name:
                continue
            if not want_artist:
                # Sin artista conocido solo se acepta título exacto.
                if name == target:
                    return result
                continue
            if not _artist_ok(result):
                continue
            score = 1.0 if name == target else difflib.SequenceMatcher(
                None, target, name
            ).ratio()
            if score >= 0.8 and score > best_score:
                best_score = score
                best = result
        if best is not None:
            return best
        # Rescate por año (artista + año únicos).
        if want_artist and isinstance(year, int):
            by_year = [
                r for r in results
                if _artist_ok(r) and _deezer_year(r) == year
            ]
            titles = {_fold(str(r.get("title") or "")) for r in by_year}
            titles.discard("")
            if len(titles) == 1 and by_year:
                return by_year[0]
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_cover_downloader.py:pick_deezer_result fallo ignorado: %r", exc)
        return None


def _deezer_artist_albums(artist: str, timeout: float) -> list[dict[str, Any]]:
    """Álbumes completos del artista en Deezer (con fechas).

    La búsqueda general no trae ``release_date`` en los resultados;
    el endpoint de álbumes del artista sí, y es lo que permite el
    rescate por año cuando el título de carpeta no dice nada
    ("Orozco" 2006 → Cadizfornia).
    """
    try:
        want = _fold(artist)
        if not want:
            return []
        query = urllib.parse.urlencode({"q": artist})
        raw = _http_get_bytes_retry(
            f"https://api.deezer.com/search/artist?{query}", timeout
        )
        payload = json.loads(raw.decode("utf-8", "ignore"))
        artists = payload.get("data") if isinstance(payload, dict) else None
        artist_id = None
        for cand in (artists or []):
            if isinstance(cand, dict) and _fold(str(cand.get("name") or "")) == want:
                artist_id = cand.get("id")
                break
        # artist_id viene del JSON de terceros y va en la ruta: solo
        # dígitos (ids Deezer numéricos), nunca texto libre del servidor.
        if artist_id is None or not str(artist_id).isdigit():
            return []
        artist_segment = urllib.parse.quote(str(artist_id), safe="")
        raw = _http_get_bytes_retry(
            f"https://api.deezer.com/artist/{artist_segment}/albums?limit=100", timeout
        )
        payload = json.loads(raw.decode("utf-8", "ignore"))
        data = payload.get("data") if isinstance(payload, dict) else None
        albums = [r for r in (data or []) if isinstance(r, dict)]
        # Este endpoint no trae el campo artist en los álbumes: es el
        # artista consultado, se inyecta para el matching.
        for album in albums:
            if not _deezer_artist_name(album):
                album["artist"] = {"name": artist}
        return albums
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin rescate
        logger.debug(
            "core/music_cover_downloader.py:_deezer_artist_albums fallo ignorado: %r", exc
        )
        return []


def search_deezer_cover(
    album_title: str,
    artist: str,
    *,
    year: int | None = None,
    timeout: float = 15.0,
) -> bytes | None:
    """Busca la carátula en Deezer; None si no hay certeza."""
    try:
        title = str(album_title or "").strip()
        who = str(artist or "").strip()
        if not title and not who:
            return None
        terms: list[str] = []
        if who and title:
            terms.append(f"{who} {title}")
        if title and _fold(title) != _fold(who):
            terms.append(title)
        seen_terms: set[str] = set()
        for term in terms:
            if term in seen_terms:
                continue
            seen_terms.add(term)
            results = _deezer_search(term, timeout)
            best = pick_deezer_result(results, title, who, year=year)
            if best is None:
                continue
            for key in ("cover_xl", "cover_big", "cover_medium", "cover"):
                url = str(best.get(key) or "")
                if not url:
                    continue
                data = _http_get_bytes_retry(url, timeout)
                if image_signature_ok(data):
                    return data
            return None  # el elegido no trae imagen usable: no inventar
        # Rescate por año con el catálogo completo del artista (los
        # resultados de búsqueda no traen fecha ni pasan de 25).
        if who and isinstance(year, int):
            albums = _deezer_artist_albums(who, timeout)
            best = pick_deezer_result(albums, title, who, year=year)
            if best is not None:
                for key in ("cover_xl", "cover_big", "cover_medium", "cover"):
                    url = str(best.get(key) or "")
                    if not url:
                        continue
                    data = _http_get_bytes_retry(url, timeout)
                    if image_signature_ok(data):
                        return data
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin portada
        logger.debug("core/music_cover_downloader.py:search_deezer_cover fallo ignorado: %r", exc)
        return None


def search_itunes_cover(
    album_title: str,
    artist: str,
    *,
    timeout: float = 15.0,
) -> bytes | None:
    """Busca el álbum en iTunes y descarga su carátula. None si no hay."""
    try:
        term = " ".join(p for p in [artist.strip(), album_title.strip()] if p)
        if not term:
            return None
        query = urllib.parse.urlencode({
            "term": term,
            "media": "music",
            "entity": "album",
            "limit": "8",
            "country": "ES",
            "lang": "es_es",
        })
        raw = _http_get_bytes_retry(f"{ITUNES_SEARCH_URL}?{query}", timeout)
        payload = json.loads(raw.decode("utf-8", "ignore"))
        results = payload.get("results") if isinstance(payload, dict) else None
        best = pick_best_result(results or [], album_title, artist)
        if best is None:
            return None
        artwork = str(best.get("artworkUrl100") or best.get("artworkUrl60") or "")
        if not artwork:
            return None
        data = _http_get_bytes_retry(upgrade_artwork_url(artwork), timeout)
        # JPEG/PNG/GIF/WebP reales traen firma completa; otra cosa es
        # un error HTML (validador único: core.http_body).
        return data if image_signature_ok(data) else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin portada
        logger.debug("core/music_cover_downloader.py:search_itunes_cover fallo ignorado: %r", exc)
        return None


class MusicCoverDownloaderThread(QThread):
    """Hilo que descarga portadas de álbumes (progreso + resumen)."""

    progress = Signal(int, int, str)
    downloaded = Signal(str)
    completed = Signal(object)

    def __init__(
        self,
        albums: list[dict[str, Any]],
        poster_dir: str | Path,
        *,
        timeout: float = 15.0,
        force: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        # Título/año reales desde las tags de las pistas (la carpeta
        # miente: "Carlos Baute" como álbum, nombres truncados…).
        self._albums = [
            enrich_album_search_fields(a)
            for a in (albums or []) if isinstance(a, dict)
        ]
        self._poster_dir = Path(poster_dir)
        self._timeout = float(timeout)
        self._force = bool(force)

    def run(self) -> None:  # noqa: D401 - Qt API
        downloaded: list[str] = []
        already: list[str] = []
        errors: list[str] = []
        cancelled = False
        total = len(self._albums)
        try:
            for index, album in enumerate(self._albums):
                if self.isInterruptionRequested():
                    cancelled = True
                    break
                album_id = str(album.get("id") or "")
                title = str(album.get("title") or "Álbum")
                artist = str(album.get("artist") or "")
                # Título real de tags si el llamante lo enriqueció.
                search_title = (
                    str(album.get("search_title") or "").strip() or title
                )
                raw_year = album.get("year")
                year = (
                    int(raw_year)
                    if is_int_no_bool(raw_year)
                    else None
                )
                try:
                    if not self._force and downloaded_music_cover(
                        album_id, base=self._poster_dir
                    ):
                        already.append(album_id)
                    else:
                        data = search_deezer_cover(
                            search_title, artist, year=year, timeout=self._timeout
                        ) or search_itunes_cover(
                            search_title, artist, timeout=self._timeout
                        )
                        if data and save_music_cover(
                            album_id, data, self._poster_dir
                        ):
                            downloaded.append(album_id)
                            self.downloaded.emit(album_id)
                        else:
                            errors.append(album_id)
                except Exception as exc:  # noqa: BLE001 - por álbum, nunca aborta el lote
                    logger.debug(
                        "core/music_cover_downloader.py:run fallo ignorado: %r", exc
                    )
                    errors.append(album_id)
                try:
                    self.progress.emit(index + 1, total, f"{artist} — {title}".strip(" —"))
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("core/music_cover_downloader.py: fallo ignorado %r", exc)
                time.sleep(0.35)  # cortesía: iTunes limita por ráfaga (403)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.warning(
                "core/music_cover_downloader.py:run error del lote: %r", exc)
        # Fallo total del lote (sin red o servicios caídos): visible a
        # nivel warning para que no pase inadvertido en producción;
        # los fallos por álbum individuales quedan en debug vía el
        # resumen que la UI ya muestra ("N descargadas / M sin encontrar").
        if errors and not downloaded and not already and not cancelled:
            logger.warning(
                "core/music_cover_downloader.py:run %d portada(s) sin "
                "descargar y ninguna conseguida (sin red o servicios "
                "caídos)", len(errors))
        try:
            self.completed.emit({
                "downloaded": downloaded,
                "already_had": already,
                "errors": errors,
                "cancelled": cancelled,
            })
        except RuntimeError:
            pass
