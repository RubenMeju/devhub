"""Poster downloader thread for the Ocio tab.

For each video found on disk without a local poster, it queries TMDB for a
best poster and downloads it to ~/.local/share/devhub/media_posters/.
Runs in its own QThread so the UI never freezes while downloading.
"""

from __future__ import annotations

import re
import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal, QThread

import time

from core.config import MEDIA_POSTERS_DIR
from core.media_manager import (
    MediaManager,
    _stable_id,
    apply_tmdb_record,
    extract_year,
    get_tmdb_record,
    save_tmdb_record,
)
from core.tmdb_client import (
    TMDBClient,
    TMDBError,
    TMDBInvalidAPIKeyError,
    TMDBRateLimitError,
    TMDBNoResultsError,
)

# Pause between TMDB lookups so bulk downloads stay under the rate limit.
_TMDB_PACING_SECONDS = 0.6


def download_image(url: str, dest_path: Path, timeout: float = 15.0) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "devhub/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = resp.read()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        return True
    except Exception:
        return False


class PosterDownloader(QObject):
    """Worker object that downloads missing posters.

    Signals:
        progress(int, int, str): current index, total, current title
        downloaded(str): path of downloaded poster file
        completed(dict): result summary with movies, series, counters
    """

    progress = Signal(int, int, str)
    downloaded = Signal(str)
    completed = Signal(object)

    def __init__(
        self,
        manager: MediaManager,
        folders: str | Path | list[str | Path],
        api_key: str | None = None,
        poster_dir: Path | str | None = None,
        timeout: float = 15.0,
        kinds: str | list[str | None] | None = None,
    ):
        super().__init__()
        self._manager = manager
        if isinstance(folders, (str, Path)):
            folders = [folders]
        self._folders = [Path(f).expanduser() for f in folders]
        if kinds is None:
            kinds = [None] * len(self._folders)
        elif isinstance(kinds, str):
            kinds = [kinds] * len(self._folders)
        self._kinds = list(kinds) + [None] * max(0, len(self._folders) - len(kinds))
        self._api_key = api_key or ""
        self._poster_dir = Path(poster_dir).expanduser() if poster_dir else Path(MEDIA_POSTERS_DIR)
        self._poster_dir.mkdir(parents=True, exist_ok=True)
        self._timeout = timeout
        self._interrupted = False

    @property
    def poster_dir(self) -> Path:
        return self._poster_dir

    def requestInterruption(self) -> None:
        self._interrupted = True

    def _cancelled_result(self, movies, series, downloaded_paths, already_had, errors):
        return self._result(
            movies,
            series,
            downloaded_paths,
            already_had,
            errors,
            "Descarga cancelada por el usuario",
            cancelled=True,
        )

    def _query_tmdb(self, client: TMDBClient, kind: str, title: str, year: int | None):
        """find_details with one polite retry after rate limiting."""
        try:
            return client.find_details(kind, title, year=year, include_videos=False)
        except TMDBRateLimitError:
            time.sleep(12.0)
            return client.find_details(kind, title, year=year, include_videos=False)

    def _resolve_movie(
        self,
        client: TMDBClient,
        item: dict[str, Any],
        index: int,
        total: int,
        downloaded_paths: list[str],
        already_had: list[str],
        errors: list[str],
    ) -> bool:
        """Resolve one movie. Returns False when interrupted."""
        title = item.get("title", "")
        year = item.get("year") or extract_year(item.get("path", ""))
        item_id = item.get("id", "")

        # Reuse previous TMDB resolution when available (no network).
        record = get_tmdb_record(item_id) if item_id else None
        if record:
            apply_tmdb_record(item, record)
            title = item.get("title", title)
            if item.get("year") is not None:
                year = item.get("year")

        dest = self._poster_dir / f"{item_id}.jpg" if item_id else None

        # Resolve via TMDB (official title + synopsis + poster), even when
        # a poster already exists on disk: metadata still gets corrected.
        if record is None:
            time.sleep(_TMDB_PACING_SECONDS)
            try:
                details = self._query_tmdb(client, "movie", title, year)
            except (TMDBError, TMDBInvalidAPIKeyError, TMDBRateLimitError, TMDBNoResultsError):
                errors.append(f"{title}: error de TMDB")
                self.progress.emit(index, total, title)
                return True

            if details.get("error"):
                # Retry without a leading collection number ("53 Atlantis...").
                trimmed = re.sub(r"^\d{1,3}[\s.\-_]+", "", title).strip()
                if len(trimmed) >= 3 and trimmed != title:
                    try:
                        retry = self._query_tmdb(client, "movie", trimmed, year)
                    except (TMDBError, TMDBInvalidAPIKeyError, TMDBRateLimitError, TMDBNoResultsError):
                        retry = {"error": True}
                    if not retry.get("error"):
                        details = retry
            if details.get("error"):
                errors.append(f"{title}: sin resultados en TMDB")
                self.progress.emit(index, total, title)
                return True

            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year") or year,
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            if item_id:
                save_tmdb_record(item_id, record)
            apply_tmdb_record(item, record)
            title = item.get("title", title)

        # Posters already on disk are kept (metadata above is now correct).
        existing_poster = item.get("poster")
        if existing_poster and Path(existing_poster).is_file():
            already_had.append(title)
            self.progress.emit(index, total, title)
            return True
        if dest is not None and dest.is_file():
            already_had.append(title)
            item["poster"] = str(dest)
            self.progress.emit(index, total, title)
            return True

        poster_url = (record or {}).get("poster_url")
        if not poster_url:
            errors.append(f"{title}: TMDB sin póster")
            self.progress.emit(index, total, title)
            return True

        if dest is not None and download_image(poster_url, dest, self._timeout):
            downloaded_paths.append(str(dest))
            item["poster"] = str(dest)
            self.downloaded.emit(str(dest))
        else:
            errors.append(f"{title}: fallo al descargar la imagen")

        self.progress.emit(index, total, title)
        return True

    def _resolve_show(
        self,
        client: TMDBClient,
        show_key: str,
        episodes: list[dict[str, Any]],
        index: int,
        total: int,
        downloaded_paths: list[str],
        already_had: list[str],
        errors: list[str],
    ) -> bool:
        """Resolve one whole series with a single TMDB search.

        The poster is downloaded once and shared by every episode; the
        official title/synopsis is saved per-episode and under the show key.
        """
        from core.media_manager import show_cache_key, show_poster_path, show_search_title

        display = str(episodes[0].get("show") or episodes[0].get("title") or show_key)
        cache_key = show_cache_key(show_key)
        record = get_tmdb_record(cache_key)
        if record:
            for ep in episodes:
                apply_tmdb_record(ep, record)
                ep["show"] = ep.get("title", ep.get("show"))
                if ep.get("id"):
                    save_tmdb_record(ep["id"], record)
            display = str(record.get("title") or display)

        dest = show_poster_path(show_key, self._poster_dir)

        # Resolve metadata first, even when the poster file already exists.
        if record is None:
            time.sleep(_TMDB_PACING_SECONDS)
            try:
                details = self._query_tmdb(
                    client, "series", show_search_title(display), None
                )
            except (TMDBError, TMDBInvalidAPIKeyError, TMDBRateLimitError, TMDBNoResultsError):
                errors.append(f"{display}: error de TMDB")
                self.progress.emit(index, total, display)
                return True

            if details.get("error"):
                errors.append(f"{display}: sin resultados en TMDB")
                self.progress.emit(index, total, display)
                return True

            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year"),
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            save_tmdb_record(cache_key, record)
            for ep in episodes:
                if ep.get("id"):
                    save_tmdb_record(ep["id"], record)
                apply_tmdb_record(ep, record)
                ep["show"] = ep.get("title", ep.get("show"))
            display = str(record.get("title") or display)

        # Shared poster already on disk: reuse it, metadata now corrected.
        if dest.is_file():
            for ep in episodes:
                if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                    ep["poster"] = str(dest)
            already_had.append(display)
            self.progress.emit(index, total, display)
            return True

        poster_url = (record or {}).get("poster_url")
        if not poster_url:
            errors.append(f"{display}: TMDB sin póster")
            self.progress.emit(index, total, display)
            return True

        if download_image(poster_url, dest, self._timeout):
            downloaded_paths.append(str(dest))
            for ep in episodes:
                if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                    ep["poster"] = str(dest)
            self.downloaded.emit(str(dest))
        else:
            errors.append(f"{display}: fallo al descargar la imagen")

        self.progress.emit(index, total, display)
        return True

    def run(self) -> None:  # noqa: D401 - QThread entry point
        movies: list[dict[str, Any]] = []
        series: list[dict[str, Any]] = []
        try:
            for folder, kind in zip(self._folders, self._kinds):
                m, s = self._manager.scan_folder(folder, kind=kind)
                movies.extend(m)
                series.extend(s)
        except Exception as exc:  # pragma: no cover - defensive
            self.completed.emit(self._result(movies, series, [], [], [], f"Error al escanear las carpetas: {exc}"))
            return

        # Group series episodes per show (same merging as the UI grid):
        # one TMDB query each.
        from core.media_manager import build_series_groups

        shows: dict[str, list[dict[str, Any]]] = {}
        for group in build_series_groups(series):
            key = str(group.get("show_key") or "?")
            episodes: list[dict[str, Any]] = []
            for season in sorted((group.get("seasons") or {}).keys()):
                episodes.extend((group.get("seasons") or {})[season])
            shows[key] = episodes

        total = len(movies) + len(shows)
        if total == 0:
            self.completed.emit(self._result(movies, series, [], [], [], "No hay archivos de vídeo encontrados"))
            return

        if not self._api_key:
            self.completed.emit(self._result(movies, series, [], [], [], "No hay clave de API de TMDB configurada"))
            return

        client = TMDBClient(self._api_key)
        downloaded_paths: list[str] = []
        already_had: list[str] = []
        errors: list[str] = []

        index = 0
        for item in movies:
            if self._interrupted:
                self.completed.emit(
                    self._cancelled_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            index += 1
            self._resolve_movie(
                client, item, index, total, downloaded_paths, already_had, errors
            )

        for show_key, episodes in shows.items():
            if self._interrupted:
                self.completed.emit(
                    self._cancelled_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            index += 1
            self._resolve_show(
                client, show_key, episodes, index, total, downloaded_paths, already_had, errors
            )

        self.completed.emit(self._result(movies, series, downloaded_paths, already_had, errors, None))

    @staticmethod
    def _result(
        movies: list[dict[str, Any]],
        series: list[dict[str, Any]],
        downloaded: list[str],
        already_had: list[str],
        errors: list[str],
        error: str | None,
        *,
        cancelled: bool = False,
    ) -> dict[str, Any]:
        return {
            "movies": movies,
            "series": series,
            "downloaded": downloaded,
            "already_had": already_had,
            "errors": errors,
            "error": error,
            "cancelled": cancelled,
        }

    @staticmethod
    def _download_show_poster(
        show_key: str,
        show_title: str,
        api_key: str,
        poster_dir: Path = Path(MEDIA_POSTERS_DIR),
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Download (or refresh) the shared poster of a whole series."""
        from core.media_manager import (
            apply_tmdb_record,
            get_tmdb_record,
            save_tmdb_record,
            show_cache_key,
            show_poster_path,
            show_search_title,
        )
        from core.tmdb_client import TMDBClient, download_image

        client = TMDBClient(api_key)
        cache_key = show_cache_key(show_key)
        record = get_tmdb_record(cache_key)
        if record is None:
            details = client.find_details(
                "series", show_search_title(show_title), None, include_videos=False
            )
            if details.get("error"):
                return {"error": f"{show_title}: sin resultados en TMDB", "downloaded": False}
            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year"),
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            save_tmdb_record(cache_key, record)

        poster_url = (record or {}).get("poster_url")
        if not poster_url:
            return {"error": f"{show_title}: TMDB sin póster", "downloaded": False}

        dest = show_poster_path(show_key, poster_dir)
        ok = download_image(poster_url, dest, timeout)
        return {"downloaded": ok, "error": None if ok else "error al descargar"}

    @staticmethod
    def _download_single_poster(
        item: dict[str, Any],
        api_key: str,
        poster_dir: Path = Path(MEDIA_POSTERS_DIR),
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Descarga póster para un solo item (película o episodio) usando TMDB."""
        import urllib.request
        from core.tmdb_client import TMDBClient, download_image

        # Series episodes share the show poster: delegate to the show flow.
        if item.get("kind") == "series" and item.get("show_key"):
            return PosterDownloader._download_show_poster(
                str(item.get("show_key")),
                str(item.get("show") or item.get("title") or ""),
                api_key,
                poster_dir,
                timeout,
            )

        client = TMDBClient(api_key)
        kind = item.get("kind", "movie")
        title = item.get("title", "")
        year = item.get("year") or (
            extract_year(item.get("path", "")) if kind == "movie" else None
        )

        record = get_tmdb_record(item.get("id", ""))
        if record:
            apply_tmdb_record(item, record)
            title = item.get("title", title)
        else:
            details = client.find_details(
                kind,
                title,
                year=year if kind == "movie" else None,
                include_videos=False,
            )
            if details.get("error"):
                return {"error": f"{title}: sin resultados en TMDB", "downloaded": False}
            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year") or year,
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            save_tmdb_record(item.get("id", ""), record)
            apply_tmdb_record(item, record)
            title = item.get("title", title)

        poster_url = (record or {}).get("poster_url")
        if not poster_url:
            return {"error": f"{title}: TMDB sin póster", "downloaded": False}

        dest = poster_dir / f"{item['id']}.jpg"
        if dest.is_file():
            item["poster"] = str(dest)
            return {"already_had": True, "downloaded": True}
        ok = download_image(poster_url, dest, timeout)
        if ok:
            item["poster"] = str(dest)
        return {"downloaded": ok, "error": None if ok else "error al descargar"}


class PosterDownloaderThread(QThread):
    """QThread wrapper that forwards PosterDownloader signals to the UI."""

    progress = Signal(int, int, str)
    downloaded = Signal(str)
    completed = Signal(object)

    def __init__(
        self,
        manager: MediaManager,
        folders: str | Path | list[str | Path],
        api_key: str | None = None,
        poster_dir: Path | str | None = None,
        timeout: float = 15.0,
        kinds: str | list[str | None] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._downloader = PosterDownloader(manager, folders, api_key, poster_dir, timeout, kinds)
        self._downloader.progress.connect(self.progress)
        self._downloader.downloaded.connect(self.downloaded)
        self._downloader.completed.connect(self.completed)

    def run(self) -> None:  # noqa: D401 - QThread entry point
        self._downloader.run()
