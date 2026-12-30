"""Workers QThread de la pestaña Ocio (Fase 2, auditoría 2026-12).

Extraídos de ``ui.ocio_tab`` tal cual (mismos nombres privados,
mismas señales y contratos): re-descarga de pósters, estrenos
(Novedades) y copias de Descargadas a la biblioteca, siempre fuera
del hilo GUI. ``ocio_tab`` los importa y re-exporta los nombres que
los tests ya usaban desde allí (``_SinglePosterThread``,
``_DETACHED_WORKERS``).
"""

from __future__ import annotations

import logging

import threading
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QWidget

from ui.worker_detach import _DETACHED_WORKERS  # noqa: F401 - re-export (tests)
from ui.worker_detach import detach_running_worker as _detach_running_worker  # noqa: F401 - re-export (ocio_tab)


logger = logging.getLogger(__name__)


class _SinglePosterThread(QThread):
    """Re-descarga de UN póster en segundo plano (red fuera del hilo GUI).

    Usa las mismas funciones de ``PosterDownloader`` que el camino
    síncrono anterior (``_download_show_poster`` /
    ``_download_single_poster``, con sus guardas de sesión TMDB) y
    emite el dict de resultado ya construido; OcioTab aplica los
    efectos de UI en el hilo GUI al recibir ``finished_result``.
    """

    finished_result = Signal(object)  # dict de resultado de PosterDownloader

    def __init__(
        self,
        item: dict[str, Any],
        snapshot: Any,
        store: Any,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._item = item
        self._snapshot = snapshot
        self._store = store

    def run(self) -> None:  # noqa: D401 - QThread entry point
        from core.poster_downloader import PosterDownloader

        try:
            if isinstance(self._item, dict) and "seasons" in self._item:
                result = PosterDownloader._download_show_poster(
                    str(self._item.get("show_key") or ""),
                    str(self._item.get("title") or ""),
                    self._snapshot,
                    self._store,
                )
            else:
                result = PosterDownloader._download_single_poster(
                    self._item, self._snapshot, self._store
                )
        except Exception as exc:  # noqa: BLE001 - se reporta como error
            result = {"error": str(exc)}
        try:
            self.finished_result.emit(result)
        except RuntimeError:
            pass


class _NovedadesFetchThread(QThread):
    """Worker de estrenos TMDB en fondo (Inicio de Ocio, Novedades).

    Resuelve el contexto desde el store compartido (guarda cooperativa:
    aborta si la bóveda se bloquea a mitad) y refresca la caché de
    ``core/tmdb_novedades.py``. Emite la lista final en el hilo GUI.
    Nunca expone la clave; ante cualquier fallo emite la caché previa
    (o lista vacía). Soporta ``cancel()`` cooperativa.
    """

    ready = Signal(list)

    def __init__(self, tmdb_store: Any | None, parent: QObject | None = None):
        super().__init__(parent)
        self._tmdb_store = tmdb_store
        self._stop_event = threading.Event()

    def cancel(self) -> None:
        self._stop_event.set()
        try:
            self.requestInterruption()
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        from core.tmdb_novedades import load_cached_novedades, refresh_novedades
        from core.tmdb_provider import resolve_tmdb_context

        if self._stop_event.is_set():
            return
        try:
            ctx = resolve_tmdb_context(self._tmdb_store, self._stop_event.is_set)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
            ctx = None
        if self._stop_event.is_set():
            return
        try:
            client = ctx.client if ctx is not None else None
            items, _state = refresh_novedades(client)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
            try:
                items = load_cached_novedades()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
                items = []
        if self._stop_event.is_set():
            return
        try:
            self.ready.emit([dict(it) for it in items if isinstance(it, dict)])
        except RuntimeError:
            pass


class _CopyDownloadThread(QThread):
    """Copia un archivo de Descargadas a la biblioteca sin congelar la UI."""

    done = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        src: str,
        dest_dir: str,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._src = src
        self._dest_dir = dest_dir
        self._stop_event = threading.Event()

    def cancel(self) -> None:
        self._stop_event.set()
        try:
            self.requestInterruption()
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        try:
            from core.downloads_service import CopyCancelled, copy_to_library

            final = copy_to_library(
                self._src,
                self._dest_dir,
                is_cancelled=self._stop_event.is_set,
            )
        except CopyCancelled:
            try:
                self.cancelled.emit()
            except RuntimeError:
                pass
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
            try:
                message = str(exc) or "No se pudo copiar el archivo."
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
                message = "No se pudo copiar el archivo."
            try:
                self.failed.emit(message)
            except RuntimeError:
                pass
            return
        if self._stop_event.is_set():
            try:
                self.cancelled.emit()
            except RuntimeError:
                pass
            return
        try:
            self.done.emit(str(final))
        except RuntimeError:
            pass


class _MoveLibraryThread(QThread):
    """Mueve un archivo externo a la biblioteca sin congelar la UI.

    El movimiento no es cancelable a mitad de una copia entre discos:
    ``cleanup()`` espera de forma acotada y, si sigue vivo, lo desprende
    sin destruirlo hasta que termine de forma natural.
    """

    done = Signal(str)
    failed = Signal(str)

    def __init__(self, src: str, dest_dir: str, parent: QObject | None = None):
        super().__init__(parent)
        self._src = src
        self._dest_dir = dest_dir

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        try:
            from core.downloads_service import move_to_library

            final = move_to_library(self._src, self._dest_dir)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallo documentado + log
            logger.debug("ui/ocio_workers.py:_MoveLibraryThread fallo ignorado: %r", exc)
            try:
                message = str(exc) or "No se pudo mover el archivo."
            except Exception:  # noqa: BLE001 - mensaje ilegible
                message = "No se pudo mover el archivo."
            try:
                self.failed.emit(message)
            except RuntimeError:
                pass
            return
        try:
            self.done.emit(str(final))
        except RuntimeError:
            pass


class _CopySeriesThread(QThread):
    """Copia una serie completa a Serie/T1, T2… sin congelar la UI."""

    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        show_title: str,
        episodes: list[dict[str, Any]],
        series_root: str,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._show_title = show_title
        self._episodes = [dict(e) for e in (episodes or []) if isinstance(e, dict)]
        self._series_root = series_root

    def cancel(self) -> None:
        try:
            self.requestInterruption()
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        try:
            from core.downloads_service import copy_series_to_library

            def _progress(index: int, total: int, name: str) -> None:
                try:
                    self.progress.emit(index, total, name)
                except RuntimeError:
                    pass

            payload = copy_series_to_library(
                self._show_title,
                self._episodes,
                self._series_root,
                on_progress=_progress,
                is_cancelled=self.isInterruptionRequested,
            )
            payload["show_title"] = self._show_title
            try:
                self.done.emit(payload)
            except RuntimeError:
                pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
            try:
                message = str(exc) or "No se pudo copiar la serie."
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_workers.py:run fallo ignorado: %r", exc)
                message = "No se pudo copiar la serie."
            try:
                self.failed.emit(message)
            except RuntimeError:
                pass
