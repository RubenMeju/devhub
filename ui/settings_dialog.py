"""Diálogo global de Ajustes de DevHub.

Punto único para la configuración que antes vivía dispersa en la cabecera
de Ocio (carpetas, escanear, portadas) y en la bandeja (autostart,
minimizar). Extensible: cada sección es un tab; para añadir opciones
futuras basta con agregar un nuevo tab o una fila al tab correspondiente.

No contiene lógica de negocio: delega en OcioTab para escanear/descargar
y en ``core.config`` / ``core.autostart`` para persistir. Nunca lee la
clave TMDB (fuente única: TmdbKeyStore en Bóveda/Ocio).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.theme import TEXT_MUTED


class SettingsDialog(QDialog):
    """Ajustes globales con tabs Multimedia / General."""

    def __init__(
        self,
        parent: QWidget | None = None,
        config: dict[str, Any] | None = None,
        ocio_tab: Any | None = None,
        on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Ajustes")
        self.setMinimumWidth(520)
        self.setMinimumHeight(420)
        self._ocio = ocio_tab
        self._on_config_fresh = on_config_fresh
        self._config: dict[str, Any] = config if isinstance(config, dict) else {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)

        self._build_media_tab()
        self._build_general_tab()
        self.tabs.addTab(self._media_tab, "Multimedia")
        self.tabs.addTab(self._general_tab, "General")

        self._refresh_from_config(self._config)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Cerrar")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------
    # Tab Multimedia
    # ------------------------------------------------------------------
    def _build_media_tab(self) -> None:
        self._media_tab = QWidget()
        layout = QVBoxLayout(self._media_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Carpetas de la biblioteca y acciones de mantenimiento. "
            "Una vez configurado no hace falta tocarlo a diario."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        # Películas
        movies_row = QHBoxLayout()
        self.movies_edit = QLineEdit()
        self.movies_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.movies_edit.setReadOnly(True)
        movies_row.addWidget(self.movies_edit, 1)
        self.btn_browse_movies = QPushButton("Examinar…")
        self.btn_browse_movies.clicked.connect(self._browse_movies)
        movies_row.addWidget(self.btn_browse_movies)
        movies_wrap = QWidget()
        movies_wrap.setLayout(movies_row)
        form.addRow("Películas:", movies_wrap)

        # Series
        series_row = QHBoxLayout()
        self.series_edit = QLineEdit()
        self.series_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.series_edit.setReadOnly(True)
        series_row.addWidget(self.series_edit, 1)
        self.btn_browse_series = QPushButton("Examinar…")
        self.btn_browse_series.clicked.connect(self._browse_series)
        series_row.addWidget(self.btn_browse_series)
        series_wrap = QWidget()
        series_wrap.setLayout(series_row)
        form.addRow("Series:", series_wrap)

        layout.addLayout(form)

        self.chk_scan_startup = QCheckBox("Escanear al iniciar")
        self.chk_scan_startup.setToolTip("Si está activo, Ocio escanea solo al arrancar")
        self.chk_scan_startup.toggled.connect(self._on_scan_startup_toggled)
        layout.addWidget(self.chk_scan_startup)

        hist_row = QHBoxLayout()
        hist_row.addWidget(QLabel("Límite de historial:"))
        self.spin_history = QSpinBox()
        self.spin_history.setMinimum(10)
        self.spin_history.setMaximum(5000)
        self.spin_history.setSingleStep(10)
        self.spin_history.valueChanged.connect(self._on_history_limit_changed)
        hist_row.addWidget(self.spin_history)
        hist_row.addStretch(1)
        hist_wrap = QWidget()
        hist_wrap.setLayout(hist_row)
        layout.addWidget(hist_wrap)

        # Acciones (antes en la cabecera de Ocio)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_scan_now = QPushButton("🔄 Escanear bibliotecas ahora")
        self.btn_scan_now.setToolTip("Vuelve a escanear las carpetas configuradas")
        self.btn_scan_now.clicked.connect(self._on_scan_now)
        actions.addWidget(self.btn_scan_now)

        self.btn_posters_now = QPushButton("🖼️ Descargar portadas…")
        self.btn_posters_now.setToolTip("Busca en TMDB las portadas que falten")
        self.btn_posters_now.clicked.connect(self._on_posters_now)
        actions.addWidget(self.btn_posters_now)
        actions.addStretch(1)
        actions_wrap = QWidget()
        actions_wrap.setLayout(actions)
        layout.addWidget(actions_wrap)

        self.media_status = QLabel("")
        self.media_status.setWordWrap(True)
        self.media_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.media_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab General
    # ------------------------------------------------------------------
    def _build_general_tab(self) -> None:
        self._general_tab = QWidget()
        layout = QVBoxLayout(self._general_tab)
        layout.setSpacing(10)

        info = QLabel("Comportamiento general de la aplicación.")
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        self.chk_close_to_tray = QCheckBox("Minimizar a la bandeja al cerrar")
        self.chk_close_to_tray.setToolTip("Cerrar la ventana deja DevHub en segundo plano")
        self.chk_close_to_tray.toggled.connect(self._on_close_to_tray_toggled)
        layout.addWidget(self.chk_close_to_tray)

        self.chk_autostart = QCheckBox("Iniciar con el sistema")
        self.chk_autostart.setToolTip("Arrancar DevHub al iniciar sesión")
        self.chk_autostart.toggled.connect(self._on_autostart_toggled)
        layout.addWidget(self.chk_autostart)

        self.chk_notifications = QCheckBox("Mostrar notificaciones")
        self.chk_notifications.setToolTip("Avisos de la aplicación (bandeja/sistema)")
        self.chk_notifications.toggled.connect(self._on_notifications_toggled)
        layout.addWidget(self.chk_notifications)

        # Fase 1 (F3): bloqueo automático por inactividad (off por defecto).
        self.chk_autolock = QCheckBox("Bloquear la bóveda automáticamente")
        self.chk_autolock.setToolTip(
            "Bloquea la bóveda tras un periodo sin actividad en ella"
        )
        self.chk_autolock.toggled.connect(self._on_autolock_toggled)
        layout.addWidget(self.chk_autolock)

        autolock_row = QHBoxLayout()
        autolock_row.setSpacing(8)
        self.autolock_label = QLabel("Inactividad para bloquear:")
        autolock_row.addWidget(self.autolock_label)
        self.spin_autolock = QSpinBox()
        self.spin_autolock.setMinimum(1)
        self.spin_autolock.setMaximum(120)
        self.spin_autolock.setSingleStep(1)
        self.spin_autolock.setSuffix(" min")
        self.spin_autolock.setToolTip("De 1 a 120 minutos sin actividad")
        self.spin_autolock.valueChanged.connect(self._on_autolock_minutes_changed)
        autolock_row.addWidget(self.spin_autolock)
        autolock_row.addStretch(1)
        autolock_wrap = QWidget()
        autolock_wrap.setLayout(autolock_row)
        layout.addWidget(autolock_wrap)

        # Fase 2: ayuda de atajos (solo lectura, sin estado).
        self.btn_shortcuts = QPushButton("⌨ Ver atajos de teclado (F1)")
        self.btn_shortcuts.setToolTip("Muestra la lista de atajos de teclado (F1)")
        self.btn_shortcuts.setAccessibleName("Ver atajos de teclado")
        self.btn_shortcuts.clicked.connect(self._show_shortcuts_help)
        layout.addWidget(self.btn_shortcuts)

        # Hueco reservado para futuras opciones (actualizaciones, etc.)
        self.general_status = QLabel("")
        self.general_status.setWordWrap(True)
        self.general_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.general_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Carga / refresco
    # ------------------------------------------------------------------
    def refresh(self, config: dict[str, Any] | None = None) -> None:
        """Recarga los controles desde ``config`` (o la vigente de Ocio)."""
        cfg = config
        if not isinstance(cfg, dict) and self._ocio is not None:
            try:
                cfg = self._ocio.config
            except Exception:
                cfg = None
        if not isinstance(cfg, dict):
            cfg = self._config
        if isinstance(cfg, dict):
            self._config = cfg
            self._refresh_from_config(cfg)

    def _refresh_from_config(self, cfg: dict[str, Any]) -> None:
        media = cfg.get("media")
        if not isinstance(media, dict):
            media = {}
        self._block_signals(True)
        try:
            self.movies_edit.setText(str(media.get("movies_folder") or ""))
            self.series_edit.setText(str(media.get("series_folder") or ""))
            self.chk_scan_startup.setChecked(bool(media.get("scan_on_startup", True)))
            try:
                self.spin_history.setValue(int(media.get("history_limit", 200)))
            except (TypeError, ValueError):
                self.spin_history.setValue(200)
            # Fase 1 (F3): saneado seguro, desactivado por defecto.
            try:
                from core.config import sanitize_vault_autolock_settings

                auto_enabled, auto_minutes = sanitize_vault_autolock_settings(
                    cfg.get("vault_autolock")
                )
            except Exception:
                auto_enabled, auto_minutes = False, 10
            self.chk_autolock.setChecked(bool(auto_enabled))
            try:
                self.spin_autolock.setValue(int(auto_minutes))
            except (TypeError, ValueError):
                self.spin_autolock.setValue(10)
            self.spin_autolock.setEnabled(bool(auto_enabled))
            self.chk_close_to_tray.setChecked(bool(cfg.get("close_to_tray", True)))
            notif = cfg.get("notifications")
            enabled = True
            if isinstance(notif, dict):
                enabled = bool(notif.get("enabled", True))
            self.chk_notifications.setChecked(enabled)
            try:
                from core import autostart as _autostart

                self.chk_autostart.setChecked(bool(_autostart.is_enabled()))
            except Exception:
                pass
        finally:
            self._block_signals(False)

    def _block_signals(self, block: bool) -> None:
        for w in (
            getattr(self, "chk_scan_startup", None),
            getattr(self, "spin_history", None),
            getattr(self, "chk_close_to_tray", None),
            getattr(self, "chk_autostart", None),
            getattr(self, "chk_notifications", None),
            getattr(self, "chk_autolock", None),
            getattr(self, "spin_autolock", None),
        ):
            try:
                if w is not None:
                    w.blockSignals(block)
            except Exception:
                pass

    def _emit_fresh(self, fresh: dict[str, Any]) -> None:
        self._config = fresh
        cb = getattr(self, "_on_config_fresh", None)
        if cb is not None:
            try:
                cb(fresh)
            except Exception:
                pass
        # Mantener Ocio al día aunque el callback falle
        if self._ocio is not None:
            try:
                self._ocio.config = fresh
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Multimedia: carpetas y preferencias
    # ------------------------------------------------------------------
    def _browse_movies(self) -> None:
        start = self.movies_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de películas",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(movies_folder=folder):
            self.movies_edit.setText(folder)
            self._trigger_scan()

    def _browse_series(self) -> None:
        start = self.series_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de series",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(series_folder=folder):
            self.series_edit.setText(folder)
            self._trigger_scan()

    def _save_media(self, **kwargs: Any) -> bool:
        # Endurecimiento: no permitir carpetas dentro de config/datos
        # (evita escaneos de vault.enc/config.json y bucles).
        try:
            for key in ("movies_folder", "series_folder"):
                if key in kwargs and kwargs[key] not in (None, ""):
                    from pathlib import Path as _P

                    from core.config import get_config_dir, get_data_dir

                    cand = _P(str(kwargs[key])).expanduser()
                    try:
                        resolved = cand.resolve()
                    except OSError:
                        QMessageBox.warning(
                            self, "Ajustes",
                            "La carpeta indicada no es válida.",
                        )
                        return False
                    if resolved.is_symlink():
                        QMessageBox.warning(
                            self, "Ajustes",
                            "La carpeta no puede ser un enlace simbólico.",
                        )
                        return False
                    for _root_fn in (get_config_dir, get_data_dir):
                        try:
                            _root = _P(str(_root_fn())).resolve()
                        except Exception:
                            continue
                        try:
                            resolved.relative_to(_root)
                            QMessageBox.warning(
                                self, "Ajustes",
                                "La carpeta no puede estar dentro de "
                                "la configuración o los datos de DevHub.",
                            )
                            return False
                        except ValueError:
                            pass
        except Exception:
            pass
        try:
            from core.config import update_media_preferences

            fresh, _res = update_media_preferences(**kwargs)
        except Exception:
            try:
                from core.config import load_config as _load

                persisted = _load()
                if isinstance(persisted, dict):
                    self._emit_fresh(persisted)
                    self._refresh_from_config(persisted)
            except Exception:
                pass
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refrescar Ocio (etiquetas internas + estado TMDB intacto)
        if self._ocio is not None:
            try:
                if "history_limit" in kwargs:
                    self._ocio._load_history()
                else:
                    self._ocio._restore_folders()
            except Exception:
                pass
        return True

    def _on_scan_startup_toggled(self, checked: bool) -> None:
        if not self._save_media(scan_on_startup=bool(checked)):
            self.refresh()

    def _on_history_limit_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_media(history_limit=int(value)):
            self.refresh()

    def _trigger_scan(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception:
            return
        # Fase 1 (F2): no dejar «Escaneando…» congelado si nada se inició
        # (otro escaneo en curso o sin carpetas configuradas).
        try:
            if started:
                self.media_status.setText("Escaneando bibliotecas…")
            elif getattr(self._ocio, "_is_scanning", False):
                self.media_status.setText(
                    "Ya hay un escaneo en curso. Espera a que termine."
                )
            else:
                self.media_status.setText(
                    "Sin carpetas configuradas. Elige primero "
                    "dónde están tus películas y series."
                )
        except Exception:
            pass

    def _on_scan_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception as exc:
            self.media_status.setText(f"No se pudo iniciar el escaneo: {exc}")
            return
        try:
            if started:
                self.media_status.setText("Escaneando bibliotecas…")
            elif getattr(self._ocio, "_is_scanning", False):
                self.media_status.setText(
                    "Ya hay un escaneo en curso. Espera a que termine."
                )
            else:
                self.media_status.setText(
                    "Sin carpetas configuradas. Elige primero "
                    "dónde están tus películas y series."
                )
        except Exception:
            pass

    def _on_posters_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        # Cerrar este diálogo antes de abrir el selector de portadas para
        # evitar modales anidados; la descarga sigue en Ocio.
        try:
            self.accept()
        except Exception:
            pass
        try:
            self._ocio._download_missing_posters()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # General
    # ------------------------------------------------------------------
    def _show_shortcuts_help(self) -> None:
        """Abre la ayuda de atajos (Fase 2, solo lectura)."""
        try:
            from ui.shortcuts_help_dialog import show_shortcuts_help

            show_shortcuts_help(self)
        except Exception:
            pass
    def _on_close_to_tray_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("close_to_tray", bool(checked))
            )
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)

    def _on_autostart_toggled(self, checked: bool) -> None:
        try:
            from core import autostart as _autostart

            ok = bool(_autostart.set_enabled(bool(checked)))
        except Exception:
            ok = False
        if not ok:
            self.refresh()
            QMessageBox.warning(
                self, "Ajustes", "No se pudo cambiar el inicio automático."
            )
            return
        # Espejo en config (best-effort, como la bandeja)
        try:
            window = self.parent()
            saver = getattr(window, "save_autostart_state", None)
            if callable(saver):
                if saver(bool(checked)):
                    try:
                        self._config = dict(window.config)
                    except Exception:
                        pass
                    return
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("start_on_boot", bool(checked))
            )
            self._emit_fresh(fresh)
        except Exception:
            pass

    def _on_notifications_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            def _mut(c: dict[str, Any]) -> None:
                notif = c.get("notifications")
                if not isinstance(notif, dict):
                    notif = {}
                    c["notifications"] = notif
                notif["enabled"] = bool(checked)

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)

    # ------------------------------------------------------------------
    # Bloqueo automático (Fase 1, F3)
    # ------------------------------------------------------------------
    def _save_autolock(self, enabled: bool | None = None,
                       minutes: int | None = None) -> bool:
        """Persiste vault_autolock y propaga a la pestaña Bóveda."""
        try:
            from core.config import (
                AUTOLOCK_MAX_MINUTES,
                AUTOLOCK_MIN_MINUTES,
                update_config,
            )
        except Exception:
            return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("vault_autolock")
            if not isinstance(section, dict):
                section = {}
                c["vault_autolock"] = section
            if enabled is not None:
                section["enabled"] = bool(enabled)
            if minutes is not None:
                try:
                    value = int(minutes)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Minutos no válidos.")
                if not (AUTOLOCK_MIN_MINUTES <= value <= AUTOLOCK_MAX_MINUTES):
                    from core.config import ConfigWriteError as _CWE2

                    raise _CWE2("Minutos fuera de rango (1-120).")
                section["minutes"] = value

        try:
            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refresca el temporizador de Bóveda sin reabrir la pestaña.
        try:
            window = self.parent()
            vault_tab = getattr(window, "vault_tab", None)
            if vault_tab is None and self._ocio is not None:
                vault_tab = getattr(
                    getattr(self._ocio, "window", lambda: None)(), "vault_tab", None
                )
            refresher = getattr(vault_tab, "refresh_autolock_settings", None)
            if callable(refresher):
                refresher()
        except Exception:
            pass
        return True

    def _on_autolock_toggled(self, checked: bool) -> None:
        try:
            self.spin_autolock.setEnabled(bool(checked))
        except Exception:
            pass
        if not self._save_autolock(enabled=bool(checked)):
            self.refresh()

    def _on_autolock_minutes_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_autolock(minutes=int(value)):
            self.refresh()


def open_settings(
    parent: QWidget | None = None,
    config: dict[str, Any] | None = None,
    ocio_tab: Any | None = None,
    on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
) -> SettingsDialog:
    """Crea, muestra (modal) y devuelve el diálogo de Ajustes."""
    dlg = SettingsDialog(
        parent=parent,
        config=config,
        ocio_tab=ocio_tab,
        on_config_fresh=on_config_fresh,
    )
    try:
        dlg.exec()
    except Exception:
        pass
    return dlg
