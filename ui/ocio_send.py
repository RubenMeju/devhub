"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

from ui.ocio_host import OcioHostAttrs

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QMessageBox,
)

from core.library_move import list_existing_series
from ui.move_library_dialog import MoveLibraryDialog
from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    _CopyDownloadThread,
    _CopySeriesThread,
    _MoveLibraryThread,
)


import logging

logger = logging.getLogger("ui.ocio_tab")


class OcioSendMixin(OcioHostAttrs):
    def _on_send_download(self, item: dict[str, Any], kind: str) -> None:
        """Copiar un archivo de Descargadas a Películas/Series (hilo + re-escaneo).

        ``kind``: ``"movies"`` o ``"series"``. El original se conserva
        (copia, no movimiento); ante colisión se renombra ``(1)``.
        """
        try:
            src = str((item or {}).get("path") or "")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download fallo ignorado: %r", exc)
            src = ""
        if not src or not Path(src).is_file():
            try:
                QMessageBox.information(
                    self._qwidget(), "Enviar", "El archivo ya no existe o no es accesible."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_download fallo ignorado: %r", exc)
            return
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        dest = str(
            media_config.get("movies_folder" if kind == "movies" else "series_folder", "") or ""
        )
        if not dest:
            try:
                reply = QMessageBox.question(
                    self._qwidget(),
                    "Enviar",
                    "No hay carpeta de "
                    f"{'películas' if kind == 'movies' else 'series'} configurada. "
                    "¿Abrir Ajustes para elegirla?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_download fallo ignorado: %r", exc)
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._open_settings()
            return
        if self._send_busy():
            return
        try:
            self._set_scan_spinning(True, tip="Copiando archivo…")
            self.scan_label.setText("Copiando archivo…")
        except RuntimeError:
            pass
        label = "películas" if kind == "movies" else "series"
        worker = _CopyDownloadThread(src, dest, parent=self._qwidget())
        if not self._track_worker(worker):
            try:
                worker.setParent(None)
                worker.deleteLater()
                self._set_scan_spinning(False)
            except RuntimeError:
                pass
            return
        self._copy_thread = worker
        try:
            worker.done.connect(
                lambda final, _label=label: self._on_send_download_done(final, _label)
            )
            worker.failed.connect(self._on_send_download_failed)
            worker.finished.connect(worker.deleteLater)
        except RuntimeError:
            self._copy_thread = None
            try:
                worker.setParent(None)
                worker.deleteLater()
            except RuntimeError:
                pass
            return
        try:
            worker.start()
        except RuntimeError:
            self._copy_thread = None
            try:
                self._set_scan_spinning(False)
            except RuntimeError:
                pass

    def _on_send_download_done(self, final: str, label: str) -> None:
        self._copy_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            name = Path(final).name
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_done fallo ignorado: %r", exc)
            name = str(final)
        try:
            QMessageBox.information(self._qwidget(), "Enviar", f"Copiado a {label}: {name}")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_done fallo ignorado: %r", exc)
        # Re-escanear la biblioteca para que aparezca en su sitio.
        try:
            self._start_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_done fallo ignorado: %r", exc)
            try:
                self._refresh_home()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_download_done fallo ignorado: %r", exc)

    def _on_send_download_failed(self, message: str) -> None:
        self._copy_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            QMessageBox.warning(self._qwidget(), "Enviar", str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_failed fallo ignorado: %r", exc)
        try:
            self._refresh_home()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_failed fallo ignorado: %r", exc)

    def _send_busy(self) -> bool:
        """True si ya hay una copia o movimiento en curso (avisa y evita duplicados)."""
        busy_workers = (
            ("_copy_thread", "Enviar", "Ya hay una copia en curso…"),
            ("_copy_series_thread", "Enviar", "Ya hay una copia en curso…"),
            ("_move_thread", "Mover", "Ya hay un movimiento en curso…"),
        )
        for attr, title, message in busy_workers:
            try:
                worker = getattr(self, attr, None)
                if worker is not None and worker.isRunning():
                    try:
                        QMessageBox.information(self._qwidget(), title, message)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/ocio_send.py:_send_busy fallo ignorado: %r", exc)
                    return True
            except RuntimeError:
                pass
        return False

    def _on_player_move_to_library(self) -> None:
        """Mueve el archivo en reproducción a la biblioteca (hilo + historial)."""
        player = getattr(self, "_player_widget", None)
        item = getattr(player, "_item", None) if player is not None else None
        if isinstance(item, dict):
            self._move_item_to_library(dict(item))

    def _on_detail_move_to_library(self, item: dict[str, Any]) -> None:
        """Mueve a la biblioteca un archivo local desde su ficha de detalle."""
        if isinstance(item, dict):
            self._move_item_to_library(dict(item))

    def _move_item_to_library(self, item: dict[str, Any]) -> None:
        """Elige destino (Películas/Series, serie y temporada) y mueve.

        Sirve tanto para el archivo en reproducción como para una ficha
        local (p. ej. «Continuar viendo»). A diferencia de «Enviar»
        (copia desde Descargadas), aquí el archivo sale de su carpeta:
        tras el movimiento se migra el registro de historial a la ruta
        nueva conservando el progreso, se reapunta el reproductor si
        reproduce ese archivo y se reescanea la biblioteca. Nunca lanza.
        """
        try:
            player = getattr(self, "_player_widget", None)
            if not isinstance(item, dict):
                return
            src = str(item.get("path") or "")
            if not src or not Path(src).is_file():
                QMessageBox.information(self._qwidget(), "Mover", "El archivo ya no existe o no es accesible.")
                return
            media_config = self.config.get("media", {})
            if not isinstance(media_config, dict):
                media_config = {}
            movies_folder = str(media_config.get("movies_folder") or "")
            series_folder = str(media_config.get("series_folder") or "")
            if not movies_folder and not series_folder:
                reply = QMessageBox.question(
                    self._qwidget(),
                    "Mover",
                    "No hay carpeta de Películas ni de Series configurada. "
                    "¿Abrir Ajustes para elegirla?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if reply == QMessageBox.StandardButton.Yes:
                    self._open_settings()
                return
            if self._send_busy():
                return
            dlg = MoveLibraryDialog(
                src,
                item=item,
                movies_folder=movies_folder,
                series_folder=series_folder,
                existing_series=list_existing_series(series_folder),
                parent=self._qwidget(),
            )
            try:
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    return
                chosen = dict(dlg.selected_data())
            finally:
                try:
                    dlg.deleteLater()
                except RuntimeError:
                    pass
            dest = str(chosen.get("dest_dir") or "")
            if not dest:
                return
            try:
                if Path(src).resolve().parent == Path(dest).expanduser().resolve():
                    QMessageBox.information(
                        self._qwidget(),
                        "Mover",
                        "El archivo ya está en esa carpeta de la biblioteca.",
                    )
                    return
            except OSError as exc:
                logger.debug(
                    "ui/ocio_send.py:_on_player_move_to_library comparacion fallo ignorado: %r", exc
                )
            # Foto del progreso ANTES de mover (historial de la ruta vieja).
            active_player = (
                player is not None
                and isinstance(getattr(player, "_item", None), dict)
                and str(getattr(player, "_item", {}).get("path") or "") == src
            )
            if active_player:
                try:
                    save_now = getattr(player, "save_progress_now", None)
                    if callable(save_now):
                        save_now()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: se sigue sin foto
                    logger.debug(
                        "ui/ocio_send.py:_move_item_to_library guardado fallo ignorado: %r", exc
                    )
            try:
                self._flush_pending_saves()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin flush
                logger.debug("ui/ocio_send.py:_move_item_to_library flush fallo ignorado: %r", exc)
            prev = None
            try:
                prev = self._history_record_for(src)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin foto previa
                logger.debug(
                    "ui/ocio_send.py:_move_item_to_library historial fallo ignorado: %r", exc
                )
            worker = _MoveLibraryThread(src, dest, parent=self._qwidget())
            if not self._track_worker(worker):
                try:
                    worker.setParent(None)
                    worker.deleteLater()
                except RuntimeError:
                    pass
                return
            self._move_thread = worker
            self._move_src_path = src
            self._move_prev_record = prev
            self._move_item_snapshot = dict(item)
            self._move_meta = dict(chosen)
            try:
                worker.done.connect(lambda final: self._on_player_move_done(str(final)))
                worker.failed.connect(self._on_player_move_failed)
                worker.finished.connect(worker.deleteLater)
            except RuntimeError:
                self._move_thread = None
                try:
                    worker.setParent(None)
                    worker.deleteLater()
                except RuntimeError:
                    pass
                return
            try:
                self._set_scan_spinning(True, tip="Moviendo archivo…")
                self.scan_label.setText("Moviendo archivo…")
            except RuntimeError:
                pass
            try:
                worker.start()
            except RuntimeError:
                self._move_thread = None
                try:
                    self._set_scan_spinning(False)
                except RuntimeError:
                    pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el botón no rompe
            logger.debug("ui/ocio_send.py:_on_player_move_to_library fallo ignorado: %r", exc)

    def _on_player_move_done(self, final: str) -> None:
        """Movimiento terminado: migra historial, reapunta y reescanea."""
        self._move_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        old_src = str(getattr(self, "_move_src_path", "") or "")
        prev = getattr(self, "_move_prev_record", None)
        if not isinstance(prev, dict):
            prev = {}
        snap = getattr(self, "_move_item_snapshot", None)
        if not isinstance(snap, dict):
            snap = {}
        meta = getattr(self, "_move_meta", None)
        if not isinstance(meta, dict):
            meta = {}
        category = str(meta.get("category") or "")
        try:
            if old_src and str(final) != old_src:
                try:
                    self._media_manager.delete_history_entry(old_src)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: se sigue
                    logger.debug(
                        "ui/ocio_send.py:_on_player_move_done borrar historial fallo ignorado: %r",
                        exc,
                    )
                try:
                    new_kind = "movie"
                    new_title = ""
                    new_subtitle: str | None = None
                    if category == "series":
                        new_kind = "series"
                        new_title = str(
                            meta.get("show")
                            or meta.get("title")
                            or snap.get("title")
                            or prev.get("title")
                            or ""
                        )
                        new_subtitle = str(meta.get("episode_label") or "")
                    else:
                        new_title = str(
                            meta.get("movie_title")
                            or meta.get("title")
                            or snap.get("title")
                            or prev.get("title")
                            or ""
                        )
                        new_subtitle = (
                            str(prev.get("subtitle") or snap.get("subtitle") or "") or None
                        )
                    self._queue_mark_watched(
                        path=str(final),
                        title=new_title,
                        kind=new_kind,
                        progress_ms=prev.get("progress_ms", 0),
                        duration_ms=prev.get("duration_ms"),
                        year=snap.get("year") or prev.get("year") or meta.get("year"),
                        subtitle=new_subtitle,
                    )
                    self._flush_pending_saves()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: se sigue
                    logger.debug(
                        "ui/ocio_send.py:_on_player_move_done historial fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: se sigue
            logger.debug("ui/ocio_send.py:_on_player_move_done fallo ignorado: %r", exc)
        try:
            player = getattr(self, "_player_widget", None)
            live_item = getattr(player, "_item", None)
            active_player = bool(
                old_src
                and isinstance(live_item, dict)
                and str(live_item.get("path") or "") == old_src
            )
            retarget = getattr(player, "retarget_item_path", None)
            if callable(retarget) and active_player:
                retarget(str(final), meta)
            stored = getattr(self, "_player_item", None)
            if (
                active_player
                and isinstance(live_item, dict)
                and isinstance(stored, dict)
                and str(stored.get("path") or "") == old_src
            ):
                self._player_item = dict(live_item)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: se sigue
            logger.debug("ui/ocio_send.py:_on_player_move_done retarget fallo ignorado: %r", exc)
        try:
            QMessageBox.information(
                self._qwidget(), "Mover", f"Movido a la biblioteca: {Path(str(final)).name}"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
            logger.debug("ui/ocio_send.py:_on_player_move_done aviso fallo ignorado: %r", exc)
        try:
            self._load_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: se sigue
            logger.debug(
                "ui/ocio_send.py:_on_player_move_done historial UI fallo ignorado: %r", exc
            )
        try:
            self._start_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: refresco mínimo
            logger.debug("ui/ocio_send.py:_on_player_move_done escaneo fallo ignorado: %r", exc)
            try:
                self._refresh_home()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
                logger.debug(
                    "ui/ocio_send.py:_on_player_move_done refresco fallo ignorado: %r", exc
                )

    def _on_player_move_failed(self, message: str) -> None:
        """Movimiento fallido: el archivo y el historial quedan intactos."""
        self._move_thread = None
        self._move_meta = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            QMessageBox.warning(self._qwidget(), "Mover", str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
            logger.debug("ui/ocio_send.py:_on_player_move_failed fallo ignorado: %r", exc)

    def _on_send_show(self, show: dict[str, Any]) -> None:
        """Enviar serie completa de Descargadas a la carpeta de series.

        Crea ``<series>/<Serie>/T1, T2…`` y copia cada episodio (hilo).
        Al terminar re-escanea y pregunta si borrar los originales.
        """
        try:
            show = dict(show or {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show fallo ignorado: %r", exc)
            show = {}
        try:
            seasons = show.get("seasons") or {}
            episodes = [
                ep
                for eps in seasons.values()
                if isinstance(eps, list)
                for ep in eps
                if isinstance(ep, dict) and ep.get("path")
            ]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show fallo ignorado: %r", exc)
            episodes = []
        if not episodes:
            try:
                QMessageBox.information(self._qwidget(), "Enviar serie", "No hay episodios para enviar.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_show fallo ignorado: %r", exc)
            return
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        dest = str(media_config.get("series_folder") or "")
        if not dest:
            try:
                reply = QMessageBox.question(
                    self._qwidget(),
                    "Enviar serie",
                    "No hay carpeta de series configurada. ¿Abrir Ajustes para elegirla?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_show fallo ignorado: %r", exc)
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._open_settings()
            return
        if self._send_busy():
            return
        try:
            self._set_scan_spinning(True, tip="Copiando serie…")
            self.scan_label.setText("Copiando serie…")
        except RuntimeError:
            pass
        title = str(show.get("title") or "Serie")
        worker = _CopySeriesThread(title, episodes, dest, parent=self._qwidget())
        if not self._track_worker(worker):
            try:
                worker.setParent(None)
                worker.deleteLater()
                self._set_scan_spinning(False)
            except RuntimeError:
                pass
            return
        self._copy_series_thread = worker
        try:
            worker.progress.connect(self._on_send_show_progress)
            worker.done.connect(self._on_send_show_done)
            worker.failed.connect(self._on_send_show_failed)
            worker.finished.connect(worker.deleteLater)
        except RuntimeError:
            self._copy_series_thread = None
            try:
                worker.setParent(None)
                worker.deleteLater()
            except RuntimeError:
                pass
            return
        try:
            worker.start()
        except RuntimeError:
            self._copy_series_thread = None
            try:
                self._set_scan_spinning(False)
            except RuntimeError:
                pass

    def _on_send_show_progress(self, index: int, total: int, name: str) -> None:
        try:
            short = f"{name[:40]}{'…' if len(name) > 40 else ''}"
            self.scan_label.setText(f"Copiando serie {index}/{total} · {short}")
        except RuntimeError:
            pass

    def _on_send_show_failed(self, message: str) -> None:
        self._copy_series_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            QMessageBox.warning(self._qwidget(), "Enviar serie", str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show_failed fallo ignorado: %r", exc)
        try:
            self._refresh_home()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show_failed fallo ignorado: %r", exc)

    def _on_send_show_done(self, payload: object) -> None:
        self._copy_series_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            data = dict(payload or {})  # type: ignore[call-overload]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show_done fallo ignorado: %r", exc)
            data = {}
        copied = [
            tuple(p)
            for p in (data.get("copied") or [])
            if isinstance(p, (list, tuple)) and len(p) == 2
        ]
        errors = list(data.get("errors") or [])
        dest_show = str(data.get("dest_show_dir") or "")
        title = str(data.get("show_title") or "Serie")
        if data.get("cancelled"):
            try:
                QMessageBox.information(self._qwidget(), "Enviar serie", "Copia cancelada.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_show_done fallo ignorado: %r", exc)
        # Re-escanear para que la serie aparezca en Series y salga de Descargadas.
        try:
            self._start_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show_done fallo ignorado: %r", exc)
            try:
                self._refresh_home()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_show_done fallo ignorado: %r", exc)
        if not copied:
            return
        self._ask_delete_sources(title, dest_show, copied, errors)

    def _ask_delete_sources(
        self,
        title: str,
        dest_show: str,
        copied: list[tuple[str, str]],
        errors: list[str],
    ) -> None:
        """Pregunta qué hacer con los originales tras copiar la serie.

        Solo se borra lo ya copiado y solo dentro de las carpetas de
        descarga configuradas. Por defecto se conserva todo.
        """
        try:
            from core.config import sanitize_download_folders

            media_config = self.config.get("media", {})
            if not isinstance(media_config, dict):
                media_config = {}
            roots = sanitize_download_folders(media_config.get("download_folders", []))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            roots = []
        detail = f"Serie copiada en:\n{dest_show}\n({len(copied)} episodios"
        if errors:
            detail += f", {len(errors)} con errores"
        detail += ").\n\n¿Qué hacer con los originales de Descargas?"
        try:
            box = QMessageBox(self._qwidget())
            box.setWindowTitle("Enviar serie")
            box.setText(detail)
            box.setIcon(QMessageBox.Icon.Question)
            btn_keep = box.addButton("Conservar originales", QMessageBox.ButtonRole.AcceptRole)
            btn_files = box.addButton(
                "Borrar vídeos copiados", QMessageBox.ButtonRole.DestructiveRole
            )
            btn_all = box.addButton(
                "Borrar vídeos y carpetas vacías", QMessageBox.ButtonRole.DestructiveRole
            )
            box.setDefaultButton(btn_keep)
            box.exec()
            clicked = box.clickedButton()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            return
        if clicked not in (btn_files, btn_all):
            return
        try:
            from core.downloads_service import delete_copied_sources

            report = delete_copied_sources(
                [src for src, _dst in copied],
                roots,
                remove_empty_parents=(clicked == btn_all),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            try:
                QMessageBox.warning(self._qwidget(), "Enviar serie", f"No se pudo borrar: {exc}.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            return
        deleted = list(report.get("deleted") or [])
        removed = list(report.get("removed_dirs") or [])
        report_errors = list(report.get("errors") or [])
        if report_errors and not deleted:
            try:
                QMessageBox.warning(
                    self._qwidget(),
                    "Enviar serie",
                    "No se pudo borrar:\n" + "\n".join(report_errors[:5]),
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            return
        summary = f"Eliminados {len(deleted)} vídeos"
        if removed:
            summary += f" y {len(removed)} carpetas"
        summary += " de Descargas."
        if report_errors:
            summary += "\n\nAvisos:\n" + "\n".join(report_errors[:5])
        try:
            QMessageBox.information(self._qwidget(), "Enviar serie", summary)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
        # Re-escanear para que Descargadas refleje el borrado.
        try:
            self._start_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            try:
                self._refresh_home()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
