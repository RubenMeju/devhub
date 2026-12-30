"""Poster downloader thread for the Ocio tab.

For each video found on disk without a local poster, it queries TMDB for a
best poster and downloads it to ~/.local/share/devhub/media_posters/.
Runs in its own QThread so the UI never freezes while downloading.
"""

from __future__ import annotations

import re
import threading
import urllib.request
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal, QThread

from core.config import MEDIA_POSTERS_DIR
from core.media_manager import (
    MediaManager,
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
    TMDBRequestAbortedError,
    is_allowed_image_url,
)
from core.tmdb_key_store import TmdbKeyStore, TmdbSnapshot
from core.tmdb_provider import make_tmdb_guard

# Pause between TMDB lookups so bulk downloads stay under the rate limit.
_TMDB_PACING_SECONDS = 0.6
# Pausa entre búsquedas en fuentes públicas sin clave (cortesía/rate limit).
_PUBLIC_PACING_SECONDS = 0.8
# Backoff slices: waits are split so interruption/lock/rotation abort fast.
_SLEEP_SLICE_SECONDS = 0.5


def _public_image_bytes(
    kind: str,
    title: str,
    year: int | None,
    timeout: float,
    on_request: Callable[[], None] | None = None,
) -> bytes | None:
    """Busca y descarga una portada en fuentes públicas sin API key.

    Devuelve bytes de imagen válidos o None si no hay coincidencia, falla
    la red o la imagen no pasa la firma. Las excepciones de ``on_request``
    (cancelación cooperativa) se propagan.
    """
    from core.media_poster_sources import download_public_poster, find_public_poster

    hit = find_public_poster(
        kind,
        title,
        year,
        timeout=min(float(timeout), 10.0),
        on_request=on_request,
    )
    if hit is None:
        return None
    return download_public_poster(hit, timeout=timeout, on_request=on_request)


def _public_fallback_persist(
    store: TmdbKeyStore,
    generation: int,
    kind: str,
    title: str,
    year: int | None,
    dest: Path | None,
    timeout: float,
    guard: Callable[[], None],
    *,
    item: dict[str, Any] | None = None,
    episodes: list[dict[str, Any]] | None = None,
    downloaded_paths: list[str] | None = None,
    emit: Callable[[str], None] | None = None,
) -> str:
    """Descarga un póster público y lo persiste si la sesión sigue fresca.

    Devuelve un estado textual para que el llamante TMDB decida el
    mensaje: ``"no_source"``, ``"no_dest"``, ``"failed_save"``,
    ``"downloaded"``, ``"already"`` o ``"aborted"`` (la sesión cambió;
    no se escribió nada). Los bytes se descargan con la guarda TMDB.
    """
    if dest is not None and dest.is_file():
        if item is not None:
            item["poster"] = str(dest)
        if episodes is not None:
            for ep in episodes:
                if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                    ep["poster"] = str(dest)
        return "already"
    if dest is None:
        return "no_dest"
    data = _public_image_bytes(kind, title, year, timeout, guard)
    if data is None:
        return "no_source"
    written: dict[str, bool] = {"ok": False}

    def _persist() -> None:
        if dest is not None and _write_image_bytes(data, dest):
            written["ok"] = True
            if item is not None:
                item["poster"] = str(dest)
            if episodes is not None:
                for ep in episodes:
                    if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                        ep["poster"] = str(dest)
            if downloaded_paths is not None:
                downloaded_paths.append(str(dest))
            if emit is not None:
                emit(str(dest))

    if not store.persist_if_fresh(generation, _persist):
        return "aborted"
    return "downloaded" if written.get("ok") else "failed_save"


def _static_public_fallback(
    store: TmdbKeyStore,
    generation: int,
    kind: str,
    title: str,
    year: int | None,
    dest: Path,
    timeout: float,
    guard: Callable[[], None],
    *,
    item: dict[str, Any] | None = None,
    episodes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resultado dict del fallback público para las descargas individuales."""
    try:
        status = _public_fallback_persist(
            store,
            generation,
            kind,
            title,
            year,
            dest,
            timeout,
            guard,
            item=item,
            episodes=episodes,
        )
    except TMDBRequestAbortedError as exc:
        if exc.reason == "interrupted":
            return {
                "error": "Descarga cancelada por el usuario",
                "downloaded": False,
                "cancelled": True,
                "stale": False,
            }
        return {
            "error": "Operación detenida: la bóveda cambió durante la descarga",
            "downloaded": False,
            "cancelled": True,
            "stale": True,
        }
    if status == "aborted":
        return {
            "error": "Operación detenida: la bóveda cambió durante la descarga",
            "downloaded": False,
            "cancelled": True,
            "stale": True,
        }
    if status == "downloaded":
        return {"downloaded": True, "error": None}
    if status == "already":
        return {"already_had": True, "downloaded": True}
    if status == "no_dest":
        return {"error": f"{title}: identificador no válido", "downloaded": False}
    if status == "failed_save":
        return {"error": f"{title}: error al guardar la imagen", "downloaded": False}
    return {
        "error": f"{title}: sin póster en TMDB ni fuentes públicas",
        "downloaded": False,
    }


def _fetch_image_bytes(
    url: str,
    timeout: float = 15.0,
    on_request: Callable[[], None] | None = None,
) -> bytes | None:
    """Download raw image bytes (Fase 2C, H3: red separada de persistencia).

    La guarda ``on_request`` se ejecuta antes de la petición y puede
    lanzar ``TMDBRequestAbortedError`` (se propaga). Devuelve None ante
    cualquier fallo de red/datos. No escribe nada a disco.
    """
    if on_request is not None:
        on_request()
    # Allowlist de imagen antes de tocar la red: la URL sale de
    # registros cacheados (poster_url) y no debe poder apuntar a la
    # LAN/metadatos. La guarda de arriba va primero a proposito: si
    # aborta, su excepcion debe propagarse sin peticion alguna.
    if not is_allowed_image_url(url):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "devhub/1.0"})  # noqa: S310 - URL validada con is_allowed_image_url
        from core.http_body import open_allowed_url

        with open_allowed_url(req, timeout=timeout, allowed_hosts={"image.tmdb.org"}) as resp:
            if resp.status != 200:
                return None
            ctype = ""
            try:
                ctype = (resp.headers.get_content_type() or "").lower()
            except (AttributeError, TypeError, ValueError):
                ctype = ""
            if ctype and not ctype.startswith("image/"):
                return None
            from core.http_body import deadline_after, read_body_bounded

            data = read_body_bounded(resp, 10 * 1024 * 1024, deadline=deadline_after(timeout * 2))
            try:
                if len(data) > 10 * 1024 * 1024:
                    return None
            except TypeError:
                return None
            return data
    except Exception:  # noqa: BLE001 - contrato: fetch de imagen nunca lanza
        return None


_POSTER_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _poster_dest(poster_dir: Path, item_id: object) -> Path | None:
    """Destino de póster confinado a ``poster_dir``, o None si el id no vale.

    En producción los ids son SHA1 hex, pero un ``id`` tipo ``../x``
    en un registro/historial envenenado no debe poder escribir fuera
    del directorio de pósters (defensa en profundidad).
    """
    if not isinstance(item_id, str) or not _POSTER_ID_RE.fullmatch(item_id):
        return None
    dest = Path(poster_dir) / f"{item_id}.jpg"
    try:
        if not dest.resolve().is_relative_to(Path(poster_dir).resolve()):
            return None
    except OSError:
        return None
    return dest


def _write_image_bytes(data: bytes, dest_path: Path) -> bool:
    """Write image bytes atomically-ish to disk. Local only, no network."""
    import os as _os
    import tempfile as _tempfile

    try:
        if not isinstance(data, (bytes, bytearray)) or not data:
            return False
        if len(data) > 10 * 1024 * 1024 + 1:
            return False
        from core.http_body import image_signature_ok

        if not image_signature_ok(data):
            return False
        dest_path = Path(dest_path)
        # Defensa en profundidad: los destinos internos son siempre
        # "<id-seguro>.jpg"; nada con separadores ni otros nombres.
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.jpg", dest_path.name):
            return False
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = _tempfile.mkstemp(
            prefix=".poster-", suffix=".tmp", dir=str(dest_path.parent)
        )
        try:
            try:
                if hasattr(_os, "fchmod"):
                    _os.fchmod(fd, 0o600)
            except (OSError, AttributeError):
                pass
            with _os.fdopen(fd, "wb") as fh:
                fd = -1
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
        finally:
            try:
                if fd is not None and fd >= 0:
                    _os.close(fd)
            except OSError:
                pass
            try:
                if Path(tmp_name).exists():
                    _os.unlink(tmp_name)
            except OSError:
                pass
        return True
    except Exception:  # noqa: BLE001 - contrato: escritura de póster nunca lanza
        return False


def download_image(url: str, dest_path: Path, timeout: float = 15.0) -> bool:
    """Compatibilidad: descarga y guarda en una sola llamada (sin guarda)."""
    data = _fetch_image_bytes(url, timeout)
    if data is None:
        return False
    return _write_image_bytes(data, dest_path)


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
        snapshot: TmdbSnapshot | None = None,
        store: TmdbKeyStore | None = None,
        poster_dir: Path | str | None = None,
        timeout: float = 15.0,
        kinds: str | list[str | None] | None = None,
        exclude: list[bool] | None = None,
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
        # Carpetas de descargas: excluyen juegos/samples/trailers
        # (ver core.downloads_service.is_excluded_download). La
        # biblioteca nunca se filtra (la cura el usuario).
        if exclude is None:
            exclude = [False] * len(self._folders)
        self._exclude = list(exclude) + [False] * max(0, len(self._folders) - len(exclude))
        # Fase 2C: la key viaja solo dentro del snapshot coordinado; el
        # cliente se construye al arrancar con la guarda instalada.
        self._snapshot = snapshot
        self._store = store
        # Sin contexto TMDB (ambos None) el lote usa fuentes públicas sin
        # clave (IMDb/TVmaze). Si hay snapshot/store, se mantienen intactas
        # las puertas de sesión TMDB (bloqueo/rotación => stale sin red).
        self._no_key_mode = snapshot is None and store is None
        self._poster_dir = Path(poster_dir).expanduser() if poster_dir else Path(MEDIA_POSTERS_DIR)
        self._poster_dir.mkdir(parents=True, exist_ok=True)
        self._timeout = timeout
        self._interrupted = False
        self._wake = threading.Event()
        self._stop_reason: str | None = None  # "interrupted" | "locked" | "stale"

    @property
    def poster_dir(self) -> Path:
        return self._poster_dir

    def cancel(self) -> None:
        """Solicita cancelación cooperativa (Fase 2C, C1).

        Método propio (QObject no define requestInterruption): activa el
        flag, despierta las esperas y es idempotente ante N llamadas.
        """
        self._interrupted = True
        self._wake.set()

    def requestInterruption(self) -> None:
        """Alias de ``cancel()`` (no es un override Qt: QObject no lo define)."""
        self.cancel()

    def is_cancelled(self) -> bool:
        return self._interrupted

    def _diagnose_stop(self) -> str:
        """Clasifica la causa de parada (Fase 2C, H5): interrupted > locked > stale."""
        if self._interrupted:
            return "interrupted"
        if self._no_key_mode:
            return "interrupted"
        if self._store is None or not self._store.is_available:
            return "locked"
        if self._snapshot is None or not self._store.is_fresh(self._snapshot.generation):
            return "stale"
        return "interrupted"

    def _should_stop(self) -> bool:
        """True si hay que abortar antes de la siguiente petición/trabajo."""
        if self._interrupted:
            return True
        if self._no_key_mode:
            return False
        if self._snapshot is None or self._store is None:
            return True
        if not self._store.is_available:
            return True
        return not self._store.is_fresh(self._snapshot.generation)

    def _note_stopped(self) -> str:
        reason = self._diagnose_stop()
        self._stop_reason = reason
        return reason

    def _sleep_interruptible(self, seconds: float) -> bool:
        """Espera interrumpible (Fase 2C, H2): True si agotó el plazo.

        Despierta al instante con ``cancel()`` y reacciona al bloqueo o
        cambio de clave en cada tramo (sin esperar el backoff completo).
        """
        remaining = max(0.0, float(seconds))
        while remaining > 0.0:
            if self._wake.wait(min(_SLEEP_SLICE_SECONDS, remaining)):
                return False
            if self._should_stop():
                return False
            remaining -= _SLEEP_SLICE_SECONDS
        return not self._should_stop()

    def _client_guard(self) -> Callable[[], None]:
        """Guarda H5 ligada a este trabajador (aborta por interrupted/locked/stale)."""
        if self._store is None or self._snapshot is None:
            return lambda: None
        return make_tmdb_guard(self._store, self._snapshot.generation, self.is_cancelled)

    @staticmethod
    def _cancelled_result(movies, series, downloaded_paths, already_had, errors):
        return PosterDownloader._result(
            movies,
            series,
            downloaded_paths,
            already_had,
            errors,
            "Descarga cancelada por el usuario",
            cancelled=True,
        )

    @staticmethod
    def _stale_result(movies, series, downloaded_paths, already_had, errors):
        """Lote interrumpido por bloqueo/rotación/eliminación (Fase 2C, H6).

        Los elementos ya completados se conservan en el payload; nunca se
        informa éxito total. No es un error de red ni de conexión.
        """
        return PosterDownloader._result(
            movies,
            series,
            downloaded_paths,
            already_had,
            errors,
            "Operación detenida: la bóveda cambió durante la descarga",
            cancelled=True,
            stale=True,
        )

    def _stop_result(self, movies, series, downloaded_paths, already_had, errors):
        reason = self._stop_reason or self._diagnose_stop()
        if reason == "interrupted":
            return self._cancelled_result(movies, series, downloaded_paths, already_had, errors)
        return self._stale_result(movies, series, downloaded_paths, already_had, errors)

    def _query_tmdb(self, client: TMDBClient, kind: str, title: str, year: int | None):
        """find_details con un reintento cortés tras límite de tasa.

        Fase 2C: el reintento usa espera interrumpible (H2) y
        ``TMDBRequestAbortedError`` se propaga siempre (H1). Como
        ``find_details`` devuelve ``code=="rate"`` en lugar de lanzar,
        el reintento se decide por código.
        """
        details = client.find_details(kind, title, year=year, include_videos=False)
        if not isinstance(details, dict) or details.get("code") != "rate":
            return details
        if not self._sleep_interruptible(12.0):
            raise TMDBRequestAbortedError(self._diagnose_stop())
        if self._should_stop():
            raise TMDBRequestAbortedError(self._diagnose_stop())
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
        """Resolve one movie. Returns False to stop the whole run (H6)."""
        if self._store is None or self._snapshot is None:
            return False
        generation = self._snapshot.generation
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

        dest = _poster_dest(self._poster_dir, item_id) if item_id else None

        # Resolve via TMDB (official title + synopsis + poster), even when
        # a poster already exists on disk: metadata still gets corrected.
        if record is None:
            if not self._sleep_interruptible(_TMDB_PACING_SECONDS):
                return False
            if self._should_stop():
                self._note_stopped()
                return False
            try:
                details = self._query_tmdb(client, "movie", title, year)
            except TMDBRequestAbortedError:
                raise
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
                    except TMDBRequestAbortedError:
                        raise
                    except (
                        TMDBError,
                        TMDBInvalidAPIKeyError,
                        TMDBRateLimitError,
                        TMDBNoResultsError,
                    ):
                        retry = {"error": True}
                    if not retry.get("error"):
                        details = retry
            if details.get("error"):
                code = details.get("code")
                if code == "auth":
                    errors.append(f"{title}: clave TMDB rechazada por el servidor")
                    self.progress.emit(index, total, title)
                    return True
                if code == "rate":
                    errors.append(f"{title}: límite de tasa de TMDB excedido")
                    self.progress.emit(index, total, title)
                    return True
                # Sin resultados en TMDB: intentar fuentes públicas sin clave.
                existing_poster = item.get("poster")
                if existing_poster and Path(str(existing_poster)).is_file():
                    already_had.append(title)
                    self.progress.emit(index, total, title)
                    return True
                return self._fallback_after_tmdb(
                    "movie",
                    title,
                    year,
                    dest,
                    item,
                    None,
                    title,
                    index,
                    total,
                    downloaded_paths,
                    already_had,
                    errors,
                )

            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year") or year,
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            # H4/H6: persistencia condicional atómica frente a invalidación.
            # Si la clave se invalidó mientras se procesaba este elemento,
            # se descarta sin persistir ni aplicar nada. Si la escritura
            # de caché falla, se informa en errores sin fingir éxito.
            meta_saved: dict[str, bool] = {"ok": True}

            def _persist_meta() -> None:
                if item_id:
                    if not save_tmdb_record(item_id, record):
                        meta_saved["ok"] = False
                apply_tmdb_record(item, record)

            if not self._store.persist_if_fresh(generation, _persist_meta):
                self._note_stopped()
                return False
            if not meta_saved["ok"]:
                errors.append(f"{title}: no se pudo guardar la caché TMDB")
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
            return self._fallback_after_tmdb(
                "movie",
                str(title),
                year,
                dest,
                item,
                None,
                str(title),
                index,
                total,
                downloaded_paths,
                already_had,
                errors,
            )

        # H3: fetch separado de persistencia; ambas puertas antes de guardar.
        if self._should_stop():
            self._note_stopped()
            return False
        try:
            data = _fetch_image_bytes(poster_url, self._timeout, self._client_guard())
        except TMDBRequestAbortedError:
            raise
        if data is None:
            errors.append(f"{title}: fallo al descargar la imagen")
            self.progress.emit(index, total, title)
            return True

        written: dict[str, bool] = {}

        def _persist_poster() -> None:
            if dest is not None and _write_image_bytes(data, dest):
                downloaded_paths.append(str(dest))
                item["poster"] = str(dest)
                self.downloaded.emit(str(dest))
                written["ok"] = True

        if not self._store.persist_if_fresh(generation, _persist_poster):
            self._note_stopped()
            return False
        if not written.get("ok"):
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
        Returns False to stop the whole run (H6).
        """
        from core.media_manager import show_cache_key, show_poster_path, show_search_title

        if self._store is None or self._snapshot is None:
            return False
        generation = self._snapshot.generation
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
            if not self._sleep_interruptible(_TMDB_PACING_SECONDS):
                return False
            if self._should_stop():
                self._note_stopped()
                return False
            try:
                details = self._query_tmdb(client, "series", show_search_title(display), None)
            except TMDBRequestAbortedError:
                raise
            except (TMDBError, TMDBInvalidAPIKeyError, TMDBRateLimitError, TMDBNoResultsError):
                errors.append(f"{display}: error de TMDB")
                self.progress.emit(index, total, display)
                return True

            if details.get("error"):
                code = details.get("code")
                if code == "auth":
                    errors.append(f"{display}: clave TMDB rechazada por el servidor")
                    self.progress.emit(index, total, display)
                    return True
                if code == "rate":
                    errors.append(f"{display}: límite de tasa de TMDB excedido")
                    self.progress.emit(index, total, display)
                    return True
                # Sin resultados en TMDB: intentar fuentes públicas sin clave.
                if dest.is_file():
                    for ep in episodes:
                        if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                            ep["poster"] = str(dest)
                    already_had.append(display)
                    self.progress.emit(index, total, display)
                    return True
                return self._fallback_after_tmdb(
                    "series",
                    show_search_title(display),
                    None,
                    dest,
                    None,
                    episodes,
                    display,
                    index,
                    total,
                    downloaded_paths,
                    already_had,
                    errors,
                )

            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year"),
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            meta_saved: dict[str, bool] = {"ok": True}

            def _persist_meta() -> None:
                if not save_tmdb_record(cache_key, record):
                    meta_saved["ok"] = False
                for ep in episodes:
                    if ep.get("id"):
                        if not save_tmdb_record(ep["id"], record):
                            meta_saved["ok"] = False
                    apply_tmdb_record(ep, record)
                    ep["show"] = ep.get("title", ep.get("show"))

            if not self._store.persist_if_fresh(generation, _persist_meta):
                self._note_stopped()
                return False
            if not meta_saved["ok"]:
                errors.append(f"{display}: no se pudo guardar la caché TMDB")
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
            return self._fallback_after_tmdb(
                "series",
                show_search_title(display),
                None,
                dest,
                None,
                episodes,
                display,
                index,
                total,
                downloaded_paths,
                already_had,
                errors,
            )

        if self._should_stop():
            self._note_stopped()
            return False
        try:
            data = _fetch_image_bytes(poster_url, self._timeout, self._client_guard())
        except TMDBRequestAbortedError:
            raise
        if data is None:
            errors.append(f"{display}: fallo al descargar la imagen")
            self.progress.emit(index, total, display)
            return True

        written: dict[str, bool] = {}

        def _persist_poster() -> None:
            if _write_image_bytes(data, dest):
                downloaded_paths.append(str(dest))
                for ep in episodes:
                    if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                        ep["poster"] = str(dest)
                self.downloaded.emit(str(dest))
                written["ok"] = True

        if not self._store.persist_if_fresh(generation, _persist_poster):
            self._note_stopped()
            return False
        if not written.get("ok"):
            errors.append(f"{display}: fallo al descargar la imagen")

        self.progress.emit(index, total, display)
        return True

    def _fallback_after_tmdb(
        self,
        kind: str,
        title: str,
        year: int | None,
        dest: Path | None,
        item: dict[str, Any] | None,
        episodes: list[dict[str, Any]] | None,
        label: str,
        index: int,
        total: int,
        downloaded_paths: list[str],
        already_had: list[str],
        errors: list[str],
    ) -> bool:
        """Fallback a fuentes públicas cuando TMDB no da póster/resultado.

        Mantiene las puertas de sesión TMDB: la descarga lleva la guarda
        cooperativa y la escritura pasa por ``persist_if_fresh``. Devuelve
        False si el lote debe detenerse (sesión caducada/bloqueada).
        """
        if self._store is None or self._snapshot is None:
            return False
        if self._should_stop():
            self._note_stopped()
            return False
        try:
            status = _public_fallback_persist(
                self._store,
                self._snapshot.generation,
                kind,
                title,
                year,
                dest,
                self._timeout,
                self._client_guard(),
                item=item,
                episodes=episodes,
                downloaded_paths=downloaded_paths,
                emit=self.downloaded.emit,
            )
        except TMDBRequestAbortedError:
            raise
        if status == "aborted":
            self._note_stopped()
            return False
        if status == "downloaded":
            self.progress.emit(index, total, label)
            return True
        if status == "already":
            already_had.append(label)
            self.progress.emit(index, total, label)
            return True
        if status == "no_dest":
            errors.append(f"{label}: identificador no válido")
        elif status == "failed_save":
            errors.append(f"{label}: fallo al guardar la imagen")
        else:
            errors.append(f"{label}: sin póster en TMDB ni fuentes públicas")
        self.progress.emit(index, total, label)
        return True

    def _resolve_movie_public(
        self,
        item: dict[str, Any],
        index: int,
        total: int,
        downloaded_paths: list[str],
        already_had: list[str],
        errors: list[str],
    ) -> bool:
        """Resuelve una película con fuentes públicas (sin TMDB/clave)."""
        title = str(item.get("title", "") or "")
        year = item.get("year") or extract_year(item.get("path", ""))
        item_id = item.get("id", "")
        dest = _poster_dest(self._poster_dir, item_id) if item_id else None
        existing_poster = item.get("poster")
        if existing_poster and Path(str(existing_poster)).is_file():
            already_had.append(title)
            self.progress.emit(index, total, title)
            return True
        if dest is not None and dest.is_file():
            item["poster"] = str(dest)
            already_had.append(title)
            self.progress.emit(index, total, title)
            return True
        if not title:
            errors.append("Película sin título: sin póster")
            self.progress.emit(index, total, "Película sin título")
            return True
        if not self._sleep_interruptible(_PUBLIC_PACING_SECONDS):
            return False
        if self._should_stop():
            return False
        data = _public_image_bytes("movie", title, year, self._timeout)
        if data is None:
            errors.append(f"{title}: sin póster en fuentes públicas")
            self.progress.emit(index, total, title)
            return True
        if dest is None:
            errors.append(f"{title}: identificador no válido")
            self.progress.emit(index, total, title)
            return True
        if self._should_stop():
            return False
        if _write_image_bytes(data, dest):
            downloaded_paths.append(str(dest))
            item["poster"] = str(dest)
            self.downloaded.emit(str(dest))
        else:
            errors.append(f"{title}: fallo al guardar la imagen")
        self.progress.emit(index, total, title)
        return True

    def _resolve_show_public(
        self,
        show_key: str,
        episodes: list[dict[str, Any]],
        index: int,
        total: int,
        downloaded_paths: list[str],
        already_had: list[str],
        errors: list[str],
    ) -> bool:
        """Resuelve una serie completa con fuentes públicas (sin TMDB)."""
        from core.media_manager import show_poster_path, show_search_title

        display = str(episodes[0].get("show") or episodes[0].get("title") or show_key)
        dest = show_poster_path(show_key, self._poster_dir)
        has_local = any(ep.get("poster") and Path(str(ep["poster"])).is_file() for ep in episodes)
        if dest.is_file() or has_local:
            for ep in episodes:
                if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                    ep["poster"] = str(dest)
            already_had.append(display)
            self.progress.emit(index, total, display)
            return True
        if not self._sleep_interruptible(_PUBLIC_PACING_SECONDS):
            return False
        if self._should_stop():
            return False
        data = _public_image_bytes("series", show_search_title(display), None, self._timeout)
        if data is None:
            errors.append(f"{display}: sin póster en fuentes públicas")
            self.progress.emit(index, total, display)
            return True
        if self._should_stop():
            return False
        if _write_image_bytes(data, dest):
            downloaded_paths.append(str(dest))
            for ep in episodes:
                if not ep.get("poster") or not Path(str(ep["poster"])).is_file():
                    ep["poster"] = str(dest)
            self.downloaded.emit(str(dest))
        else:
            errors.append(f"{display}: fallo al guardar la imagen")
        self.progress.emit(index, total, display)
        return True

    def _run_public(
        self,
        movies: list[dict[str, Any]],
        series: list[dict[str, Any]],
        shows: dict[str, list[dict[str, Any]]],
    ) -> None:
        """Lote completo sin clave: IMDb/TVmaze (sin tocar la bóveda)."""
        total = len(movies) + len(shows)
        downloaded_paths: list[str] = []
        already_had: list[str] = []
        errors: list[str] = []
        index = 0
        for item in movies:
            if self._should_stop():
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            index += 1
            keep_going = self._resolve_movie_public(
                item, index, total, downloaded_paths, already_had, errors
            )
            if not keep_going:
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
        for show_key, episodes in shows.items():
            if self._should_stop():
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            index += 1
            keep_going = self._resolve_show_public(
                show_key,
                episodes,
                index,
                total,
                downloaded_paths,
                already_had,
                errors,
            )
            if not keep_going:
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
        self.completed.emit(
            self._result(movies, series, downloaded_paths, already_had, errors, None)
        )

    def run(self) -> None:  # noqa: D401 - QThread entry point
        movies: list[dict[str, Any]] = []
        series: list[dict[str, Any]] = []
        try:
            for folder, kind, do_exclude in zip(self._folders, self._kinds, self._exclude):
                m, s = self._manager.scan_folder(folder, kind=kind)
                if do_exclude:
                    # Descargadas: fuera juegos/samples/trailers antes de
                    # consultar TMDB (no cuentan ni consumen peticiones).
                    from core.downloads_service import is_excluded_download

                    roots = [str(folder)]
                    m = [
                        item
                        for item in m
                        if not is_excluded_download(item.get("path") or "", roots)
                    ]
                    s = [
                        item
                        for item in s
                        if not is_excluded_download(item.get("path") or "", roots)
                    ]
                movies.extend(m)
                series.extend(s)
        except Exception as exc:  # noqa: BLE001 - worker: el error va por completed
            self.completed.emit(
                self._result(movies, series, [], [], [], f"Error al escanear las carpetas: {exc}")
            )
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
            self.completed.emit(
                self._result(movies, series, [], [], [], "No hay archivos de vídeo encontrados")
            )
            return

        # Sin contexto TMDB (ni snapshot ni store): fuentes públicas sin
        # clave. No se toca la bóveda ni se exige desbloqueo.
        if self._no_key_mode:
            self._run_public(movies, series, shows)
            return

        # Fase 2C: puerta de entrada. Sin snapshot/store (bóveda bloqueada
        # o sin clave) no sale ninguna petición; si ya caducó, stale.
        if self._snapshot is None or self._store is None:
            if self._store is not None and self._store.is_available:
                msg = "No hay clave TMDB en la bóveda"
            else:
                msg = "Bóveda bloqueada: desbloquéala para descargar portadas"
            self.completed.emit(self._result(movies, series, [], [], [], msg))
            return
        if self._should_stop():
            self._note_stopped()
            self.completed.emit(self._stop_result(movies, series, [], [], []))
            return

        generation = self._snapshot.generation
        client = TMDBClient(
            self._snapshot.key,
            on_request=make_tmdb_guard(self._store, generation, self.is_cancelled),
        )
        downloaded_paths: list[str] = []
        already_had: list[str] = []
        errors: list[str] = []

        index = 0
        for item in movies:
            if self._interrupted or self._should_stop():
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            index += 1
            try:
                keep_going = self._resolve_movie(
                    client, item, index, total, downloaded_paths, already_had, errors
                )
            except TMDBRequestAbortedError:
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            if not keep_going:
                if self._stop_reason is None:
                    self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return

        for show_key, episodes in shows.items():
            if self._interrupted or self._should_stop():
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            index += 1
            try:
                keep_going = self._resolve_show(
                    client, show_key, episodes, index, total, downloaded_paths, already_had, errors
                )
            except TMDBRequestAbortedError:
                self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return
            if not keep_going:
                if self._stop_reason is None:
                    self._note_stopped()
                self.completed.emit(
                    self._stop_result(movies, series, downloaded_paths, already_had, errors)
                )
                return

        self.completed.emit(
            self._result(movies, series, downloaded_paths, already_had, errors, None)
        )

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
        stale: bool = False,
    ) -> dict[str, Any]:
        return {
            "movies": movies,
            "series": series,
            "downloaded": downloaded,
            "already_had": already_had,
            "errors": errors,
            "error": error,
            "cancelled": cancelled,
            "stale": stale,
        }

    @staticmethod
    def _download_show_public(
        show_key: str,
        show_title: str,
        poster_dir: Path = Path(MEDIA_POSTERS_DIR),
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Descarga el póster compartido de una serie sin TMDB/clave."""
        from core.media_manager import show_poster_path, show_search_title

        title = str(show_title or "").strip()
        if not title:
            return {"error": "Serie sin título: sin póster", "downloaded": False}
        dest = show_poster_path(show_key, poster_dir)
        if dest.is_file():
            return {"already_had": True, "downloaded": True}
        data = _public_image_bytes("series", show_search_title(title), None, timeout)
        if data is None:
            return {
                "error": f"{title}: sin póster en fuentes públicas",
                "downloaded": False,
            }
        if not _write_image_bytes(data, dest):
            return {
                "error": f"{title}: error al guardar la imagen",
                "downloaded": False,
            }
        return {"downloaded": True, "error": None}

    @staticmethod
    def _download_single_public(
        item: dict[str, Any],
        poster_dir: Path = Path(MEDIA_POSTERS_DIR),
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Descarga el póster de un elemento suelto sin TMDB/clave."""
        kind = str(item.get("kind") or "movie")
        if kind == "series" and item.get("show_key"):
            return PosterDownloader._download_show_public(
                str(item.get("show_key")),
                str(item.get("show") or item.get("title") or ""),
                poster_dir,
                timeout,
            )
        title = str(item.get("title") or "").strip()
        if not title:
            return {"error": "Elemento sin título: sin póster", "downloaded": False}
        year = item.get("year") or (extract_year(item.get("path", "")) if kind == "movie" else None)
        dest = _poster_dest(poster_dir, item.get("id"))
        existing = item.get("poster")
        if existing and Path(str(existing)).is_file():
            return {"already_had": True, "downloaded": True}
        if dest is not None and dest.is_file():
            item["poster"] = str(dest)
            return {"already_had": True, "downloaded": True}
        if dest is None:
            return {"error": f"{title}: identificador no válido", "downloaded": False}
        data = _public_image_bytes(kind, title, year, timeout)
        if data is None:
            return {
                "error": f"{title}: sin póster en fuentes públicas",
                "downloaded": False,
            }
        if _write_image_bytes(data, dest):
            item["poster"] = str(dest)
            return {"downloaded": True, "error": None}
        return {"error": f"{title}: error al guardar la imagen", "downloaded": False}

    @staticmethod
    def _download_show_poster(
        show_key: str,
        show_title: str,
        snapshot: TmdbSnapshot | None,
        store: TmdbKeyStore | None,
        poster_dir: Path = Path(MEDIA_POSTERS_DIR),
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Download (or refresh) the shared poster of a whole series.

        Fase 2C: síncrono en el hilo GUI (decisión de alcance); protegido
        por las mismas puertas que el lote (pre-vuelo, guarda por
        petición y persistencia condicional). Si la sesión caduca, el
        resultado se descarta y se informa ``stale`` (nunca error de red).
        """
        from core.media_manager import (
            show_cache_key,
            show_poster_path,
            show_search_title,
        )
        from core.tmdb_client import TMDBClient

        def _abort_result(reason: str) -> dict[str, Any]:
            if reason == "interrupted":
                return {
                    "error": "Descarga cancelada por el usuario",
                    "downloaded": False,
                    "cancelled": True,
                    "stale": False,
                }
            return {
                "error": "Operación detenida: la bóveda cambió durante la descarga",
                "downloaded": False,
                "cancelled": True,
                "stale": True,
            }

        # Sin contexto TMDB: fuentes públicas sin clave.
        if snapshot is None and store is None:
            return PosterDownloader._download_show_public(show_key, show_title, poster_dir, timeout)

        if snapshot is None or store is None:
            return {
                "error": "Bóveda bloqueada: desbloquéala para descargar portadas",
                "downloaded": False,
            }
        generation = snapshot.generation
        if not store.is_available:
            return {
                "error": "Bóveda bloqueada: desbloquéala para descargar portadas",
                "downloaded": False,
            }
        if not store.is_fresh(generation):
            return _abort_result("stale")

        client = TMDBClient(
            snapshot.key,
            on_request=make_tmdb_guard(store, generation),
        )
        cache_key = show_cache_key(show_key)
        record = get_tmdb_record(cache_key)
        if record is None:
            try:
                details = client.find_details(
                    "series", show_search_title(show_title), None, include_videos=False
                )
            except TMDBRequestAbortedError as exc:
                return _abort_result(exc.reason)
            if details.get("error"):
                code = details.get("code")
                if code in ("auth", "rate"):
                    return {
                        "error": f"{show_title}: sin resultados en TMDB",
                        "downloaded": False,
                    }
                return _static_public_fallback(
                    store,
                    generation,
                    "series",
                    show_search_title(show_title),
                    None,
                    show_poster_path(show_key, poster_dir),
                    timeout,
                    make_tmdb_guard(store, generation),
                )
            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year"),
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            saved: dict[str, bool] = {"ok": True}

            def _persist_meta() -> None:
                if not save_tmdb_record(cache_key, record):
                    saved["ok"] = False

            if not store.persist_if_fresh(generation, _persist_meta):
                return _abort_result("stale")
            if not saved.get("ok"):
                return {
                    "error": f"{show_title}: no se pudo guardar la caché TMDB",
                    "downloaded": False,
                }

        poster_url = (record or {}).get("poster_url")
        if not poster_url:
            return _static_public_fallback(
                store,
                generation,
                "series",
                show_search_title(show_title),
                None,
                show_poster_path(show_key, poster_dir),
                timeout,
                make_tmdb_guard(store, generation),
            )

        try:
            data = _fetch_image_bytes(poster_url, timeout, make_tmdb_guard(store, generation))
        except TMDBRequestAbortedError as exc:
            return _abort_result(exc.reason)
        if data is None:
            return {"error": f"{show_title}: error al descargar", "downloaded": False}

        dest = show_poster_path(show_key, poster_dir)
        written: dict[str, bool] = {}

        def _persist_poster() -> None:
            if _write_image_bytes(data, dest):
                written["ok"] = True

        if not store.persist_if_fresh(generation, _persist_poster):
            return _abort_result("stale")
        ok = bool(written.get("ok"))
        return {"downloaded": ok, "error": None if ok else "error al descargar"}

    @staticmethod
    def _download_single_poster(
        item: dict[str, Any],
        snapshot: TmdbSnapshot | None,
        store: TmdbKeyStore | None,
        poster_dir: Path = Path(MEDIA_POSTERS_DIR),
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Descarga póster para un solo item (película o episodio) usando TMDB.

        Fase 2C: mismas puertas que el lote (ver ``_download_show_poster``).
        """
        from core.tmdb_client import TMDBClient

        def _abort_result(reason: str) -> dict[str, Any]:
            if reason == "interrupted":
                return {
                    "error": "Descarga cancelada por el usuario",
                    "downloaded": False,
                    "cancelled": True,
                    "stale": False,
                }
            return {
                "error": "Operación detenida: la bóveda cambió durante la descarga",
                "downloaded": False,
                "cancelled": True,
                "stale": True,
            }

        # Series episodes share the show poster: delegate to the show flow.
        if item.get("kind") == "series" and item.get("show_key"):
            return PosterDownloader._download_show_poster(
                str(item.get("show_key")),
                str(item.get("show") or item.get("title") or ""),
                snapshot,
                store,
                poster_dir,
                timeout,
            )

        if snapshot is None and store is None:
            return PosterDownloader._download_single_public(item, poster_dir, timeout)

        if snapshot is None or store is None:
            return {
                "error": "Bóveda bloqueada: desbloquéala para descargar portadas",
                "downloaded": False,
            }
        generation = snapshot.generation
        if not store.is_available:
            return {
                "error": "Bóveda bloqueada: desbloquéala para descargar portadas",
                "downloaded": False,
            }
        if not store.is_fresh(generation):
            return _abort_result("stale")

        client = TMDBClient(
            snapshot.key,
            on_request=make_tmdb_guard(store, generation),
        )
        kind = item.get("kind", "movie")
        title = item.get("title", "")
        year = item.get("year") or (extract_year(item.get("path", "")) if kind == "movie" else None)

        record = get_tmdb_record(item.get("id", ""))
        if record:
            apply_tmdb_record(item, record)
            title = item.get("title", title)
        else:
            try:
                details = client.find_details(
                    kind,
                    title,
                    year=year if kind == "movie" else None,
                    include_videos=False,
                )
            except TMDBRequestAbortedError as exc:
                return _abort_result(exc.reason)
            if details.get("error"):
                code = details.get("code")
                if code in ("auth", "rate"):
                    return {
                        "error": f"{title}: sin resultados en TMDB",
                        "downloaded": False,
                    }
                dest = _poster_dest(poster_dir, item.get("id"))
                if dest is None:
                    return {
                        "error": f"{title}: identificador no válido",
                        "downloaded": False,
                    }
                return _static_public_fallback(
                    store,
                    generation,
                    "series" if kind == "series" else "movie",
                    str(title),
                    year if kind == "movie" else None,
                    dest,
                    timeout,
                    make_tmdb_guard(store, generation),
                    item=item,
                )
            record = {
                "tmdb_id": details.get("tmdb_id"),
                "title": details.get("title"),
                "year": details.get("year") or year,
                "overview": details.get("overview"),
                "rating": details.get("rating"),
                "genres": details.get("genres"),
                "poster_url": details.get("poster_url"),
            }
            saved: dict[str, bool] = {"ok": True}

            def _persist_meta() -> None:
                if item.get("id"):
                    if not save_tmdb_record(item["id"], record):
                        saved["ok"] = False
                apply_tmdb_record(item, record)

            if not store.persist_if_fresh(generation, _persist_meta):
                return _abort_result("stale")
            if not saved.get("ok"):
                return {"error": f"{title}: no se pudo guardar la caché TMDB", "downloaded": False}
            title = item.get("title", title)

        poster_url = (record or {}).get("poster_url")
        if not poster_url:
            dest = _poster_dest(poster_dir, item.get("id"))
            if dest is None:
                return {
                    "error": f"{title}: identificador no válido",
                    "downloaded": False,
                }
            return _static_public_fallback(
                store,
                generation,
                "series" if kind == "series" else "movie",
                str(title),
                year if kind == "movie" else None,
                dest,
                timeout,
                make_tmdb_guard(store, generation),
                item=item,
            )

        try:
            data = _fetch_image_bytes(poster_url, timeout, make_tmdb_guard(store, generation))
        except TMDBRequestAbortedError as exc:
            return _abort_result(exc.reason)
        if data is None:
            return {"error": f"{title}: error al descargar", "downloaded": False}

        dest = _poster_dest(poster_dir, item.get("id"))
        if dest is None:
            return {"error": f"{title}: identificador no válido", "downloaded": False}
        if dest.is_file():
            item["poster"] = str(dest)
            return {"already_had": True, "downloaded": True}
        written: dict[str, bool] = {}

        def _persist_poster() -> None:
            if _write_image_bytes(data, dest):
                item["poster"] = str(dest)
                written["ok"] = True

        if not store.persist_if_fresh(generation, _persist_poster):
            return _abort_result("stale")
        ok = bool(written.get("ok"))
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
        snapshot: TmdbSnapshot | None = None,
        store: TmdbKeyStore | None = None,
        poster_dir: Path | str | None = None,
        timeout: float = 15.0,
        kinds: str | list[str | None] | None = None,
        parent=None,
        exclude: list[bool] | None = None,
    ):
        super().__init__(parent)
        self._downloader = PosterDownloader(
            manager,
            folders,
            snapshot,
            store,
            poster_dir,
            timeout,
            kinds,
            exclude=exclude,
        )
        self._downloader.progress.connect(self.progress)
        self._downloader.downloaded.connect(self.downloaded)
        self._downloader.completed.connect(self.completed)

    def cancel(self) -> None:
        """Cancelación cooperativa (Fase 2C, C1): no sombrea Qt.

        Activa el estado propio del worker, despierta sus esperas y
        marca la interrupción del QThread vía ``super()``. Idempotente.
        """
        try:
            self._downloader.cancel()
        except RuntimeError:
            pass
        try:
            super().requestInterruption()
        except RuntimeError:
            pass

    def is_cancelled(self) -> bool:
        try:
            worker_cancelled = self._downloader.is_cancelled()
        except RuntimeError:
            worker_cancelled = True
        return bool(worker_cancelled or self.isInterruptionRequested())

    def run(self) -> None:  # noqa: D401 - QThread entry point
        self._downloader.run()
