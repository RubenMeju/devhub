"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

from ui.ocio_host import OcioHostAttrs

import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from core.config import update_media_preferences
from core.music_consts import KIND_ALBUM, KIND_ARTIST, KIND_COLLECTION, KIND_PLAYLIST, KIND_TRACK
from ui.player_helpers import has_multimedia

if TYPE_CHECKING:
    from ui.player_widget import PlayerWidget


import logging

# Debounce (ms) al persistir media.volume tras arrastrar el slider.
_VOLUME_PERSIST_DEBOUNCE_MS = 500

logger = logging.getLogger("ui.ocio_tab")


class OcioPlayerBridgeMixin(OcioHostAttrs):
    def _on_card_clicked(self, item: dict[str, Any]) -> None:
        # Música: clic abre la página en línea (cantante/álbum). Las
        # fichas modales legacy se retiraron (F2): sin página, nada.
        if isinstance(item, dict) and item.get("kind") in (
            KIND_ARTIST,
            KIND_COLLECTION,
            KIND_PLAYLIST,
        ):
            self._show_music_artist_page(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == KIND_ALBUM:
            self._show_music_album_page(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == KIND_TRACK:
            self._play_music_track(dict(item))
            return
        # Estreno TMDB externo: solo ficha informativa + tráiler.
        if isinstance(item, dict) and item.get("external"):
            self._open_external_detail(item)
            return
        if "seasons" in item:
            self._open_series_dialog(item)
            return

        from ui.media_detail_dialog import MediaDetailDialog

        # H-2C-03: durante el drenaje no se resuelve TMDB; la ficha abre
        # en modo local sin crear workers.
        registry = getattr(self, "_worker_registry", None)
        if registry is not None and registry.is_draining:
            tmdb, status = None, "locked"
        else:
            tmdb, status = self._tmdb_context_or_none()

        pending_move: list[dict[str, Any]] = []
        try:
            dialog = MediaDetailDialog(
                item=item,
                tmdb=tmdb,
                tmdb_status=status,
                parent=self._qwidget(),
                worker_registry=getattr(self, "_worker_registry", None),
            )
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.play_requested.connect(self._on_card_double_clicked)
            dialog.poster_redownload_requested.connect(self._on_redownload_poster)
            try:
                dialog.send_to_movies_requested.connect(
                    lambda it: self._on_send_download(it, "movies")
                )
                dialog.send_to_series_requested.connect(
                    lambda it: self._on_send_download(it, "series")
                )
                dialog.move_to_library_requested.connect(lambda it: pending_move.append(dict(it)))
            except (AttributeError, RuntimeError):
                pass
            self._open_detail_dialogs.append(dialog)
            try:
                dialog.exec()
            finally:
                try:
                    self._open_detail_dialogs.remove(dialog)
                except ValueError:
                    pass
                # La ficha es modal: si se lanzó la reproducción desde ella,
                # el showEvent del player ocurrió con el modal aún abierto y
                # la OSD embebida (seek + botones + pantalla completa) quedó
                # oculta. Re-sincronizar al cerrarse la deja visible al acto
                # (el sondeo de respaldo también la recuperaría a los ~500ms).
                try:
                    player = getattr(self, "_player_widget", None)
                    if player is not None:
                        player._sync_emb_overlay()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_player_bridge.py:_on_card_clicked fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_card_clicked fallo ignorado: %r", exc)
            QMessageBox.critical(self._qwidget(), "Error", f"No se pudo abrir la ficha: {exc}")
        if pending_move:
            try:
                handler = getattr(self, "_on_detail_move_to_library", None)
                if callable(handler):
                    handler(pending_move[-1])
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_on_card_clicked mover fallo ignorado: %r", exc
                )

    def _open_external_detail(self, item: dict[str, Any]) -> None:
        """Ficha de solo lectura para un estreno TMDB (info + tráiler).

        Los datos ya vienen resueltos por la caché de Novedades; no hay
        fetch ni reproducción. Si la bóveda está desbloqueada y hay
        clave, el diálogo puede mostrar el tráiler ya resuelto en fondo.
        """
        from ui.media_detail_dialog import MediaDetailDialog

        try:
            details = dict(item)
            dialog = MediaDetailDialog(
                item=item,
                tmdb=None,
                tmdb_status="ok",
                parent=self._qwidget(),
                worker_registry=getattr(self, "_worker_registry", None),
                external_details=details,
            )
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._open_detail_dialogs.append(dialog)
            try:
                dialog.exec()
            finally:
                try:
                    self._open_detail_dialogs.remove(dialog)
                except ValueError:
                    pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_external_detail fallo ignorado: %r", exc)
            QMessageBox.critical(self._qwidget(), "Error", f"No se pudo abrir la ficha: {exc}")

    def _open_series_dialog(self, show: dict[str, Any]) -> None:
        from ui.series_dialog import SeriesDetailDialog

        # H-2C-03: durante el drenaje no se resuelve TMDB; la ficha abre
        # en modo local sin crear workers.
        registry = getattr(self, "_worker_registry", None)
        if registry is not None and registry.is_draining:
            tmdb, status = None, "locked"
        else:
            tmdb, status = self._tmdb_context_or_none()

        try:
            dialog = SeriesDetailDialog(
                show=show,
                tmdb=tmdb,
                tmdb_status=status,
                watched_paths=self._watched_paths(),
                parent=self._qwidget(),
                worker_registry=getattr(self, "_worker_registry", None),
            )
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.play_requested.connect(self._on_series_dialog_play)
            dialog.poster_redownload_requested.connect(self._on_redownload_poster)
            try:
                dialog.send_requested.connect(lambda it: self._on_send_download(it, "series"))
            except (AttributeError, RuntimeError):
                pass
            try:
                dialog.send_show_requested.connect(self._on_send_show)
            except (AttributeError, RuntimeError):
                pass
            self._active_series_dialog = dialog
            self._series_pending_play = None
            # Modal más grande y centrada sobre la ventana principal
            # (en lugar de dejar la posición al gestor de ventanas).
            try:
                win = self.window()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_open_series_dialog fallo ignorado: %r", exc)
                win = None
            if win is not None:
                try:
                    avail = win.geometry()
                    dw = max(960, min(1200, int(avail.width() * 0.82)))
                    dh = max(680, min(860, int(avail.height() * 0.86)))
                    dialog.resize(dw, dh)
                    frame = dialog.frameGeometry()
                    frame.moveCenter(avail.center())
                    dialog.move(frame.topLeft())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_player_bridge.py:_open_series_dialog fallo ignorado: %r", exc
                    )
            # Velo oscuro tras la modal: enfoca la ficha atenuando lo
            # que queda debajo (ventana principal completa). El diálogo
            # es una ventana top-level y queda por encima del velo.
            backdrop = None
            try:
                host = win if isinstance(win, QWidget) else self._qwidget()
                backdrop = QWidget(host)
                backdrop.setObjectName("seriesDialogDim")
                backdrop.setStyleSheet(
                    "QWidget#seriesDialogDim { background-color: rgba(0, 0, 0, 185); }"
                )
                try:
                    backdrop.setGeometry(host.rect())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_player_bridge.py:_open_series_dialog fallo ignorado: %r", exc
                    )
                backdrop.show()
                backdrop.raise_()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_open_series_dialog fallo ignorado: %r", exc)
                backdrop = None
            try:
                dialog.exec()
            finally:
                self._active_series_dialog = None
                try:
                    if backdrop is not None:
                        backdrop.hide()
                        backdrop.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_player_bridge.py:_open_series_dialog fallo ignorado: %r", exc
                    )
            pending = getattr(self, "_series_pending_play", None)
            self._series_pending_play = None
            if isinstance(pending, dict) and pending:
                # Tras el cierre: una sola petición de reproducción.
                self._play_item(pending)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_series_dialog fallo ignorado: %r", exc)
            self._active_series_dialog = None
            QMessageBox.critical(self._qwidget(), "Error", f"No se pudo abrir la ficha: {exc}")

    def _on_series_dialog_play(self, item: dict[str, Any]) -> None:
        """Ver en la ficha de serie: cierra el diálogo y reproduce tras el cierre.

        El diálogo se abre con ``exec()`` (bucle modal): aceptar aquí y
        reproducir después evita reentradas y dobles reproducciones.
        Si el archivo no existe, no se cierra: ``_play_item`` muestra el
        aviso actual con el diálogo aún abierto.
        """
        try:
            target = dict(item) if isinstance(item, dict) else {}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_series_dialog_play fallo ignorado: %r", exc)
            target = {}
        if "seasons" in target:
            try:
                episode = self._first_unwatched_episode(target)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_on_series_dialog_play fallo ignorado: %r", exc
                )
                episode = None
            if episode is None:
                return
            target = dict(episode)
        try:
            path = str(target.get("path") or "")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_series_dialog_play fallo ignorado: %r", exc)
            path = ""
        if path and not Path(path).is_file():
            self._play_item(target)
            return
        self._series_pending_play = target
        dlg = getattr(self, "_active_series_dialog", None)
        if dlg is not None:
            try:
                dlg.accept()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_on_series_dialog_play fallo ignorado: %r", exc
                )

    def _on_card_double_clicked(self, item: dict[str, Any]) -> None:
        # Estreno externo: el doble-clic abre la misma ficha informativa.
        if isinstance(item, dict) and item.get("external"):
            self._open_external_detail(item)
            return
        if "seasons" in item:
            episode = self._first_unwatched_episode(item)
            if episode is None:
                return
            self._play_item(episode)
            return
        if isinstance(item, dict) and item.get("kind") in (
            "musicartist",
            "musiccollection",
            "musicplaylist",
        ):
            self._play_music_artist(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == "musicdir":
            tracks = [dict(t) for t in (item.get("tracks") or []) if isinstance(t, dict)]
            if tracks:
                self._play_music_folder(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == "music":
            self._play_music_track(dict(item))
            return
        self._play_item(item)

    def _on_play_requested(self, item: dict[str, Any]) -> None:
        self._play_item(item)

    def _open_media_file(self, path: str) -> bool:
        """Open a media file with the system default app (multiplataforma Qt).

        Fallback externo cuando el reproductor integrado no está disponible
        (sin Qt Multimedia o reproducción sin registro). Solo lanza el
        reproductor externo; registrar el visionado es responsabilidad de
        :meth:`_play_item`.
        """
        file_path = Path(path)
        if not file_path.is_file():
            return False
        try:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(file_path)))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_media_file fallo ignorado: %r", exc)
            opened = False
        if not opened:
            # Fallback por SO: os.startfile (Windows) / xdg-open (Linux).
            try:
                from core.platform_utils import is_windows, launch_detached

                if is_windows():
                    os.startfile(str(file_path))  # noqa: S606  # type: ignore[attr-defined]
                else:
                    launch_detached(["xdg-open", str(file_path)])
                opened = True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_open_media_file fallo ignorado: %r", exc)
                opened = False
        return bool(opened)

    def _play_item(self, item: dict[str, Any], *, record_watched: bool = True) -> None:
        path = item.get("path")
        if not path:
            return
        # Al reproducir vídeo/serie fuera de la cola musical, la cola deja
        # de estar activa (evita un "siguiente" musical fantasma).
        try:
            if item.get("kind") != "music" and getattr(self, "_music_queue_active", False):
                # Solo se desactiva si el item no pertenece a la cola actual.
                cur_paths = {
                    str(t.get("path") or "")
                    for t in (getattr(self, "_music_queue", None) or [])
                    if isinstance(t, dict)
                }
                if str(path) not in cur_paths:
                    self._music_queue_active = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_play_item fallo ignorado: %r", exc)
        file_path = Path(path)
        if not file_path.is_file():
            try:
                QMessageBox.information(
                    self._qwidget(),
                    "Reproducir",
                    "El archivo ya no existe o fue eliminado de la biblioteca.",
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_play_item fallo ignorado: %r", exc)
            return
        # Scrobbling: arranque de escucha (now-playing + estado para el
        # umbral). Solo caminos con registro (la preescucha externa no
        # informa de posición y no cuenta).
        if record_watched and item.get("kind") == "music":
            self._scrobble_begin(item)

        # Ruta integrada (Fase 14.1/H3): reproductor dentro de DevHub.
        # Solo para reproducciones con registro; la vista previa sin
        # registro (record_watched=False) y los entornos sin Qt Multimedia
        # conservan la apertura externa histórica.
        # Con Multimedia disponible NO hay fallback externo: si el player
        # no abre el archivo, el error ya fue mostrado al usuario y se
        # vuelve a la biblioteca sin registros espurios ni diálogos dobles.
        # Player lazy: la primera reproducción construye el widget; si
        # la construcción fallara se conserva el fallback externo.
        if record_watched and has_multimedia() and self._ensure_player_widget() is not None:
            try:
                handled = self._open_in_player(item)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_play_item fallo ignorado: %r", exc)
                try:
                    QMessageBox.warning(self._qwidget(), "Reproductor", "No se pudo abrir el archivo.")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_player_bridge.py:_play_item fallo ignorado: %r", exc)
                return
            if handled:
                return
            return

        self._open_media_file(str(file_path))
        if not record_watched:
            return

        # R3: el reproductor externo no informa de su posición; abrir con
        # él no debe destruir el progreso guardado por el reproductor
        # integrado. Si ya existe registro con progreso, se re-marca con
        # sus mismos valores (solo refresca recencia/metadatos); la guarda
        # anti-degradado de MediaManager.mark_watched lo protege además.
        # Record in history (episodes keep their SxxExx label as subtitle;
        # item["title"] already holds the show name, official one if known).
        prev_progress = 0
        prev_duration: int | None = None
        try:
            prev = self._history_record_for(str(file_path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_play_item fallo ignorado: %r", exc)
            prev = None
        if prev is not None:
            try:
                prev_progress = int(prev.get("progress_ms") or 0)
            except (TypeError, ValueError):
                prev_progress = 0
            try:
                raw_duration = prev.get("duration_ms")
                prev_duration = int(raw_duration) if raw_duration is not None else None
            except (TypeError, ValueError):
                prev_duration = None
        self._queue_mark_watched(
            path=str(file_path),
            title=item.get("title", ""),
            kind=item.get("kind", "movie"),
            progress_ms=prev_progress if prev_progress > 0 else 0,
            duration_ms=prev_duration,
            year=item.get("year"),
            subtitle=(
                item.get("episode_label")
                if item.get("kind") == "series"
                else (item.get("subtitle") or item.get("artist"))
                if item.get("kind") == "music"
                else None
            ),
        )

        # Refresh history cards and any open series dialog marks
        self._load_history()
        if self._active_series_dialog is not None:
            try:
                self._active_series_dialog.refresh_watched(self._watched_paths())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_play_item fallo ignorado: %r", exc)

    def _ensure_player_widget(self) -> PlayerWidget | None:
        """Devuelve el reproductor integrado, creándolo en el primer uso.

        Perezoso a propósito: `PlayerWidget` tarda ~230 ms en construirse
        y la inmensa mayoría de sesiones no reproduce nada; construirlo
        en `_build_ui` penalizaba cada arranque. Idempotente: si ya
        existe (creado aquí o inyectado por tests) se devuelve tal cual
        sin re-conectar señales. Ante fallo de construcción devuelve
        `None` (el llamante aplica el fallback externo de siempre).
        Nunca lanza.
        """
        player = getattr(self, "_player_widget", None)
        if player is not None:
            return player
        try:
            # Import perezoso: ui.player_widget arrastra QtMultimedia y
            # decenas de widgets; importarlo al abrir Ocio penalizaba
            # cada arranque aunque nunca se reproduzca nada.
            from ui.player_widget import PlayerWidget

            page = getattr(self, "player_page", None)
            widget = PlayerWidget(parent=page)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc)
            self._player_widget = None
            return None
        try:
            widget.back_requested.connect(self._hide_player)
            widget.save_progress.connect(self._on_player_save)
            try:
                widget.move_to_library_requested.connect(self._on_player_move_to_library)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin botón mover
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget mover fallo ignorado: %r", exc
                )
            widget.error_message.connect(self._on_player_error)
            widget.next_requested.connect(self._on_player_next)
            widget.stopped.connect(self._on_player_stopped)
            try:
                widget.file_dropped.connect(self._on_external_file_dropped)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                )
            try:
                widget.audio_output_changed.connect(self._on_player_audio_output)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                )
            # Gapless: el widget pide el siguiente tema al proveedor
            # (orden vivo de la cola) para precargarlo en su segundo
            # reproductor; sin proveedor no hay precarga (flujo normal).
            try:
                widget._gapless_next_provider = lambda it: (
                    self._next_for_player(dict(it)) if isinstance(it, dict) else None
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget gapless fallo ignorado: %r", exc
                )
            # Cola musical: autoplay al terminar tema, «anterior» y foto
            # de estado para la mini-barra global (todas tolerantes).
            for _sig_name, _slot in (
                ("track_finished", self._on_music_track_finished),
                ("prev_requested", self._on_music_prev_requested),
                ("playback_state_changed", self._on_player_playback_state),
                ("pip_restore_requested", self._on_pip_restore_requested),
                ("pip_close_requested", self._on_pip_close_requested),
            ):
                try:
                    _sig = getattr(widget, _sig_name, None)
                    if _sig is not None:
                        _sig.connect(_slot)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                    )
            # Volumen persistido (media.volume): el slider emite muchos
            # valores seguidos al arrastrar; se guarda con debounce.
            try:
                if getattr(self, "_player_volume_timer", None) is None:
                    self._player_volume_pending: int | None = None
                    self._player_volume_timer = QTimer(self._qwidget())
                    self._player_volume_timer.setSingleShot(True)
                    self._player_volume_timer.setInterval(_VOLUME_PERSIST_DEBOUNCE_MS)
                    self._player_volume_timer.timeout.connect(self._save_player_volume_pending)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                )
            try:
                widget.volume_changed.connect(self._on_player_volume)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                )
            try:
                widget.playback_rate_changed.connect(self._on_player_playback_rate)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                )
            # Instalación en la página del reproductor (su layout se
            # creó en _build_ui; si falta —p. ej. tabs sintéticas de
            # test—, se crea aquí sin márgenes).
            if page is not None:
                layout = page.layout()
                if layout is None:
                    layout = QVBoxLayout(page)
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.setSpacing(0)
                # La barra de transporte musical (si existe) va ABAJO:
                # el reproductor se inserta antes que ella.
                if getattr(self, "_music_transport", None) is not None:
                    layout.insertWidget(0, widget, 1)
                else:
                    layout.addWidget(widget, 1)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc)
            try:
                widget.deleteLater()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/ocio_player_bridge.py:_ensure_player_widget fallo ignorado: %r", exc
                )
            self._player_widget = None
            return None
        self._player_widget = widget
        return widget

    def _open_in_player(self, item: dict[str, Any]) -> bool:
        """Cede el item al reproductor integrado.

        Devuelve ``True`` cuando el player se encarga (abierto con éxito
        o error ya notificado al usuario): el llamante no debe abrir
        nada externamente. Solo devuelve ``False`` sin player o sin
        Qt Multimedia, único caso con fallback externo permitido (H3).

        R1: la orden de reinicio (``_restart_paths``, puesta por Detener
        expreso) se consume UNA sola vez: si la apertura tiene éxito, la
        ruta sale del conjunto para que el progreso nuevo posterior
        vuelva a reanudarse. Sin éxito se conserva (el reinicio sigue
        pendiente).
        """
        if not has_multimedia():
            return False
        player = self._ensure_player_widget()
        if player is None:
            return False
        # Mitigación gapless (avance musical EOF): el player ya paró y
        # ya guardó al llegar al final (EndOfMedia); stop_and_save
        # re-emitiría el guardado y drenaría eventos, y el flush de la
        # lectura siguiente podía esperar bloqueando el arranque. La
        # música no reanuda por defecto y no abre sesión, así que
        # saltar ambos pasos en música→música tras EOF no pierde
        # semántica (el guardado del tema anterior sigue en la cola
        # del worker). El hueco restante es la recarga del backend.
        _eof_music = (
            str(item.get("kind") or "") == "music"
            and bool(getattr(player, "_ended", False))
            and str((getattr(player, "_item", None) or {}).get("kind") or "") == "music"
        )
        # H4: guardar el contenido actual antes de cambiar, sin ceros
        # espurios, y drenar sus señales pendientes mientras están
        # suprimidas por _stopping.
        try:
            if getattr(player, "_item", None) and not _eof_music:
                player.stop_and_save()
                try:
                    from PySide6.QtCore import QCoreApplication

                    QCoreApplication.sendPostedEvents(player, 0)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Fase 1: una sola lectura del historial por apertura (antes
        # dos completas, cada una con overlay TMDB por registro).
        _record = self._history_record_for(str(item.get("path") or ""), flush=not _eof_music)
        resume_ms = self._resume_position_ms(item, _record)
        known_ms = self._known_duration_ms(item, _record)
        next_item, next_source = self._next_for_player_ex(item)
        try:
            from core.config import sanitize_autoplay_next

            media = self.config.get("media")
            raw = media.get("autoplay_next") if isinstance(media, dict) else None
            player.set_autoplay_enabled(sanitize_autoplay_next(raw))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # LED del ratón en pantalla completa (preferencia del usuario).
        try:
            from core.config import sanitize_mouse_led_off_in_fullscreen

            media = self.config.get("media")
            raw_led = media.get("mouse_led_off_in_fullscreen") if isinstance(media, dict) else None
            player.set_mouse_led_off_in_fullscreen(sanitize_mouse_led_off_in_fullscreen(raw_led))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Carpetas de biblioteca (deciden el botón «mover» del reproductor).
        try:
            media = self.config.get("media")
            if not isinstance(media, dict):
                media = {}
            player.set_library_folders(
                movies_folder=str(media.get("movies_folder") or ""),
                series_folder=str(media.get("series_folder") or ""),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin botón mover
            logger.debug(
                "ui/ocio_player_bridge.py:_open_in_player carpetas fallo ignorado: %r", exc
            )
        # Salida de audio recordada (auriculares/monitor/sistema).
        try:
            from core.config import sanitize_audio_output

            media = self.config.get("media")
            raw_out = media.get("audio_output") if isinstance(media, dict) else None
            player.set_audio_output(sanitize_audio_output(raw_out))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Volumen recordado (media.volume).
        try:
            from core.config import sanitize_player_volume

            media = self.config.get("media")
            raw_vol = media.get("volume") if isinstance(media, dict) else None
            setter = getattr(player, "set_volume_percent", None)
            if callable(setter):
                setter(sanitize_player_volume(raw_vol))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Velocidad recordada (media.playback_rate): solo si esta
        # ESCRITA en disco (la config fusionada siempre trae el
        # default 1.0 y pisaria la migracion legacy de QSettings,
        # que el player resuelve emitiendo playback_rate_changed).
        try:
            from core.config import read_persisted_media_value, sanitize_playback_rate

            raw_rate = read_persisted_media_value("playback_rate")
            if raw_rate is not None:
                setter = getattr(player, "set_playback_rate", None)
                if callable(setter):
                    setter(sanitize_playback_rate(raw_rate))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Cuenta atrás del siguiente episodio (media.autoplay_countdown_seconds).
        try:
            from core.config import sanitize_autoplay_countdown

            media = self.config.get("media")
            raw_cd = media.get("autoplay_countdown_seconds") if isinstance(media, dict) else None
            setter = getattr(player, "set_autoplay_countdown", None)
            if callable(setter):
                setter(sanitize_autoplay_countdown(raw_cd))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Salto rápido (media.skip_interval_seconds).
        try:
            from core.config import sanitize_skip_interval

            media = self.config.get("media")
            raw_skip = media.get("skip_interval_seconds") if isinstance(media, dict) else None
            setter = getattr(player, "set_skip_interval_seconds", None)
            if callable(setter):
                setter(sanitize_skip_interval(raw_skip))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Inhibición de bloqueo/suspensión (media.idle_inhibit_mode).
        try:
            from core.config import sanitize_idle_inhibit_mode

            media = self.config.get("media")
            raw_idle = media.get("idle_inhibit_mode") if isinstance(media, dict) else None
            setter = getattr(player, "set_idle_inhibit_mode", None)
            if callable(setter):
                setter(sanitize_idle_inhibit_mode(raw_idle))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        # Idiomas preferidos de pistas (media.audio_language / subtitle_preference).
        try:
            from core.config import (
                sanitize_subtitle_preference,
                sanitize_track_language,
            )

            media = self.config.get("media")
            setter = getattr(player, "set_preferred_track_languages", None)
            if callable(setter):
                setter(
                    sanitize_track_language(
                        media.get("audio_language") if isinstance(media, dict) else None
                    ),
                    sanitize_subtitle_preference(
                        media.get("subtitle_preference") if isinstance(media, dict) else None
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        try:
            opened = bool(
                player.open_item(
                    item,
                    resume_ms=resume_ms,
                    next_item=next_item,
                    known_duration_ms=known_ms,
                    next_source=next_source,
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
            try:
                QMessageBox.warning(self._qwidget(), "Reproductor", f"No se pudo abrir el archivo: {exc}")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
            return True
        if not opened:
            # open_item ya emitió error_message (diálogo único): no fallback.
            return True
        # R1: reinicio consumido: la próxima vez este contenido ya puede
        # volver a reanudarse desde el progreso nuevo que genere.
        try:
            self._restart_paths.discard(str(item.get("path") or ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        self._player_item = dict(item)
        try:
            self.view_stack.setCurrentWidget(self.player_page)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        try:
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        try:
            refresh = getattr(self, "_refresh_music_queue_panel", None)
            if callable(refresh):
                refresh()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_open_in_player fallo ignorado: %r", exc)
        return True

    def _on_player_save(self, payload: dict[str, Any]) -> None:
        """Persiste el progreso notificado por el reproductor (con throttling).

        Nunca corrompe el historial: cualquier fallo se ignora y se
        conserva el contenido anterior de ``media_history.json``.
        H5: el guardado persiste siempre, pero la reconstrucción visual
        de Últimos vistos se limita en el tiempo (al volver se refresca).
        """
        try:
            self._queue_mark_watched(
                path=str(payload.get("path") or ""),
                title=str(payload.get("title") or ""),
                kind=str(payload.get("kind") or "movie"),
                progress_ms=payload.get("progress_ms", 0),
                duration_ms=payload.get("duration_ms"),
                year=payload.get("year"),
                subtitle=payload.get("subtitle"),
                restart=bool(payload.get("restart")),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_save fallo ignorado: %r", exc)
            return
        now = time.monotonic()
        last = getattr(self, "_history_ui_last_ms", None)
        try:
            if last is not None and (now - float(last)) < 30.0:
                return  # solo persistido; la vista ya está al día o al volver
        except (TypeError, ValueError):
            pass
        self._history_ui_last_ms = now
        # Modo cine: mientras el reproductor está en pantalla NO se
        # reconstruye el historial (caro: relee el archivo, reindexa la
        # biblioteca y recrea hasta 200 tarjetas en el hilo GUI; el
        # vídeo tropezaba con el audio perfecto). El progreso ya quedó
        # persistido arriba; al volver, _hide_player recarga todo.
        try:
            _stack = getattr(self, "view_stack", None)
            _page = getattr(self, "player_page", None)
            if (
                _stack is not None
                and _page is not None
                and _stack.currentWidget() is _page
                and getattr(self, "_player_item", None) is not None
            ):
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_save fallo ignorado: %r", exc)
        try:
            self._load_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_save fallo ignorado: %r", exc)
        try:
            if self._active_series_dialog is not None:
                self._active_series_dialog.refresh_watched(self._watched_paths())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_save fallo ignorado: %r", exc)

    def _on_player_stopped(self, item: dict[str, Any]) -> None:
        """Detener expreso (H6): la próxima vez ese contenido reinicia."""
        try:
            path = str(item.get("path") or "")
            if path:
                self._restart_paths.add(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_stopped fallo ignorado: %r", exc)

    def _on_player_error(self, message: str) -> None:
        try:
            QMessageBox.warning(self._qwidget(), "Reproductor", str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_error fallo ignorado: %r", exc)
        try:
            self._hide_player()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_error fallo ignorado: %r", exc)

    def _on_player_next(self, next_item: dict[str, Any]) -> None:
        """El usuario pulsa «Reproducir siguiente»: decisión manual explícita."""
        try:
            nxt = dict(next_item) if isinstance(next_item, dict) else {}
            if getattr(self, "_music_queue_active", False) and (
                str(nxt.get("kind") or "") == "music" or not nxt
            ):
                # Música: siguiente del orden VIVO de la cola
                # (shuffle/repeat/salta borradas), mismo camino que el
                # transporte de la mini-barra. Antes se reproducía el
                # precomputado al abrir el tema (y se resincronizaba
                # pos a él), así que con shuffle activado a mitad de
                # canción la tecla multimedia y el transporte
                # discrepaban. Sin siguiente vivo, _advance desactiva
                # la cola (el player ya paró antes de emitir).
                self._advance_music_queue()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_next fallo ignorado: %r", exc)
        self._play_item(dict(next_item))

    def _on_player_volume(self, value: int) -> None:
        """El usuario cambió el volumen: persistir ``media.volume``.

        Con debounce de 500 ms (el slider emite por cada paso al
        arrastrar). Nunca muestra diálogos ni toca la reproducción;
        ante fallo de escritura conserva el comportamiento en memoria.
        """
        try:
            from core.config import sanitize_player_volume

            percent = sanitize_player_volume(value)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_volume fallo ignorado: %r", exc)
            return
        self._player_volume_pending = percent
        timer = getattr(self, "_player_volume_timer", None)
        if timer is not None:
            try:
                timer.start()
                return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_on_player_volume fallo ignorado: %r", exc)
        self._save_player_volume_pending()

    def _save_player_volume_pending(self) -> None:
        pending = getattr(self, "_player_volume_pending", None)
        if pending is None:
            return
        self._player_volume_pending = None
        try:
            fresh, _res = update_media_preferences(volume=int(pending))
            self._notify_config_fresh(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/ocio_player_bridge.py:_save_player_volume_pending fallo ignorado: %r", exc
            )

    def _on_player_playback_rate(self, rate: float) -> None:
        """El usuario cicló la velocidad: persistir en ``media.playback_rate``.

        Sustituye a QSettings (donde vivia la tasa); la lectura legacy
        queda como fallback de migracion en el propio player.
        """
        try:
            fresh, _res = update_media_preferences(playback_rate=rate)
            self.config = fresh
            self._notify_config_fresh(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/ocio_player_bridge.py:_on_player_playback_rate fallo ignorado: %r", exc
            )

    def _on_player_audio_output(self, pref: str) -> None:
        """El usuario eligió salida de audio: persistir la preferencia.

        Nunca muestra diálogos ni toca la reproducción (el player ya
        conmutó en caliente). Ante fallo de escritura se conserva el
        comportamiento en memoria y se realinea al estado persistido.
        """
        try:
            fresh, _res = update_media_preferences(audio_output=pref)
            self._notify_config_fresh(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_on_player_audio_output fallo ignorado: %r", exc)

    def _on_external_file_dropped(self, path: str) -> None:
        """Slot de ``PlayerWidget.file_dropped``: reproduce el archivo."""
        try:
            self.play_external_file(str(path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/ocio_player_bridge.py:_on_external_file_dropped fallo ignorado: %r", exc
            )

    def play_external_file(self, path: str) -> bool:
        """Reproduce un archivo de vídeo/audio arrastrado desde el explorador.

        Construye el item mínimo (título limpio + año + detección de
        episodio / artista-título) y lo cede a :meth:`_play_item`, que ya
        gestiona el reproductor integrado, el historial y el cambio de vista.
        Devuelve ``True`` si se inició la reproducción. Nunca lanza.
        """
        try:
            from ui.player_helpers import build_dropped_item, is_supported_media_path
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:play_external_file fallo ignorado: %r", exc)
            build_dropped_item = None  # type: ignore[assignment]
            is_supported_media_path = None  # type: ignore[assignment]
        try:
            if not path:
                return False
            if callable(is_supported_media_path) and not is_supported_media_path(path):
                return False
            if not Path(path).is_file():
                return False
            item = (
                build_dropped_item(path)
                if callable(build_dropped_item)
                else {
                    "path": str(path),
                    "title": Path(path).stem,
                    "kind": "movie",
                }
            )
            self._play_item(dict(item))
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:play_external_file fallo ignorado: %r", exc)
            return False

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from ui.player_helpers import extract_dropped_video_path

            if extract_dropped_video_path(event.mimeData()) is not None:
                event.acceptProposedAction()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dragEnterEvent fallo ignorado: %r", exc)
        try:
            super().dragEnterEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dragEnterEvent fallo ignorado: %r", exc)
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:dragEnterEvent fallo ignorado: %r", exc)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from ui.player_helpers import extract_dropped_video_path

            if extract_dropped_video_path(event.mimeData()) is not None:
                event.acceptProposedAction()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dragMoveEvent fallo ignorado: %r", exc)
        try:
            super().dragMoveEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dragMoveEvent fallo ignorado: %r", exc)
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:dragMoveEvent fallo ignorado: %r", exc)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from ui.player_helpers import extract_dropped_video_path

            path = extract_dropped_video_path(event.mimeData())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dropEvent fallo ignorado: %r", exc)
            path = None
        if not path:
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:dropEvent fallo ignorado: %r", exc)
            return
        try:
            event.acceptProposedAction()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dropEvent fallo ignorado: %r", exc)
        # Si el drop cayó sobre el reproductor, su propio dropEvent ya
        # emitió ``file_dropped`` y esto sería duplicado: OcioTab solo
        # reproduce aquí cuando el reproductor no lo gestionó (p. ej.
        # arrastrado a la biblioteca). Detectarlo es barato: si el
        # reproductor ya tiene ese path como item actual, no repetir.
        try:
            current = getattr(getattr(self, "_player_widget", None), "_item", None) or {}
            if str(current.get("path") or "") == str(path):
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dropEvent fallo ignorado: %r", exc)
        try:
            self.play_external_file(str(path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:dropEvent fallo ignorado: %r", exc)

    def save_player_progress(self) -> None:
        """Guardado pasivo del progreso (Fase 3: pestaña/minimizar).

        Persiste la posición actual sin detener la reproducción, sin
        destruir la sesión ni conmutar el ``VideoOutput``. Nunca lanza
        ni muestra diálogos.
        """
        try:
            player = getattr(self, "_player_widget", None)
            if player is None or getattr(player, "_item", None) is None:
                return
            save = getattr(player, "save_progress_now", None)
            if callable(save):
                save()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:save_player_progress fallo ignorado: %r", exc)

    def _hide_player(self) -> None:
        """Detiene, guarda y vuelve a la vista de biblioteca/historial."""
        # Volver/cerrar: la miniatura PiP no debe quedar flotando.
        try:
            _exit_pip = getattr(self, "exit_pip", None)
            if callable(_exit_pip):
                _exit_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_hide_player PiP fallo ignorado: %r", exc)
        player = getattr(self, "_player_widget", None)
        if player is not None:
            try:
                player.stop_and_save()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_player_bridge.py:_hide_player fallo ignorado: %r", exc)
        self._player_item = None
        try:
            self.view_stack.setCurrentWidget(self.library_page)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_hide_player fallo ignorado: %r", exc)
        try:
            self._load_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_hide_player fallo ignorado: %r", exc)
        try:
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_hide_player fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Control musical para la mini-barra global / transporte Now Playing.
    # Toda la API es defensiva (nunca lanza) y delega en PlayerWidget
    # (único dueño del QMediaPlayer) o en la cola de OcioTab.
    # ------------------------------------------------------------------
    # -- Scrobbling (ListenBrainz) ----------------------------------
    # Todo defensivo y sin red en el hilo GUI: el Scrobbler encola y
    # su worker envía. Sin store/token, no-op silencioso.

    def _get_scrobbler(self) -> Any:
        scrobbler = getattr(self, "_scrobbler", None)
        if scrobbler is not None:
            return scrobbler
        store = getattr(self, "_scrobble_store", None)
        if store is None:
            return None
        try:
            from core.scrobbler import Scrobbler

            scrobbler = Scrobbler(store)
            self._scrobbler = scrobbler
            return scrobbler
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin scrobbling
            logger.debug("ui/ocio_player_bridge.py:_get_scrobbler fallo ignorado: %r", exc)
            return None

    def _scrobble_begin(self, item: dict[str, Any]) -> None:
        """Inicio de escucha: estado para el umbral + now-playing."""
        try:
            import time as _time

            self._scrobble_state = {
                "path": str(item.get("path") or ""),
                "item": dict(item),
                "started_at": _time.time(),
                "done": False,
                "last_pos_ms": 0,
            }
            scrobbler = self._get_scrobbler()
            if scrobbler is not None:
                scrobbler.submit_now_playing(item)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_scrobble_begin fallo ignorado: %r", exc)

    def _scrobble_check_state(self, payload: Any) -> None:
        """Umbral clásico (50 % o 240 s, pista >= 30 s) desde la foto."""
        try:
            state = getattr(self, "_scrobble_state", None)
            if not isinstance(state, dict) or not isinstance(payload, dict):
                return
            if str(payload.get("kind") or "") != "music":
                return
            try:
                pos_ms = int(payload.get("position_ms") or 0)
                dur_ms = int(payload.get("duration_ms") or 0)
            except (TypeError, ValueError):
                return
            last_pos = int(state.get("last_pos_ms") or 0)
            state["last_pos_ms"] = pos_ms
            if dur_ms < 30000:
                return
            import time as _time

            threshold = min(dur_ms // 2, 240000)
            # Reinicio (repeat-one/bucle o seek atrás fuerte): la
            # escucha vuelve a contar desde aquí.
            if state.get("done") and pos_ms < last_pos - 5000 and pos_ms < threshold:
                state["done"] = False
                state["started_at"] = _time.time() - (pos_ms / 1000.0)
            if state.get("done"):
                return
            from core.scrobbler import should_scrobble

            if should_scrobble(pos_ms, dur_ms):
                state["done"] = True
                scrobbler = self._get_scrobbler()
                if scrobbler is not None:
                    scrobbler.submit_scrobble(
                        state["item"], float(state.get("started_at") or _time.time())
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_scrobble_check_state fallo ignorado: %r", exc)

    def _scrobble_maybe_finish(self, item: dict[str, Any]) -> None:
        """EOF natural: escuchar hasta el final también cuenta."""
        try:
            state = getattr(self, "_scrobble_state", None)
            if not isinstance(state, dict) or state.get("done"):
                return
            if str(state.get("path") or "") != str(item.get("path") or ""):
                return
            dur_ms = item.get("duration_ms")
            if not isinstance(dur_ms, int) or isinstance(dur_ms, bool) or dur_ms < 30000:
                return
            import time as _time

            state["done"] = True
            scrobbler = self._get_scrobbler()
            if scrobbler is not None:
                scrobbler.submit_scrobble(
                    state["item"], float(state.get("started_at") or _time.time())
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_scrobble_maybe_finish fallo ignorado: %r", exc)

    def _on_player_playback_state(self, _payload: Any = None) -> None:
        try:
            self._scrobble_check_state(_payload)
            push = getattr(self, "_music_push_state", None)
            if callable(push):
                # Reutilizar la foto ya construida por el emisor en
                # vez de fotografiar otra vez el mismo player (el
                # tick de posición corre a 10 Hz en modo audio).
                try:
                    push(_payload)
                except TypeError:
                    push()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/ocio_player_bridge.py:_on_player_playback_state fallo ignorado: %r", exc
            )

    def pause_video_and_save(self) -> None:
        """Al salir de Ocio con un vídeo sonando: pausa + guarda.

        La música no se toca (sigue sonando con la mini-barra
        global); un vídeo pausado solo guarda el progreso. Nunca
        lanza ni muestra diálogos.
        """
        try:
            player = getattr(self, "_player_widget", None)
            if player is None:
                return
            item = getattr(player, "_item", None) or getattr(self, "_player_item", None)
            if not isinstance(item, dict) or not item:
                return
            if str(item.get("kind") or "") == "music":
                return
            snap: dict[str, Any] = {}
            getter = getattr(player, "playback_snapshot", None)
            if callable(getter):
                try:
                    data = getter()
                    if isinstance(data, dict):
                        snap = data
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug(
                        "ui/ocio_player_bridge.py:pause_video_and_save snapshot fallo ignorado: %r",
                        exc,
                    )
            if snap.get("playing"):
                # Ojo: toggle con el vídeo ya pausado reanudaría.
                toggle = getattr(player, "toggle_play", None)
                if callable(toggle):
                    toggle()
            save = getattr(player, "save_progress_now", None)
            if callable(save):
                save()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:pause_video_and_save fallo ignorado: %r", exc)

    def _expand_player(self) -> None:
        """Vuelve a la página del reproductor (desde la mini-barra)."""
        try:
            if getattr(self, "_player_widget", None) is None:
                return
            self.view_stack.setCurrentWidget(self.player_page)
            push = getattr(self, "_music_push_state", None)
            if callable(push):
                push()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_expand_player fallo ignorado: %r", exc)

    def music_toggle_play(self) -> None:
        try:
            player = getattr(self, "_player_widget", None)
            toggle = getattr(player, "toggle_play", None)
            if callable(toggle):
                toggle()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_toggle_play fallo ignorado: %r", exc)

    def music_next_track(self) -> None:
        try:
            advance = getattr(self, "_advance_music_queue", None)
            if callable(advance):
                advance()
                return
            player = getattr(self, "_player_widget", None)
            nxt = getattr(player, "_next_item", None)
            if isinstance(nxt, dict) and nxt:
                self._on_player_next(dict(nxt))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_next_track fallo ignorado: %r", exc)

    def music_prev_track(self) -> None:
        try:
            prev = getattr(self, "_on_music_prev_requested", None)
            if callable(prev):
                prev()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_prev_track fallo ignorado: %r", exc)

    def music_seek(self, position_ms: int) -> None:
        """Seek durante arrastre (throttled por el reproductor)."""
        try:
            player = getattr(self, "_player_widget", None)
            seek = getattr(player, "request_seek", None)
            if callable(seek):
                seek(int(position_ms), origin="slider")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_seek fallo ignorado: %r", exc)

    def music_seek_final(self, position_ms: int) -> None:
        """Seek al soltar el slider (envía siempre el destino)."""
        try:
            player = getattr(self, "_player_widget", None)
            seek = getattr(player, "request_seek", None)
            if callable(seek):
                seek(int(position_ms), origin="release")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_seek_final fallo ignorado: %r", exc)

    def music_set_volume(self, value: int) -> None:
        try:
            player = getattr(self, "_player_widget", None)
            if player is None:
                return
            percent = max(0, min(200, int(value)))
            # Fijar el slider SIN emitir y aplicar por el handler: el
            # setValue a pelo disparaba valueChanged → _on_volume_
            # changed → persistencia + push → set_state de la mini →
            # volume_requested de vuelta (eco convergente pero triple
            # trabajo por arrastre). Mismo estado final, un solo camino.
            slider = getattr(player, "volume_slider", None)
            if slider is not None:
                try:
                    blocked = slider.blockSignals(True)
                    try:
                        slider.setValue(percent)
                    finally:
                        slider.blockSignals(blocked)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_player_bridge.py:music_set_volume slider fallo ignorado: %r", exc
                    )
            handler = getattr(player, "_on_volume_changed", None)
            if callable(handler):
                handler(percent)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_set_volume fallo ignorado: %r", exc)

    def music_toggle_mute(self) -> None:
        try:
            player = getattr(self, "_player_widget", None)
            toggle = getattr(player, "toggle_mute", None)
            if callable(toggle):
                toggle()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_toggle_mute fallo ignorado: %r", exc)

    def music_set_shuffle(self, enabled: bool) -> None:
        try:
            setter = getattr(self, "_music_set_shuffle", None)
            if callable(setter):
                setter(bool(enabled))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_set_shuffle fallo ignorado: %r", exc)

    def music_cycle_repeat(self) -> None:
        try:
            cycler = getattr(self, "_music_cycle_repeat", None)
            if callable(cycler):
                cycler()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_cycle_repeat fallo ignorado: %r", exc)

    def _music_shortcut(self, action: str) -> None:
        """Atajos Ctrl+Alt+… de Ocio: solo con música en curso."""
        try:
            player = getattr(self, "_player_widget", None)
            item = getattr(player, "_item", None) or getattr(self, "_player_item", None) or {}
            if str(item.get("kind") or "") != KIND_TRACK:
                return
            act = str(action or "")
            if act == "toggle":
                self.music_toggle_play()
            elif act == "next":
                self.music_next_track()
            elif act == "prev":
                self.music_prev_track()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:_music_shortcut fallo ignorado: %r", exc)

    def music_stop(self) -> None:
        """Detiene (✕ de la mini-barra): guarda, cierra y oculta la barra."""
        try:
            # Invariante en el estado (controller): sin escrituras a pelo.
            ctrl_fn = getattr(self, "_music_ctrl", None)
            if callable(ctrl_fn):
                ctrl_fn().stop_queue()
            else:
                self._mq().deactivate()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_stop fallo ignorado: %r", exc)
        try:
            self._hide_player()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_player_bridge.py:music_stop fallo ignorado: %r", exc)

    def _on_next_requested(self, next_item: dict[str, Any]) -> None:
        """Abre el siguiente episodio en el reproductor integrado.

        Usa el mismo flujo que «Reproducir»: con Qt Multimedia disponible
        se abre dentro de DevHub y se registra el progreso como cualquier
        reproducción normal; sin Multimedia conserva el fallback externo.
        """
        path = str(next_item.get("path") or "")
        if not path or not Path(path).is_file():
            QMessageBox.information(
                self._qwidget(),
                "Siguiente episodio",
                "El archivo del siguiente episodio ya no está disponible.",
            )
            self._load_history()
            return
        self._play_item(dict(next_item))
