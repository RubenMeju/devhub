"""Workers QThread de la pestaña Ocio (Fase 2, auditoría 2026-12).

Extraídos de ``ui.ocio_tab`` tal cual (mismos nombres privados,
mismas señales y contratos): re-descarga de pósters, estrenos
(Novedades) y copias de Descargadas a la biblioteca, siempre fuera
del hilo GUI. ``ocio_tab`` los importa y re-exporta los nombres que
los tests ya usaban desde allí (``_SinglePosterThread``,
``_DETACHED_WORKERS``).
"""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QWidget

# Referencias fuertes a workers desvinculados en marcha: evita que
# Python/Qt destruya un QThread todavía en ejecución. Se liberan
# solos al llegar ``finished``.
_DETACHED_WORKERS: set[QThread] = set()


def _detach_running_worker(worker: QThread) -> None:
    """Desvincula un worker en marcha y lo libera solo al terminar."""
    _DETACHED_WORKERS.add(worker)

    def _release(_worker_ref: QThread = worker) -> None:
        _DETACHED_WORKERS.discard(_worker_ref)
        try:
            _worker_ref.deleteLater()
        except RuntimeError:
            pass

    try:
        worker.setParent(None)
    except RuntimeError:
        pass
    try:
        worker.finished.connect(_release)
    except (RuntimeError, TypeError):
        pass
    try:
        if not worker.isRunning():
            _release()
    except RuntimeError:
        pass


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
            ctx = resolve_tmdb_context(
                self._tmdb_store, self._stop_event.is_set
            )
        except Exception:
            ctx = None
        if self._stop_event.is_set():
            return
        try:
            client = ctx.client if ctx is not None else None
            items, _state = refresh_novedades(client)
        except Exception:
            try:
                items = load_cached_novedades()
            except Exception:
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
        except Exception as exc:
            try:
                message = str(exc) or "No se pudo copiar el archivo."
            except Exception:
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
        except Exception as exc:
            try:
                message = str(exc) or "No se pudo copiar la serie."
            except Exception:
                message = "No se pudo copiar la serie."
            try:
                self.failed.emit(message)
            except RuntimeError:
                pass
