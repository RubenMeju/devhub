"""Pestaña Mantenimiento de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.theme import TEXT_MUTED

import logging

logger = logging.getLogger("ui.settings_dialog")

class _StorageInfoThread(QThread):
    """Mide el almacenamiento en segundo plano (puede recorrer 100k ficheros)."""

    done = Signal(object)  # dict de collect_storage_info

    def __init__(self, config_dir: Any, data_dir: Any, parent: QWidget | None = None):
        super().__init__(parent)
        self._config_dir = config_dir
        self._data_dir = data_dir

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            from core import storage_info

            info = storage_info.collect_storage_info(
                self._config_dir, self._data_dir
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:run fallo ignorado: %r", exc)
            info = {}
        try:
            self.done.emit(info)
        except RuntimeError:
            pass


class MaintenanceTabMixin(SettingsHostAttrs):
    def _build_maintenance_tab(self) -> None:
        self._maintenance_tab = QWidget()
        layout = QVBoxLayout(self._maintenance_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Uso de almacenamiento y herramientas seguras. "
            "Las limpiezas solo tocan cachés regenerables o pósters "
            "huérfanos, siempre con listado previo y confirmación. "
            "La bóveda, el historial y las tareas nunca se borran aquí. "
            "Los archivos «.corrupt-*» se conservan como recuperación."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        self.storage_table = QTableWidget()
        self.storage_table.setColumnCount(2)
        self.storage_table.setHorizontalHeaderLabels(["Elemento", "Tamaño"])
        self.storage_table.verticalHeader().setVisible(False)
        self.storage_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.storage_table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.storage_table.setShowGrid(False)
        self.storage_table.setAlternatingRowColors(True)
        header = self.storage_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.storage_table.setColumnWidth(1, 110)
        self.storage_table.setAccessibleName("Uso de almacenamiento")
        layout.addWidget(self.storage_table, 1)

        self.storage_total_label = QLabel("Total: —")
        self.storage_total_label.setObjectName("muted")
        self.storage_total_label.setWordWrap(True)
        layout.addWidget(self.storage_total_label)

        self.corrupt_label = QLabel("")
        self.corrupt_label.setObjectName("muted")
        self.corrupt_label.setWordWrap(True)
        layout.addWidget(self.corrupt_label)

        self.maintenance_status = QLabel("")
        self.maintenance_status.setWordWrap(True)
        self.maintenance_status.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 12px;"
        )
        layout.addWidget(self.maintenance_status)

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(8)
        self.btn_storage_refresh = QPushButton("Actualizar")
        self.btn_storage_refresh.setToolTip("Vuelve a medir el almacenamiento")
        self.btn_storage_refresh.clicked.connect(self._refresh_storage)
        buttons_row.addWidget(self.btn_storage_refresh)
        self.btn_open_folder = QPushButton("Abrir carpeta")
        self.btn_open_folder.setToolTip("Abre la carpeta de datos en el explorador")
        self.btn_open_folder.clicked.connect(self._open_data_folder)
        buttons_row.addWidget(self.btn_open_folder)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        clean_row = QHBoxLayout()
        clean_row.setSpacing(8)
        self.btn_clean_cache = QPushButton("Limpiar caché TMDB…")
        self.btn_clean_cache.setToolTip(
            "Borra la caché de metadatos TMDB (se regenera al descargar portadas)"
        )
        self.btn_clean_cache.clicked.connect(self._clean_cache)
        clean_row.addWidget(self.btn_clean_cache)
        self.btn_clean_orphans = QPushButton("Limpiar pósters huérfanos…")
        self.btn_clean_orphans.setToolTip(
            "Borra pósters sin referencia (listado previo + confirmación)"
        )
        self.btn_clean_orphans.clicked.connect(self._clean_orphans)
        clean_row.addWidget(self.btn_clean_orphans)
        clean_row.addStretch(1)
        layout.addLayout(clean_row)

    def _refresh_storage(self) -> None:
        """Mide el almacenamiento y actualiza tabla + etiquetas."""
        data_dir = self._data_dir_resolved()
        config_dir = None
        try:
            from core.config import get_config_dir

            config_dir = get_config_dir()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_refresh_storage fallo ignorado: %r", exc)
        # En pruebas, la config vive junto a los datos sintéticos.
        if data_dir is not None and config_dir is None:
            config_dir = data_dir
        # La medición puede recorrer hasta 100k ficheros: en segundo
        # plano (antes bloqueaba el hilo GUI al abrir Ajustes/guardar).
        existing = getattr(self, "_storage_thread", None)
        try:
            if existing is not None and existing.isRunning():
                return
        except RuntimeError:
            pass
        thread = _StorageInfoThread(config_dir, data_dir, parent=self._qwidget())
        thread.done.connect(self._apply_storage_info)
        thread.finished.connect(self._on_storage_thread_finished)
        self._storage_thread = thread
        thread.start()

    def _on_storage_thread_finished(self) -> None:
        thread, self._storage_thread = self._storage_thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass

    def _apply_storage_info(self, info: Any) -> None:
        """Pinta la tabla/total medidos (hilo GUI)."""
        try:
            from core import storage_info
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_apply_storage_info fallo ignorado: %r", exc)
            return
        if not isinstance(info, dict):
            info = {}
        entries = info.get("entries") or []
        try:
            self.storage_table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                label = str(entry.get("label") or entry.get("key") or "—")
                size = entry.get("bytes")
                text = storage_info.format_bytes(size)
                if not entry.get("exists", False):
                    text = "—"
                name_item = QTableWidgetItem(label)
                name_item.setToolTip(str(entry.get("path") or ""))
                self.storage_table.setItem(row, 0, name_item)
                size_item = QTableWidgetItem(text)
                size_item.setTextAlignment(
                    __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignRight
                    | __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignVCenter
                )
                self.storage_table.setItem(row, 1, size_item)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_apply_storage_info fallo ignorado: %r", exc)
        try:
            total = info.get("total_bytes")
            if total is None:
                self.storage_total_label.setText("Total: No disponible")
            else:
                note = " (medición parcial)" if info.get("truncated") else ""
                self.storage_total_label.setText(
                    f"Total: {storage_info.format_bytes(total)}{note}"
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_apply_storage_info fallo ignorado: %r", exc)
        try:
            corrupt = info.get("corrupt_files") or []
            if corrupt:
                shown = ", ".join(corrupt[:5])
                more = f" (+{len(corrupt) - 5} más)" if len(corrupt) > 5 else ""
                self.corrupt_label.setText(
                    "Archivos de recuperación (.corrupt-*): "
                    f"{len(corrupt)} [{shown}{more}]. Se conservan, no se borran."
                )
            else:
                self.corrupt_label.setText(
                    "Archivos de recuperación (.corrupt-*): ninguno."
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_apply_storage_info fallo ignorado: %r", exc)

    def _open_data_folder(self) -> None:
        """Abre la carpeta de datos en el explorador (best-effort)."""
        folder = self._data_dir_resolved()
        if folder is None:
            return
        try:
            opened = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_open_data_folder fallo ignorado: %r", exc)
            opened = False
        if not opened:
            try:
                self.maintenance_status.setText(
                    f"No se pudo abrir la carpeta: {folder}"
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_maintenance.py:_open_data_folder fallo ignorado: %r", exc)

    def _clean_cache(self) -> None:
        """Limpia la caché TMDB con listado previo y confirmación."""
        try:
            from core import storage_info
            from core.config import MEDIA_TMDB_CACHE_FILE
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_cache fallo ignorado: %r", exc)
            return
        data_dir = self._data_dir_resolved()
        cache_file = (
            Path(data_dir) / "media_tmdb_cache.json"
            if data_dir is not None
            else MEDIA_TMDB_CACHE_FILE
        )
        size: int | None = None
        try:
            if cache_file.is_file() and not cache_file.is_symlink():
                size = cache_file.stat().st_size
        except OSError:
            size = None
        if size is None:
            try:
                self.maintenance_status.setText(
                    "No hay caché TMDB que limpiar."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_maintenance.py:_clean_cache fallo ignorado: %r", exc)
            return
        try:
            answer = QMessageBox.question(
                self._qwidget(),
                "Limpiar caché TMDB",
                "Se borrará:\n"
                f"· {cache_file.name} "
                f"({storage_info.format_bytes(size)})\n\n"
                "Se conserva: biblioteca, historial, pósters y bóveda.\n"
                "La caché se regenera al descargar portadas.\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_cache fallo ignorado: %r", exc)
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = storage_info.clean_tmdb_cache(cache_file)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_cache fallo ignorado: %r", exc)
            return
        try:
            if result.get("deleted"):
                self.maintenance_status.setText(
                    "Caché TMDB eliminada "
                    f"({storage_info.format_bytes(result.get('freed_bytes', 0))} "
                    "liberados). Se regenerará al descargar portadas."
                )
            else:
                self.maintenance_status.setText(
                    "No se pudo eliminar la caché TMDB."
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_cache fallo ignorado: %r", exc)
        self._refresh_storage()

    def _maintenance_referenced_names(self) -> set[str]:
        """Nombres de póster que deben conservarse (historial+biblio+caché)."""
        try:
            from core import storage_info
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_maintenance_referenced_names fallo ignorado: %r", exc)
            return set()
        data_dir = self._data_dir_resolved()
        history: list[dict] = []
        library_paths: list[str] = []
        cache: dict = {}
        ocio = self._ocio
        try:
            manager = getattr(ocio, "_media_manager", None)
            if manager is not None:
                history = list(manager.get_history(limit=5000) or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_maintenance_referenced_names fallo ignorado: %r", exc)
            history = []
        try:
            for grid_name in ("movies_grid", "series_grid"):
                grid = getattr(ocio, grid_name, None)
                items = getattr(grid, "_all_items", None) if grid else None
                for item in items or []:
                    path = (item or {}).get("path")
                    if isinstance(path, str) and path:
                        library_paths.append(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_maintenance_referenced_names fallo ignorado: %r", exc)
        try:
            cache_file = (
                Path(data_dir) / "media_tmdb_cache.json"
                if data_dir is not None
                else None
            )
            cache = storage_info.read_tmdb_cache_keys(cache_file)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_maintenance_referenced_names fallo ignorado: %r", exc)
            cache = {}
        try:
            return storage_info.referenced_poster_names(
                history, library_paths, cache
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_maintenance_referenced_names fallo ignorado: %r", exc)
            return set()

    def _clean_orphans(self) -> None:
        """Limpia pósters huérfanos con listado previo y confirmación."""
        try:
            from core import storage_info
            from core.config import MEDIA_POSTERS_DIR
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_orphans fallo ignorado: %r", exc)
            return
        data_dir = self._data_dir_resolved()
        poster_dir = (
            Path(data_dir) / "media_posters"
            if data_dir is not None
            else MEDIA_POSTERS_DIR
        )
        try:
            referenced = self._maintenance_referenced_names()
            orphans = storage_info.find_orphan_posters(poster_dir, referenced)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_orphans fallo ignorado: %r", exc)
            return
        if not orphans:
            try:
                self.maintenance_status.setText(
                    "Sin pósters huérfanos: todo póster está referenciado."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_maintenance.py:_clean_orphans fallo ignorado: %r", exc)
            return
        total = 0
        for candidate in orphans:
            try:
                total += candidate.stat().st_size
            except OSError:
                pass
        shown = "\n".join(f"· {p.name}" for p in orphans[:10])
        more = f"\n· …y {len(orphans) - 10} más" if len(orphans) > 10 else ""
        try:
            answer = QMessageBox.question(
                self._qwidget(),
                "Limpiar pósters huérfanos",
                f"Se borrarán {len(orphans)} pósters sin referencia "
                f"({storage_info.format_bytes(total)}):\n{shown}{more}\n\n"
                "Se conserva: pósters referenciados por la biblioteca, "
                "el historial o la caché; bóveda, historial y tareas; "
                "archivos «.corrupt-*» (nunca se tocan).\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_orphans fallo ignorado: %r", exc)
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = storage_info.clean_poster_files(orphans, poster_dir)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_orphans fallo ignorado: %r", exc)
            return
        try:
            self.maintenance_status.setText(
                f"Pósters eliminados: {len(result.get('deleted', []))} "
                f"({storage_info.format_bytes(result.get('freed_bytes', 0))} "
                "liberados)."
                + (
                    f" Rechazados por seguridad: "
                    f"{len(result.get('refused', []))}."
                    if result.get("refused")
                    else ""
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_maintenance.py:_clean_orphans fallo ignorado: %r", exc)
        self._refresh_storage()

    def _refresh_maintenance_from_config(self, cfg: dict[str, Any]) -> None:
        pass
