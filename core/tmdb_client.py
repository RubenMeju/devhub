"""TMDB (TheMovieDB) API client for fetching movie/series posters and details.

Uses urllib.request (stdlib) to avoid extra dependencies.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable


class TMDBError(Exception):
    """Base exception for TMDB client errors."""

    pass


class TMDBNoResultsError(TMDBError):
    """Raised when no results found for a search."""

    pass


class TMDBInvalidAPIKeyError(TMDBError):
    """Raised when API key is invalid (HTTP 401)."""

    pass


class TMDBRateLimitError(TMDBError):
    """Raised when rate limited (HTTP 429)."""

    pass


class TMDBRequestAbortedError(TMDBError):
    """Raised when a cooperative guard aborts a request before sending it.

    Fase 2C: la guarda de vigencia (``on_request``) lanza esta excepción
    con ``reason`` en {"interrupted", "locked", "stale"} en lugar de
    permitir que la petición salga. Debe propagarse siempre: ningún
    ``except TMDBError`` que envuelva trabajo guardado puede capturarla
    (H1). No contiene la API key ni ningún secreto.
    """

    def __init__(self, reason: str = "stale"):
        super().__init__("Petición TMDB abortada por la guarda cooperativa.")
        self.reason = reason


BASE_URL = "https://api.themoviedb.org/3"
MAX_JSON_BYTES = 2 * 1024 * 1024
IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
IMAGE_HOST = "image.tmdb.org"
DEFAULT_LANGUAGE = "es-ES"
DEFAULT_POSTER_SIZE = "w500"  # 500px wide, good for thumbnails
DEFAULT_BACKDROP_SIZE = "w1280"  # 1280px wide, good for detail backgrounds


def _extract_year(text: str) -> int | None:
    match = re.search(r"(19|20)\d{2}", text or "")
    if not match:
        return None
    year = int(match.group(0))
    if 1900 <= year <= 2100:
        return year
    return None


def is_allowed_image_url(url: str) -> bool:
    """True si ``url`` es HTTPS hacia el CDN de imágenes de TMDB.

    Las URLs de póster salen de registros cacheados (``poster_url``);
    sin esta allowlist un registro envenenado podría apuntar a la LAN
    o a metadatos cloud (SSRF). Solo ``IMAGE_HOST`` exacto y HTTPS:
    ``urlparse().hostname`` ya descarta trucos tipo
    ``https://image.tmdb.org@evil.com/`` (hostname = evil.com).
    """
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urllib.parse.urlparse(url)
    except (TypeError, ValueError):
        return False
    if parsed.scheme != "https":
        return False
    return (parsed.hostname or "").lower() == IMAGE_HOST


_YOUTUBE_HOSTS = {"www.youtube.com", "youtube.com", "www.youtube-nocookie.com"}
_YOUTUBE_KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def safe_trailer_url(raw: object) -> str | None:
    """URL de tráiler YouTube normalizada, o None si no es exactamente eso.

    Las ``trailer_url`` vienen de la API de TMDB o de cachés locales
    («novedades»): copiarlas sin validar permitiría que un registro
    envenenado abriera cualquier esquema/host (``file:``, phishing…)
    al pulsar el botón de tráiler. Solo se acepta
    ``https://www.youtube.com/watch?v=<id válido>`` — cualquier otro
    parámetro se descarta al normalizar.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = urllib.parse.urlparse(raw.strip())
    except (TypeError, ValueError):
        return None
    if parsed.scheme.lower() != "https":
        return None
    if (parsed.hostname or "").lower() not in _YOUTUBE_HOSTS:
        return None
    if parsed.path != "/watch":
        return None
    values = urllib.parse.parse_qs(parsed.query).get("v") or []
    if not values or not _YOUTUBE_KEY_RE.fullmatch(values[0]):
        return None
    return f"https://www.youtube.com/watch?v={values[0]}"


class TMDBClient:
    """Simple synchronous TMDB API client."""

    def __init__(
        self,
        api_key: str,
        language: str = DEFAULT_LANGUAGE,
        timeout: float = 5.0,
        on_request: Callable[[], None] | None = None,
    ):
        if not api_key or not api_key.strip():
            raise TMDBError("API key is required")
        self._api_key = api_key.strip()
        self._language = language
        self._timeout = timeout
        # Guarda cooperativa (Fase 2C, H1/H5): se invoca al inicio de cada
        # petición HTTP y puede lanzar TMDBRequestAbortedError. Sin guarda
        # el comportamiento es idéntico al histórico.
        self._on_request = on_request

    def _build_url(self, endpoint: str, params: dict[str, Any] | None = None) -> str:
        if params is None:
            params = {}
        # La clave NUNCA va en la URL (query): viaja solo en el header
        # Authorization Bearer de _request, para que no pueda acabar
        # en logs, mensajes de error ni historiales de proxy.
        params.setdefault("language", self._language)
        query = urllib.parse.urlencode(params)
        return f"{BASE_URL}{endpoint}?{query}"

    def _request(self, url: str) -> dict[str, Any]:
        if self._on_request is not None:
            self._on_request()
        req = urllib.request.Request(  # noqa: S310 - BASE_URL constante; clave solo en header
            url,
            headers={
                "User-Agent": "devhub/1.0",
                "Authorization": f"Bearer {self._api_key}",
            },
        )
        try:
            # Redirects revalidados por salto: un 302 del endpoint no
            # debe poder llevar el Bearer a otro host ni bajar a http.
            from core.http_body import deadline_after, open_allowed_url

            with open_allowed_url(
                req, timeout=self._timeout, allowed_hosts={"api.themoviedb.org"}
            ) as resp:
                from core.http_body import read_body_bounded

                raw_bytes = read_body_bounded(
                    resp, MAX_JSON_BYTES, deadline=deadline_after(self._timeout * 3)
                )
                if len(raw_bytes) > MAX_JSON_BYTES:
                    raise TMDBError("Respuesta de TMDB demasiado grande")
                raw = raw_bytes.decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise TMDBInvalidAPIKeyError("API key inválida o no autorizada") from exc
            if exc.code == 429:
                raise TMDBRateLimitError("Límite de tasa excedido, intenta más tarde") from exc
            raise TMDBError(f"Error HTTP {exc.code}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise TMDBError(f"Error de red: {exc.reason}") from exc
        except Exception as exc:
            # Sin interpolar exc: su texto puede contener la URL (y en
            # logs ajenos, cualquier secreto). La causa queda encadenada
            # para depuracion local sin filtrarla al mensaje.
            raise TMDBError("Error inesperado durante la petición") from exc

        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TMDBError("Respuesta no es JSON válido") from exc

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    def search_movie(self, query: str, year: int | None = None) -> list[dict[str, Any]]:
        """Search for movies by title. Returns list of movie dicts."""
        params = {"query": query, "include_adult": "false"}
        if year:
            params["year"] = str(year)
        data = self._request(self._build_url("/search/movie", params))
        return data.get("results", [])

    def search_tv(self, query: str) -> list[dict[str, Any]]:
        """Search for TV series by title. Returns list of TV dicts."""
        params = {"query": query, "include_adult": "false"}
        data = self._request(self._build_url("/search/tv", params))
        return data.get("results", [])

    # ------------------------------------------------------------------
    # Details
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_tmdb_id(value: object, label: str) -> int:
        """ID TMDB válido: entero positivo (nunca bool ni string).

        Sin validar, un id no entero procedente de JSON de servidor
        atravesaría segmentos de ruta dentro del host de la API vía
        el f-string de la URL.
        """
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise TMDBError(f"{label} inválido")
        return value

    def get_movie_details(self, movie_id: int) -> dict[str, Any] | None:
        """Get full movie details including poster_path, overview, year, rating, runtime, genres."""
        movie_id = self._validate_tmdb_id(movie_id, "movie_id")
        data = self._request(self._build_url(f"/movie/{movie_id}"))
        return data if data else None

    def get_tv_details(self, tv_id: int) -> dict[str, Any] | None:
        """Get full TV series details including poster_path, overview, year, rating, seasons, episodes."""
        tv_id = self._validate_tmdb_id(tv_id, "tv_id")
        data = self._request(self._build_url(f"/tv/{tv_id}"))
        return data if data else None

    # ------------------------------------------------------------------
    # Videos (trailer)
    # ------------------------------------------------------------------
    def get_movie_videos(self, movie_id: int) -> list[dict[str, Any]]:
        """Return the list of video entries for a movie on TMDB."""
        movie_id = self._validate_tmdb_id(movie_id, "movie_id")
        data = self._request(self._build_url(f"/movie/{movie_id}/videos"))
        return data.get("results", [])

    def get_tv_videos(self, tv_id: int) -> list[dict[str, Any]]:
        """Return the list of video entries for a show on TMDB."""
        tv_id = self._validate_tmdb_id(tv_id, "tv_id")
        data = self._request(self._build_url(f"/tv/{tv_id}/videos"))
        return data.get("results", [])

    # ------------------------------------------------------------------
    # Image URLs
    # ------------------------------------------------------------------
    def get_poster_url(self, poster_path: str | None, size: str = DEFAULT_POSTER_SIZE) -> str | None:
        """Build full poster image URL from TMDB poster_path."""
        if not poster_path or not isinstance(poster_path, str):
            return None
        import re as _re

        if not _re.fullmatch(r"/[A-Za-z0-9/._-]+", poster_path):
            return None
        if ".." in poster_path or "?" in poster_path or "#" in poster_path:
            return None
        return f"{IMAGE_BASE_URL}/{size}{poster_path}"

    def get_backdrop_url(self, backdrop_path: str | None, size: str = DEFAULT_BACKDROP_SIZE) -> str | None:
        """Build full backdrop image URL from TMDB backdrop_path."""
        if not backdrop_path or not isinstance(backdrop_path, str):
            return None
        import re as _re

        if not _re.fullmatch(r"/[A-Za-z0-9/._-]+", backdrop_path):
            return None
        if ".." in backdrop_path or "?" in backdrop_path or "#" in backdrop_path:
            return None
        return f"{IMAGE_BASE_URL}/{size}{backdrop_path}"

    def get_videos(self, kind: str, tmdb_id: int) -> list[dict[str, Any]]:
        """Return the video entries for a movie or TV show, depending on kind."""
        if kind == "series":
            return self.get_tv_videos(tmdb_id)
        return self.get_movie_videos(tmdb_id)

    # ------------------------------------------------------------------
    # Normalized lookup for a single media item
    # ------------------------------------------------------------------
    def find_details(
        self,
        kind: str,
        title: str,
        year: int | None = None,
        include_videos: bool = True,
    ) -> dict[str, Any]:
        """Search TMDB and return a normalized detail dictionary.

        The returned dict has: id, title, year, rating, overview, runtime,
        genres, poster_url, backdrop_url, trailer_url, tmdb_id, error.
        Pass ``include_videos=False`` to skip the trailer lookup (one less
        request per item, useful for bulk poster downloads).

        Error dicts carry a machine-readable ``code`` ("auth", "rate",
        "network", "empty"); ``TMDBRequestAbortedError`` always propagates
        (H1) and is never converted into an error dict.
        """
        try:
            if kind == "series":
                results = self.search_tv(title)
            else:
                results = self.search_movie(title, year=year)
        except TMDBRequestAbortedError:
            raise
        except TMDBInvalidAPIKeyError:
            return {"error": "Clave TMDB rechazada por el servidor", "code": "auth"}
        except TMDBRateLimitError:
            return {"error": "Límite de tasa de TMDB excedido", "code": "rate"}
        except TMDBError:
            return {"error": "Error de TMDB", "code": "network"}

        if not results:
            return {"error": "No se encontraron resultados", "code": "empty"}

        # Prefer exact match, then first result
        chosen = results[0]
        for entry in results:
            if entry.get("title") == title or entry.get("name") == title:
                chosen = entry
                break

        tmdb_id = chosen.get("id")
        if not tmdb_id:
            return {"error": "Resultado sin id válido"}

        try:
            if kind == "series":
                details = self.get_tv_details(tmdb_id) or {}
                videos = self.get_tv_videos(tmdb_id) if include_videos else []
            else:
                details = self.get_movie_details(tmdb_id) or {}
                videos = self.get_movie_videos(tmdb_id) if include_videos else []
        except TMDBRequestAbortedError:
            raise
        except TMDBInvalidAPIKeyError:
            return {"error": "Clave TMDB rechazada por el servidor", "code": "auth"}
        except TMDBRateLimitError:
            return {"error": "Límite de tasa de TMDB excedido", "code": "rate"}
        except TMDBError:
            details = {}
            videos = []

        release_date = details.get("release_date") or chosen.get("release_date") or ""
        first_air = details.get("first_air_date") or chosen.get("first_air_date") or ""
        runtime = details.get("runtime") or details.get("episode_run_time") or []
        runtime_min = runtime[0] if isinstance(runtime, list) and runtime else runtime

        return {
            "id": tmdb_id,
            "title": details.get("title") or details.get("name") or chosen.get("title") or title,
            "year": _extract_year(release_date) or _extract_year(first_air),
            "rating": details.get("vote_average"),
            "overview": details.get("overview") or "",
            "runtime": int(runtime_min) if runtime_min else None,
            "genres": [g.get("name") for g in details.get("genres", []) if g.get("name")],
            "poster_url": self.get_poster_url(details.get("poster_path") or chosen.get("poster_path")),
            "backdrop_url": self.get_backdrop_url(details.get("backdrop_path") or chosen.get("backdrop_path")),
            "trailer_url": self._pick_trailer(videos),
            "tmdb_id": tmdb_id,
            "error": None,
        }

    @staticmethod
    def _pick_trailer(videos: list[dict[str, Any]]) -> str | None:
        """Pick the first official YouTube trailer/teaser from a video list."""
        for item in videos:
            if item.get("site") != "YouTube":
                continue
            if item.get("type") not in ("Trailer", "Teaser"):
                continue
            key = item.get("key")
            # La key viene del servidor: solo IDs de YouTube plausibles
            # (sin &, ?, #, espacios...) entran en la URL mostrada.
            if isinstance(key, str) and _YOUTUBE_KEY_RE.fullmatch(key):
                return safe_trailer_url(f"https://www.youtube.com/watch?v={key}")
        return None

    # ------------------------------------------------------------------
    # Estrenos de cine (Novedades del Inicio de Ocio)
    # ------------------------------------------------------------------
    def get_now_playing(
        self, page: int = 1, region: str = "ES"
    ) -> list[dict[str, Any]]:
        """Películas actualmente en cartelera (endpoint ``/movie/now_playing``)."""
        params: dict[str, Any] = {"page": str(max(1, int(page))), "region": region}
        data = self._request(self._build_url("/movie/now_playing", params))
        results = data.get("results", [])
        return results if isinstance(results, list) else []

    def get_upcoming(self, page: int = 1, region: str = "ES") -> list[dict[str, Any]]:
        """Próximos estrenos de cine (endpoint ``/movie/upcoming``)."""
        params: dict[str, Any] = {"page": str(max(1, int(page))), "region": region}
        data = self._request(self._build_url("/movie/upcoming", params))
        results = data.get("results", [])
        return results if isinstance(results, list) else []

    def get_now_playing_details(
        self, limit: int = 15, region: str = "ES"
    ) -> list[dict[str, Any]]:
        """Estrenos de cine normalizados para la fila Novedades del Inicio.

        Combina ``now_playing`` (pág. 1-2) + ``upcoming`` (pág. 1) y
        devuelve dicts listos para los rails: ``id="tmdb-<id>"``,
        ``kind="movie"``, ``external=True`` (no están en la biblioteca),
        con ``poster`` local aún sin resolver (lo rellena
        ``core/tmdb_novedades.py`` descargando a caché). Ordenados por
        ``release_date`` descendente, sin duplicados.

        La llamada es síncrona (uso desde worker en fondo). Los errores
        de guarda (``TMDBRequestAbortedError``) siempre propagan; el
        resto de errores TMDB propagan como ``TMDBError`` para que el
        llamante decida el fallback a caché.
        """

        def _norm(entry: dict[str, Any]) -> dict[str, Any] | None:
            if not isinstance(entry, dict):
                return None
            try:
                tmdb_id = int(entry.get("id") or 0)
            except (TypeError, ValueError):
                return None
            if tmdb_id <= 0:
                return None
            title = str(
                entry.get("title") or entry.get("original_title") or ""
            ).strip()
            if not title:
                return None
            release = str(entry.get("release_date") or "")
            year = _extract_year(release)
            rating = entry.get("vote_average")
            try:
                rating_f = float(rating) if rating is not None else None
            except (TypeError, ValueError):
                rating_f = None
            genres_ids = entry.get("genre_ids")
            return {
                "id": f"tmdb-{tmdb_id}",
                "tmdb_id": tmdb_id,
                "title": title,
                "kind": "movie",
                "year": year,
                "rating": rating_f,
                "overview": str(entry.get("overview") or ""),
                "poster_path": entry.get("poster_path"),
                "backdrop_path": entry.get("backdrop_path"),
                "poster_url": self.get_poster_url(entry.get("poster_path")),
                "backdrop_url": self.get_backdrop_url(entry.get("backdrop_path")),
                "poster": None,  # ruta local: la resuelve tmdb_novedades
                "release_date": release,
                "external": True,
                "genres": [],
                "_genre_ids": list(genres_ids)
                if isinstance(genres_ids, list)
                else [],
            }

        seen: dict[int, dict[str, Any]] = {}
        for endpoint in (self.get_now_playing, self.get_upcoming):
            pages = (1, 2) if endpoint is self.get_now_playing else (1,)
            for page in pages:
                for entry in endpoint(page=page, region=region):
                    item = _norm(entry)
                    if item is not None and item["tmdb_id"] not in seen:
                        seen[item["tmdb_id"]] = item
        items = list(seen.values())
        items.sort(key=lambda it: str(it.get("release_date") or ""), reverse=True)
        return items[: max(1, int(limit))]

    # ------------------------------------------------------------------
    # Convenience helpers used by poster_downloader
    # ------------------------------------------------------------------
    def find_best_poster_for_movie(self, title: str, year: int | None = None) -> str | None:
        """Search for a movie and return the best poster URL found."""
        results = self.search_movie(title, year)
        for movie in results:
            if movie.get("poster_path"):
                return self.get_poster_url(movie["poster_path"])
        return None

    def find_best_poster_for_tv(self, title: str) -> str | None:
        """Search for a TV series and return the best poster URL found."""
        results = self.search_tv(title)
        for show in results:
            if show.get("poster_path"):
                return self.get_poster_url(show["poster_path"])
        return None


def download_image(url: str, dest_path: Path, timeout: float = 15.0) -> bool:
    """Download an image from URL to dest_path. Returns True on success.

    Solo se aceptan URLs HTTPS de ``IMAGE_HOST`` (ver
    ``is_allowed_image_url``): la URL viene de registros cacheados y
    una manipulada no debe poder apuntar a la red local.
    """
    import os as _os
    import tempfile as _tempfile

    if not is_allowed_image_url(url):
        return False
    _MAX_IMAGE_BYTES = 10 * 1024 * 1024
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "devhub/1.0"})  # noqa: S310 - URL validada con is_allowed_image_url
        from core.http_body import open_allowed_url

        with open_allowed_url(
            req, timeout=timeout, allowed_hosts={IMAGE_HOST}
        ) as resp:
            if resp.status != 200:
                return False
            ctype = ""
            try:
                ctype = (resp.headers.get_content_type() or "").lower()
            except (AttributeError, TypeError, ValueError):
                ctype = ""
            if ctype and not ctype.startswith("image/"):
                return False
            from core.http_body import deadline_after, read_body_bounded

            data = read_body_bounded(
                resp, _MAX_IMAGE_BYTES, deadline=deadline_after(timeout * 2)
            )
            if len(data) > _MAX_IMAGE_BYTES:
                return False
        from core.http_body import image_signature_ok

        if not image_signature_ok(data):
            return False
        dest_path = Path(dest_path)
        try:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        fd = None
        tmp_name = ""
        try:
            fd, tmp_name = _tempfile.mkstemp(
                prefix=".poster-", suffix=".tmp", dir=str(dest_path.parent)
            )
            try:
                if hasattr(_os, "fchmod"):
                    _os.fchmod(fd, 0o600)
            except (OSError, AttributeError):
                pass
            with _os.fdopen(fd, "wb") as fh:
                fd = None
                fh.write(data)
                try:
                    fh.flush()
                    _os.fsync(fh.fileno())
                except OSError:
                    pass
            _os.replace(tmp_name, dest_path)
            try:
                _os.chmod(dest_path, 0o600)
            except OSError:
                pass
        except Exception:  # noqa: BLE001 - limpieza garantizada del temporal; contrato False
            try:
                if fd is not None:
                    _os.close(fd)
            except OSError:
                pass
            try:
                if tmp_name:
                    _os.unlink(tmp_name)
            except OSError:
                pass
            return False
        return True
    except Exception:  # noqa: BLE001 - contrato: download_image nunca lanza
        return False