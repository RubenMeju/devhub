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
    QMessageBox,
)

from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    _CopyDownloadThread,
    _CopySeriesThread,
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
                    self, "Enviar", "El archivo ya no existe o no es accesible."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_on_send_download fallo ignorado: %r", exc)
            return
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        dest = str(media_config.get("movies_folder" if kind == "movies" else "series_folder", "") or "")
        if not dest:
            try:
                reply = QMessageBox.question(
                    self,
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
        if getattr(self, "_copy_thread", None) is not None:
            try:
                if self._copy_thread.isRunning():  # type: ignore[union-attr]
                    QMessageBox.information(self, "Enviar", "Ya hay una copia en curso…")
                    return
            except RuntimeError:
                pass
        try:
            self._set_scan_spinning(True, tip="Copiando archivo…")
            self.scan_label.setText("Copiando archivo…")
        except RuntimeError:
            pass
        label = "películas" if kind == "movies" else "series"
        worker = _CopyDownloadThread(src, dest, parent=self)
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
            QMessageBox.information(
                self, "Enviar", f"Copiado a {label}: {name}"
            )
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
            QMessageBox.warning(self, "Enviar", str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_failed fallo ignorado: %r", exc)
        try:
            self._refresh_home()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_download_failed fallo ignorado: %r", exc)

    def _send_busy(self) -> bool:
        """True si ya hay una copia en curso (avisa y evita duplicados)."""
        for attr in ("_copy_thread", "_copy_series_thread"):
            try:
                worker = getattr(self, attr, None)
                if worker is not None and worker.isRunning():
                    try:
                        QMessageBox.information(self, "Enviar", "Ya hay una copia en curso…")
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/ocio_send.py:_send_busy fallo ignorado: %r", exc)
                    return True
            except RuntimeError:
                pass
        return False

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
                ep for eps in seasons.values()
                if isinstance(eps, list) for ep in eps
                if isinstance(ep, dict) and ep.get("path")
            ]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_send.py:_on_send_show fallo ignorado: %r", exc)
            episodes = []
        if not episodes:
            try:
                QMessageBox.information(self, "Enviar serie", "No hay episodios para enviar.")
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
                    self,
                    "Enviar serie",
                    "No hay carpeta de series configurada. "
                    "¿Abrir Ajustes para elegirla?",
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
        worker = _CopySeriesThread(title, episodes, dest, parent=self)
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
            QMessageBox.warning(self, "Enviar serie", str(message))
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
        copied = [tuple(p) for p in (data.get("copied") or []) if isinstance(p, (list, tuple)) and len(p) == 2]
        errors = list(data.get("errors") or [])
        dest_show = str(data.get("dest_show_dir") or "")
        title = str(data.get("show_title") or "Serie")
        if data.get("cancelled"):
            try:
                QMessageBox.information(self, "Enviar serie", "Copia cancelada.")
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
            box = QMessageBox(self)
            box.setWindowTitle("Enviar serie")
            box.setText(detail)
            box.setIcon(QMessageBox.Icon.Question)
            btn_keep = box.addButton("Conservar originales", QMessageBox.ButtonRole.AcceptRole)
            btn_files = box.addButton("Borrar vídeos copiados", QMessageBox.ButtonRole.DestructiveRole)
            btn_all = box.addButton("Borrar vídeos y carpetas vacías", QMessageBox.ButtonRole.DestructiveRole)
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
                QMessageBox.warning(self, "Enviar serie", f"No se pudo borrar: {exc}.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_send.py:_ask_delete_sources fallo ignorado: %r", exc)
            return
        deleted = list(report.get("deleted") or [])
        removed = list(report.get("removed_dirs") or [])
        report_errors = list(report.get("errors") or [])
        if report_errors and not deleted:
            try:
                QMessageBox.warning(
                    self, "Enviar serie",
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
            QMessageBox.information(self, "Enviar serie", summary)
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
