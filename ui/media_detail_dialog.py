"""Diálogo de ficha de detalle para película o serie."""

from __future__ import annotations

import logging

import threading
import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.tmdb_client import (
    TMDBClient,
    TMDBRequestAbortedError,
    is_allowed_image_url,
    safe_trailer_url,
)
from core.tmdb_provider import TmdbContext, make_tmdb_guard
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    BORDER_LIGHT,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    TEXT,
    TEXT_MUTED,
)


logger = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 10 * 1024 * 1024


class MediaDetailFetchThread(QThread):
    """Worker to fetch TMDB details and download images in background.

    Las imágenes viajan como ``QImage`` (seguro entre hilos); los
    diálogos las convierten a ``QPixmap`` en el hilo GUI, porque
    ``QPixmap`` es solo-hilo-GUI (ver ``core/image_pipeline.py``).
    """

    ready = Signal(object, object, object)  # details dict, poster QImage, backdrop QImage
    error = Signal(str)
    stale = Signal(str)  # abort reason: "interrupted" | "locked" | "stale"

    def __init__(
        self,
        tmdb: TmdbContext | None,
        kind: str,
        title: str,
        year: int | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._tmdb = tmdb
        self._kind = kind
        self._title = title
        self._year = year
        self._stop_event = threading.Event()
        self._aborted = False

    def abort(self) -> None:
        """Solicita cancelación cooperativa (Fase 2C, C1/C2). Idempotente."""
        self._aborted = True
        self._stop_event.set()

    def is_aborted(self) -> bool:
        return self._aborted

    def _abort_reason(self) -> str:
        if self._aborted:
            return "interrupted"
        tmdb = self._tmdb
        if tmdb is None or not tmdb.store.is_available:
            return "locked"
        if not tmdb.store.is_fresh(tmdb.snapshot.generation):
            return "stale"
        return "interrupted"

    def run(self) -> None:  # noqa: D401
        tmdb = self._tmdb
        if tmdb is None:
            self.error.emit("Sin cliente TMDB")
            return
        # Re-armar el cliente con guarda ligada a este hilo (H1/H5): cada
        # petición HTTP comprueba interrupción, bloqueo y vigencia.
        guard = make_tmdb_guard(tmdb.store, tmdb.snapshot.generation, self.is_aborted)
        client = TMDBClient(tmdb.snapshot.key, on_request=guard)
        try:
            details = client.find_details(self._kind, self._title, self._year)
        except TMDBRequestAbortedError as exc:
            self.stale.emit(exc.reason)
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/media_detail_dialog.py:run fallo ignorado: %r", exc)
            self.error.emit(str(exc))
            return
        if self._aborted or not tmdb.store.is_fresh(tmdb.snapshot.generation):
            self.stale.emit(self._abort_reason())
            return
        if details.get("error"):
            self.error.emit(details["error"])
            return

        try:
            poster_img = self._download_image(details.get("poster_url"), (300, 450), guard)
            if self._aborted or not tmdb.store.is_fresh(tmdb.snapshot.generation):
                self.stale.emit(self._abort_reason())
                return
            backdrop_img = self._download_image(details.get("backdrop_url"), (640, 360), guard)
        except TMDBRequestAbortedError as exc:
            self.stale.emit(exc.reason)
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/media_detail_dialog.py:run fallo ignorado: %r", exc)
            self.error.emit(str(exc))
            return
        if self._aborted or not tmdb.store.is_fresh(tmdb.snapshot.generation):
            self.stale.emit(self._abort_reason())
            return

        self.ready.emit(details, poster_img, backdrop_img)

    def _download_image(
        self,
        url: str | None,
        max_size: tuple[int, int],
        on_request=None,
    ) -> QImage | None:
        """Descarga una imagen con guarda cooperativa (Fase 2C, H3).

        ``on_request`` se ejecuta antes de la petición y puede lanzar
        ``TMDBRequestAbortedError`` (se propaga al llamante). Devuelve
        ``QImage`` (nunca ``QPixmap``: esto corre en un QThread) con
        lectura acotada a ``MAX_IMAGE_BYTES``.
        """
        if not url:
            return None
        # La URL inicial también se valida (antes la allowlist solo
        # cubría redirects y se derivaba de la propia URL): solo el CDN
        # de imágenes de TMDB por HTTPS, igual que en tmdb_client.
        if not is_allowed_image_url(url):
            return None
        try:
            if on_request is not None:
                on_request()
            req = urllib.request.Request(url, headers={"User-Agent": "devhub/1.0"})  # noqa: S310 - URL validada con is_allowed_image_url
            from core.http_body import (
                deadline_after,
                host_of,
                open_allowed_url,
                read_body_bounded,
            )

            with open_allowed_url(req, timeout=10, allowed_hosts={host_of(url)}) as resp:
                if resp.status != 200:
                    return None
                data = read_body_bounded(resp, MAX_IMAGE_BYTES, deadline=deadline_after(20))
            if len(data) > MAX_IMAGE_BYTES:
                return None
            image = QImage()
            image.loadFromData(data)
            if image.isNull():
                return None
            return image.scaled(
                max_size[0],
                max_size[1],
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/media_detail_dialog.py:<módulo> fallo ignorado: %r", exc)
            return None


def _play_action_text(item: dict[str, Any]) -> str:
    """Texto del botón principal según el estado real de progreso.

    Fuente única ``core.history_progress.movie_progress``: solo
    ``en_progreso`` muestra «Continuar viendo». Pendiente, abierta,
    vista (>=95 %) y neutral conservan «Reproducir».
    """
    try:
        from core.history_progress import movie_progress

        state = movie_progress(
            item.get("progress_ms"),
            item.get("duration_ms"),
            item.get("watched_at"),
        ).get("state")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/media_detail_dialog.py:_play_action_text fallo ignorado: %r", exc)
        state = None
    return "▶ Continuar viendo" if state == "en_progreso" else "▶ Reproducir"


class MediaDetailDialog(QDialog):
    """Diálogo bonito con póster, sinopsis, géneros, tráiler y botones de acción."""

    play_requested = Signal(dict)  # emits the original item dict
    poster_redownload_requested = Signal(dict)  # emits the item to re-download poster
    trailer_requested = Signal(str)  # emits the trailer YouTube URL
    send_to_movies_requested = Signal(dict)  # Descargadas -> copiar a Películas
    send_to_series_requested = Signal(dict)  # Descargadas -> copiar a Series
    move_to_library_requested = Signal(dict)  # archivo local -> mover (elegir destino)

    def __init__(
        self,
        item: dict[str, Any],
        tmdb: TmdbContext | None,
        tmdb_status: str = "ok",
        parent: QWidget | None = None,
        worker_registry=None,
        external_details: dict[str, Any] | None = None,
    ):
        super().__init__(parent)
        self._item = item
        self._tmdb = tmdb
        self._tmdb_status = tmdb_status
        self._worker_registry = worker_registry
        # Ficha de un estreno TMDB externo a la biblioteca: no hay
        # reproducción ni carpeta local; solo sinopsis + tráiler.
        self._external_details = (
            dict(external_details) if isinstance(external_details, dict) else None
        )
        self._title = item.get("title", "")
        self._kind = item.get("kind", "movie")
        self._year = item.get("year")
        self._local_poster = item.get("poster")
        self._trailer_url: str | None = None
        self._fetch_thread: MediaDetailFetchThread | None = None
        # Handles QMetaObject.Connection de ready/error/stale del hilo
        # en curso. La desconexión es SIEMPRE por handle
        # (QObject.disconnect(handle)): disconnect(callable) drena el
        # refcount de True en PySide6 6.12.0/CPython 3.10 hasta SIGABRT.
        self._fetch_conns: list = []

        self.setWindowTitle(self._title)
        self.setModal(True)
        self.setMinimumSize(800, 560)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._build_ui()
        self._fetch_details()

    def _build_ui(self) -> None:
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {BG};
                color: {TEXT};
            }}
            QLabel#title {{
                font-size: 22px;
                font-weight: 700;
                color: {TEXT};
            }}
            QLabel#meta {{
                color: {TEXT_MUTED};
                font-size: 13px;
            }}
            QLabel#overview {{
                color: {TEXT};
                font-size: 13px;
                line-height: 1.5;
            }}
            QLabel#genre {{
                color: {TEXT_MUTED};
                font-size: 12px;
                padding: 3px 8px;
                background-color: {SURFACE_ALT};
                border-radius: 10px;
            }}
            QPushButton {{
                background-color: {SURFACE_ALT};
                color: {TEXT};
                border: 1px solid {BORDER};
                border-radius: 8px;
                padding: 9px 18px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: {SURFACE_HOVER};
                border-color: {BORDER_LIGHT};
            }}
            QPushButton#primary {{
                background-color: {ACCENT};
                color: #08111c;
                border-color: {ACCENT};
            }}
            QPushButton#primary:hover {{
                background-color: {ACCENT_HOVER};
                border-color: {ACCENT_HOVER};
            }}
            QPushButton#danger {{
                background-color: transparent;
                color: #ff7a72;
                border-color: #6b3535;
            }}
        """)

        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # Columna izquierda: póster + backdrop
        self.left_widget = QWidget()
        self.left_widget.setFixedWidth(360)
        self.left_widget.setStyleSheet(
            f"background-color: {SURFACE}; border-right: 1px solid {BORDER};"
        )
        left_layout = QVBoxLayout(self.left_widget)
        left_layout.setContentsMargins(16, 16, 16, 16)
        left_layout.setSpacing(12)

        # Póster
        self.poster_label = QLabel()
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster_label.setFixedSize(320, 480)
        self.poster_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px;")
        left_layout.addWidget(self.poster_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        # Backdrop pequeño (opcional)
        self.backdrop_label = QLabel()
        self.backdrop_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.backdrop_label.setFixedSize(320, 180)
        self.backdrop_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px;")
        left_layout.addWidget(self.backdrop_label, alignment=Qt.AlignmentFlag.AlignHCenter)
        left_layout.addStretch(1)

        main.addWidget(self.left_widget)

        # Columna derecha: info
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(24, 24, 24, 24)
        right_layout.setSpacing(12)

        self.title_label = QLabel(self._title)
        self.title_label.setObjectName("title")
        # Datos de TMDB son texto no confiable: nunca rich-text (AutoText
        # interpretaría markup del título/sinopsis como HTML de Qt).
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        right_layout.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("meta")
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        right_layout.addWidget(self.meta_label)

        # Géneros
        self.genres_widget = QWidget()
        self.genres_layout = QHBoxLayout(self.genres_widget)
        self.genres_layout.setContentsMargins(0, 0, 0, 0)
        self.genres_layout.setSpacing(6)
        right_layout.addWidget(self.genres_widget)

        # Separador
        sep = QWidget()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {BORDER};")
        right_layout.addWidget(sep)

        # Sinopsis
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.overview_label = QLabel("")
        self.overview_label.setObjectName("overview")
        self.overview_label.setTextFormat(Qt.TextFormat.PlainText)
        self.overview_label.setWordWrap(True)
        self.overview_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.overview_label)
        right_layout.addWidget(scroll, 1)

        # Botones de acción
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_play = QPushButton(
            _play_action_text(self._item if isinstance(self._item, dict) else {})
        )
        self.btn_play.setObjectName("primary")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self._on_play)
        btn_row.addWidget(self.btn_play)

        self.btn_trailer = QPushButton("🎬 Ver tráiler")
        self.btn_trailer.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_trailer.clicked.connect(self._on_trailer)
        btn_row.addWidget(self.btn_trailer)

        self.btn_folder = QPushButton("📁 Abrir carpeta")
        self.btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_folder.clicked.connect(self._on_folder)
        btn_row.addWidget(self.btn_folder)

        self.btn_redownload_poster = QPushButton("🔄 Re-descargar póster")
        self.btn_redownload_poster.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_redownload_poster.clicked.connect(self._on_redownload)
        btn_row.addWidget(self.btn_redownload_poster)

        # Descargadas: copiar al directorio de películas o de series.
        self.btn_send_movies = QPushButton("➡ Enviar a Películas")
        self.btn_send_movies.setToolTip("Copiar este archivo a la carpeta de películas")
        self.btn_send_movies.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send_movies.clicked.connect(self._on_send_movies)
        btn_row.addWidget(self.btn_send_movies)

        self.btn_send_series = QPushButton("➡ Enviar a Series")
        self.btn_send_series.setToolTip("Copiar este archivo a la carpeta de series")
        self.btn_send_series.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send_series.clicked.connect(self._on_send_series)
        btn_row.addWidget(self.btn_send_series)

        # Archivo local (p. ej. «Abrir con DevHub»/Continuar viendo): mover
        # al destino elegido entre Películas y Series.
        self.btn_move_library = QPushButton("Mover archivo a…")
        self.btn_move_library.setToolTip(
            "Mover este archivo a Películas o a Series (elegir destino)"
        )
        self.btn_move_library.setAccessibleName("Mover archivo a biblioteca")
        self.btn_move_library.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_move_library.clicked.connect(self._on_move_to_library)
        btn_row.addWidget(self.btn_move_library)
        _local_path = str(self._item.get("path") or "") if isinstance(self._item, dict) else ""
        _has_local_file = bool(
            _local_path and self._external_details is None and Path(_local_path).is_file()
        )
        self.btn_move_library.setVisible(_has_local_file)

        is_download = isinstance(self._item, dict) and self._item.get("source") == "downloads"
        self.btn_send_movies.setVisible(bool(is_download))
        self.btn_send_series.setVisible(bool(is_download))

        btn_row.addStretch(1)
        right_layout.addLayout(btn_row)

        main.addWidget(right, 1)

    def _fetch_details(self) -> None:
        # Mostrar póster local mientras tanto
        if self._local_poster:
            pix = QPixmap(self._local_poster)
            if not pix.isNull():
                pix = pix.scaled(
                    320,
                    480,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.poster_label.setPixmap(pix)

        # Estreno TMDB externo: los datos ya vienen resueltos (caché de
        # Novedades); no hay fetch ni reproducción posible.
        if self._external_details is not None:
            self._paint_external_details(self._external_details)
            return

        if self._tmdb is None:
            kind_text = "Serie" if self._kind == "series" else "Película"
            meta_parts = [kind_text]
            if self._year:
                meta_parts.append(str(self._year))
            self.meta_label.setText(" · ".join(meta_parts))
            if self._tmdb_status == "missing":
                self.overview_label.setText(
                    "Sin sinopsis disponible (no hay clave TMDB en la bóveda). "
                    "Puedes descargar la portada con «Re-descargar póster»."
                )
            else:
                self.overview_label.setText(
                    "Sin sinopsis disponible (desbloquea la Bóveda para ver la información online)."
                )
            self.btn_trailer.setEnabled(False)
            self.btn_trailer.setToolTip("Configura la clave de TMDB para ver el tráiler")
            return

        self.overview_label.setText("Cargando información de TMDB…")

        thread = MediaDetailFetchThread(self._tmdb, self._kind, self._title, self._year, self)
        self._drop_fetch_conns()
        try:
            self._fetch_conns = [
                thread.ready.connect(self._on_details_ready),
                thread.error.connect(self._on_details_error),
                thread.stale.connect(self._on_details_stale),
            ]
        except RuntimeError:
            self._fetch_conns = []
        if self._worker_registry is not None:
            try:
                if not self._worker_registry.track(thread):
                    # Registro en drenaje: no iniciar el hilo (H-2C-03).
                    # La ficha sigue operativa con contenido local.
                    thread.deleteLater()
                    self.overview_label.setText(
                        "Sesión de bóveda cambiada; esta ficha usa contenido local."
                    )
                    return
            except RuntimeError:
                pass
        # Retención fuerte local hasta finished (vale también sin registro).
        self._retain_fetch_thread(thread)
        thread.start()

    def _retain_fetch_thread(self, thread: MediaDetailFetchThread | None) -> None:
        """Conserva la referencia fuerte hasta ``finished`` (H-2C-02).

        Garantiza la supervivencia del objeto Python incluso con
        ``worker_registry=None``: sin esta retención, soltar la última
        referencia destruiría el QThread en marcha. Al terminar, se
        libera la referencia y se programa ``deleteLater``.
        """
        if thread is None:
            return
        self._fetch_thread = thread
        try:
            thread.finished.connect(self._on_fetch_finished)
        except RuntimeError:
            pass
        try:
            thread.finished.connect(thread.deleteLater)
        except RuntimeError:
            pass

    def _on_fetch_finished(self) -> None:
        """Libera la referencia fuerte retenida hasta la finalización."""
        thread = self.sender()
        if thread is None or thread is self._fetch_thread:
            self._fetch_thread = None

    def _abort_fetch(self) -> None:
        """Cancela el fetch y desvincula el hilo del diálogo (Fase 2C, C2).

        Cierre inmediato sin esperas: el hilo termina solo (guarda o
        timeout). El QThread se desvincula del diálogo con
        ``setParent(None)`` para que la destrucción del diálogo no lo
        destruya en marcha; la referencia fuerte se conserva hasta
        ``finished`` (vía ``_retain_fetch_thread``) y la destrucción se
        programa solo entonces con ``deleteLater``. Nunca se actualizan
        widgets destruidos. Idempotente.
        """
        thread = self._fetch_thread
        if thread is None:
            return
        try:
            thread.abort()
        except RuntimeError:
            pass
        # Desconexión por handle (nunca por callable): conserva la
        # semántica (los slots dejan de recibir) sin tocar refcounts.
        self._drop_fetch_conns()
        try:
            thread.setParent(None)
        except RuntimeError:
            pass

    def _drop_fetch_conns(self) -> None:
        """Desconecta por handle las señales del fetch en curso (idempotente).

        Seguro si el hilo ya terminó o fue destruido: Qt retira las
        conexiones al destruirse y ``QObject.disconnect(handle)`` sobre
        un handle inválido es un no-op.
        """
        from PySide6.QtCore import QObject as _QObject

        conns, self._fetch_conns = list(self._fetch_conns), []
        for conn in conns:
            try:
                _QObject.disconnect(conn)
            except (RuntimeError, TypeError, AttributeError):
                pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._abort_fetch()
        super().closeEvent(event)

    def reject(self) -> None:  # noqa: N802 - Qt API
        self._abort_fetch()
        super().reject()

    def _paint_external_details(self, details: dict[str, Any]) -> None:
        """Pinta una ficha de estreno externo (sin reproducir ni carpetas)."""
        title = str(details.get("title") or self._title or "Sin título")
        self.title_label.setText(title)
        self.setWindowTitle(title)

        meta_parts: list[str] = []
        release = str(details.get("release_date") or "")
        if len(release) >= 10 and release[4] == "-" and release[7] == "-":
            try:
                meta_parts.append(f"Estreno {release[8:10]}/{release[5:7]}/{release[0:4]}")
            except (IndexError, TypeError):
                pass
        elif details.get("year"):
            meta_parts.append(str(details["year"]))
        if details.get("rating") is not None:
            try:
                meta_parts.append(f"★ {float(details['rating']):.1f}")
            except (TypeError, ValueError):
                pass
        meta_parts.append("Película · TMDB")
        self.meta_label.setText(" · ".join(meta_parts))

        for i in reversed(range(self.genres_layout.count())):
            item = self.genres_layout.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        for g in details.get("genres", [])[:6]:
            if not g:
                continue
            chip = QLabel(str(g))
            chip.setObjectName("genre")
            chip.setStyleSheet(
                f"color: {TEXT}; font-size: 12px; padding: 3px 8px; background-color: {SURFACE_ALT}; border-radius: 10px;"
            )
            self.genres_layout.addWidget(chip)
        self.genres_layout.addStretch(1)

        overview = str(details.get("overview") or "").strip()
        self.overview_label.setText(overview if overview else "Sin sinopsis disponible en TMDB.")

        trailer = safe_trailer_url(details.get("trailer_url"))
        if trailer:
            self._trailer_url = trailer
            self.btn_trailer.setEnabled(True)
        else:
            self._trailer_url = None
            self.btn_trailer.setEnabled(False)
            self.btn_trailer.setToolTip("No hay tráiler disponible en TMDB")

        # Solo info + tráiler: sin reproducir, sin carpeta, sin re-descarga.
        for btn in (
            self.btn_play,
            self.btn_folder,
            self.btn_redownload_poster,
            self.btn_move_library,
        ):
            try:
                btn.setVisible(False)
            except RuntimeError:
                pass

    def _on_details_ready(
        self, details: dict[str, Any], poster: QImage | None, backdrop: QImage | None
    ) -> None:
        if details.get("error"):
            self.overview_label.setText(f"No se pudo obtener información: {details['error']}")
            return
        # QImage (worker) -> QPixmap (hilo GUI, este método).
        poster_pix = (
            QPixmap.fromImage(poster) if poster is not None and not poster.isNull() else None
        )
        backdrop_pix = (
            QPixmap.fromImage(backdrop) if backdrop is not None and not backdrop.isNull() else None
        )

        # Update title
        title = details.get("title", self._title)
        self.title_label.setText(title)
        self.setWindowTitle(title)

        # Meta line
        meta_parts = []
        if details.get("year"):
            meta_parts.append(str(details["year"]))
        if details.get("rating") is not None:
            meta_parts.append(f"★ {details['rating']:.1f}")
        if details.get("runtime"):
            hrs = details["runtime"] // 60
            mins = details["runtime"] % 60
            meta_parts.append(f"{hrs}h {mins:02d}min" if hrs else f"{mins}min")
        kind_text = "Serie" if self._kind == "series" else "Película"
        meta_parts.append(kind_text)
        self.meta_label.setText(" · ".join(meta_parts))

        # Genres
        for i in reversed(range(self.genres_layout.count())):
            item = self.genres_layout.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        for g in details.get("genres", [])[:6]:
            chip = QLabel(g)
            chip.setTextFormat(Qt.TextFormat.PlainText)
            chip.setObjectName("genre")
            chip.setStyleSheet(
                f"color: {TEXT}; font-size: 12px; padding: 3px 8px; background-color: {SURFACE_ALT}; border-radius: 10px;"
            )
            self.genres_layout.addWidget(chip)
        self.genres_layout.addStretch(1)

        # Overview
        overview = details.get("overview", "")
        self.overview_label.setText(overview if overview else "Sin sinopsis disponible.")

        # Poster
        if poster_pix is not None and not poster_pix.isNull():
            self.poster_label.setPixmap(poster_pix)

        # Backdrop
        if backdrop_pix is not None and not backdrop_pix.isNull():
            self.backdrop_label.setPixmap(backdrop_pix)

        # Trailer button state (revalidado: details puede venir de caché)
        trailer_url = safe_trailer_url(details.get("trailer_url"))
        if trailer_url:
            self._trailer_url = trailer_url
            self.btn_trailer.setEnabled(True)
        else:
            self._trailer_url = None
            self.btn_trailer.setEnabled(False)
            self.btn_trailer.setToolTip("No hay tráiler disponible en TMDB")

    def _on_details_error(self, msg: str) -> None:
        self.overview_label.setText(f"Error al cargar detalles: {msg}")

    def _on_details_stale(self, reason: str) -> None:
        if reason == "interrupted":
            return  # cierre en curso: los slots ya están desvinculados
        self.overview_label.setText(
            "Sesión de bóveda cambiada; vuelve a abrir la ficha para ver la información online."
        )

    def _on_play(self) -> None:
        self.play_requested.emit(self._item)
        self.accept()

    def _on_trailer(self) -> None:
        url = safe_trailer_url(self._trailer_url)
        if not url:
            return
        QDesktopServices.openUrl(QUrl(url))

    def _on_folder(self) -> None:
        path = self._item.get("path")
        if path:
            from pathlib import Path

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def _on_redownload(self) -> None:
        # Signal to parent to trigger poster re-download for this single item
        self.poster_redownload_requested.emit(self._item)
        self.accept()

    def _on_send_movies(self) -> None:
        self.send_to_movies_requested.emit(self._item)
        self.accept()

    def _on_send_series(self) -> None:
        self.send_to_series_requested.emit(self._item)
        self.accept()

    def _on_move_to_library(self) -> None:
        self.move_to_library_requested.emit(self._item)
        self.accept()
