"""Pestaña General de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


import logging

logger = logging.getLogger("ui.settings_dialog")

class GeneralTabMixin:
    def _build_general_tab(self) -> None:
        self._general_tab = QWidget()
        layout = self._scrollable_content(self._general_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Comportamiento general de la aplicación y opciones avanzadas."
            )
        )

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

        notif_row = QHBoxLayout()
        notif_row.setSpacing(8)
        notif_row.addWidget(QLabel("Duración del aviso:"))
        self.spin_notif_expire = QSpinBox()
        self.spin_notif_expire.setMinimum(1)
        self.spin_notif_expire.setMaximum(60)
        self.spin_notif_expire.setSuffix(" s")
        self.spin_notif_expire.setToolTip("De 1 a 60 segundos")
        self.spin_notif_expire.setAccessibleName(
            "Duración de las notificaciones en segundos"
        )
        self.spin_notif_expire.valueChanged.connect(
            self._on_notif_expire_changed
        )
        notif_row.addWidget(self.spin_notif_expire)
        notif_row.addStretch(1)
        notif_wrap = QWidget()
        notif_wrap.setLayout(notif_row)
        layout.addWidget(notif_wrap)

        self.chk_headset_low = QCheckBox("Avisar batería baja de auriculares")
        self.chk_headset_low.setToolTip(
            "Aviso del Panel (Arctis Nova 5) al bajar del 20%, "
            "solo con los auriculares conectados"
        )
        self.chk_headset_low.toggled.connect(self._on_headset_low_toggled)
        layout.addWidget(self.chk_headset_low)

        # Fase 2: ayuda de atajos (solo lectura, sin estado).
        self.btn_shortcuts = QPushButton("⌨ Ver atajos de teclado (F1)")
        self.btn_shortcuts.setToolTip("Muestra la lista de atajos de teclado (F1)")
        self.btn_shortcuts.setAccessibleName("Ver atajos de teclado")
        self.btn_shortcuts.clicked.connect(self._show_shortcuts_help)
        layout.addWidget(self.btn_shortcuts)

        # Todo lo de actualizaciones (versión, última comprobación,
        # chequeo manual y opciones automáticas) vive únicamente en la
        # pestaña Actualizaciones.

        # Opciones avanzadas: intervalos y límites internos.
        advanced = QGroupBox("Avanzado")
        adv_layout = QVBoxLayout(advanced)
        adv_layout.setSpacing(8)
        adv_layout.addWidget(
            self._make_info_label(
                "Ajustes internos de Actividad (sondeo e historial de "
                "tareas). Se aplican al reiniciar. El intervalo del "
                "monitor del Dashboard vive en Panel."
            )
        )
        adv_form = QFormLayout()
        adv_form.setSpacing(8)

        self.spin_task_poll = QSpinBox()
        self.spin_task_poll.setMinimum(250)
        self.spin_task_poll.setMaximum(10000)
        self.spin_task_poll.setSingleStep(250)
        self.spin_task_poll.setSuffix(" ms")
        self.spin_task_poll.setToolTip(
            "Intervalo de sondeo de tareas (250-10000 ms). Requiere reinicio"
        )
        self.spin_task_poll.valueChanged.connect(self._on_advanced_changed)
        adv_form.addRow("Sondeo de tareas:", self.spin_task_poll)

        self.spin_task_history_limit = QSpinBox()
        self.spin_task_history_limit.setMinimum(50)
        self.spin_task_history_limit.setMaximum(5000)
        self.spin_task_history_limit.setSingleStep(50)
        self.spin_task_history_limit.setToolTip(
            "Máximo de tareas conservadas en el historial (50-5000)"
        )
        self.spin_task_history_limit.valueChanged.connect(
            self._on_advanced_changed
        )
        adv_form.addRow("Límite de tareas:", self.spin_task_history_limit)

        adv_layout.addLayout(adv_form)
        layout.addWidget(advanced)

        # Restablecer valores por defecto (con confirmación previa).
        reset_group = QGroupBox("Restablecer")
        reset_layout = QVBoxLayout(reset_group)
        reset_layout.setSpacing(8)
        reset_layout.addWidget(
            self._make_info_label(
                "Vuelve todas las preferencias a sus valores por "
                "defecto. No borra la bóveda, el historial ni ningún "
                "archivo."
            )
        )
        self.btn_reset_defaults = QPushButton(
            "Restablecer valores por defecto…"
        )
        self.btn_reset_defaults.setToolTip(
            "Restaura los valores de fábrica de todos los ajustes "
            "(pide confirmación antes)"
        )
        self.btn_reset_defaults.setAccessibleName(
            "Restablecer valores por defecto"
        )
        self.btn_reset_defaults.clicked.connect(self._on_reset_defaults)
        reset_layout.addWidget(self.btn_reset_defaults)
        layout.addWidget(reset_group)

        self.general_status = self._make_status_label()
        layout.addWidget(self.general_status)
        layout.addStretch(1)

    def _show_shortcuts_help(self) -> None:
        """Abre la ayuda de atajos (Fase 2, solo lectura)."""
        try:
            from ui.shortcuts_help_dialog import show_shortcuts_help

            show_shortcuts_help(self)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_show_shortcuts_help fallo ignorado: %r", exc)

    def _on_close_to_tray_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("close_to_tray", bool(checked))
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_close_to_tray_toggled fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_autostart_toggled fallo ignorado: %r", exc)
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
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/settings_tabs_general.py:_on_autostart_toggled fallo ignorado: %r", exc)
                    return
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("start_on_boot", bool(checked))
            )
            self._emit_fresh(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_autostart_toggled fallo ignorado: %r", exc)

    def _save_notifications(
        self,
        enabled: bool | None = None,
        expire_ms: int | None = None,
        headset_low_enabled: bool | None = None,
    ) -> bool:
        """Persiste la sección ``notifications`` (enabled + expire_ms + auriculares)."""
        try:
            from core.config import (
                NOTIF_MAX_EXPIRE_MS,
                NOTIF_MIN_EXPIRE_MS,
                update_config,
            )

            def _mut(c: dict[str, Any]) -> None:
                notif = c.get("notifications")
                if not isinstance(notif, dict):
                    notif = {}
                    c["notifications"] = notif
                if enabled is not None:
                    notif["enabled"] = bool(enabled)
                if headset_low_enabled is not None:
                    notif["headset_low_enabled"] = bool(headset_low_enabled)
                if expire_ms is not None:
                    value = int(expire_ms)
                    if not (NOTIF_MIN_EXPIRE_MS <= value <= NOTIF_MAX_EXPIRE_MS):
                        from core.config import ConfigWriteError as _CWE

                        raise _CWE("Duración de notificación fuera de rango.")
                    notif["expire_ms"] = value

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_save_notifications fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_notifications_toggled(self, checked: bool) -> None:
        try:
            self.spin_notif_expire.setEnabled(bool(checked))
            self.chk_headset_low.setEnabled(bool(checked))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_notifications_toggled fallo ignorado: %r", exc)
        if not self._save_notifications(enabled=bool(checked)):
            self.refresh()

    def _on_headset_low_toggled(self, checked: bool) -> None:
        if not self._save_notifications(headset_low_enabled=bool(checked)):
            self.refresh()

    def _on_notif_expire_changed(self, value: int) -> None:
        if not self._save_notifications(expire_ms=int(value) * 1000):
            self.refresh()

    def _on_advanced_changed(self, *_args: object) -> None:
        try:
            from core.config import (
                TASK_HISTORY_LIMIT_MAX,
                TASK_HISTORY_LIMIT_MIN,
                TASK_POLL_INTERVAL_MAX_MS,
                TASK_POLL_INTERVAL_MIN_MS,
                update_config,
            )

            poll_ms = max(
                TASK_POLL_INTERVAL_MIN_MS,
                min(
                    TASK_POLL_INTERVAL_MAX_MS,
                    int(self.spin_task_poll.value()),
                ),
            )
            history_limit = max(
                TASK_HISTORY_LIMIT_MIN,
                min(
                    TASK_HISTORY_LIMIT_MAX,
                    int(self.spin_task_history_limit.value()),
                ),
            )

            def _mut(c: dict[str, Any]) -> None:
                c["task_poll_interval_ms"] = poll_ms
                c["task_history_limit"] = history_limit

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_advanced_changed fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudieron guardar las opciones avanzadas. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)
        try:
            self.general_status.setText(
                "Opciones avanzadas guardadas. El sondeo de tareas "
                "se aplica al reiniciar."
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_advanced_changed fallo ignorado: %r", exc)

    def _on_reset_defaults(self) -> None:
        """Vuelve todas las preferencias a ``DEFAULT_CONFIG``.

        Conserva lo interno (geometría de ventana, aviso de bandeja ya
        mostrado y claves desconocidas/futuras) y el estado real de
        inicio automático del sistema. Nunca toca la bóveda, el
        historial ni ningún archivo: solo ``config.json``.
        """
        try:
            answer = QMessageBox.question(
                self,
                "Restablecer valores por defecto",
                "Se restablecerán todas las preferencias:\n"
                "· Carpetas de la biblioteca y descargas\n"
                "· Tema y densidad\n"
                "· Notificaciones y bandeja\n"
                "· Comprobación de actualizaciones\n"
                "· Meteorología, red y monitor\n"
                "· Autobloqueo y copias de la bóveda\n"
                "· Opciones avanzadas de Actividad\n\n"
                "No se borra el contenido de la bóveda, el historial "
                "ni ningún archivo. La clave TMDB guardada en la "
                "bóveda no se toca.\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_reset_defaults fallo ignorado: %r", exc)
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            import copy as _copy

            from core.config import DEFAULT_CONFIG, update_config

            autostart_now: Any = None
            try:
                from core import autostart as _autostart

                autostart_now = bool(_autostart.is_enabled())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_general.py:_on_reset_defaults fallo ignorado: %r", exc)
                autostart_now = None

            def _mut(c: dict[str, Any]) -> None:
                preserved: dict[str, Any] = {}
                for key in ("window", "tray_hint_shown"):
                    if key in c:
                        preserved[key] = c[key]
                if autostart_now is not None:
                    preserved["start_on_boot"] = autostart_now
                elif "start_on_boot" in c:
                    preserved["start_on_boot"] = c["start_on_boot"]
                for key, value in c.items():
                    if key not in DEFAULT_CONFIG:
                        preserved[key] = value
                c.clear()
                c.update(_copy.deepcopy(DEFAULT_CONFIG))
                c.update(preserved)

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_reset_defaults fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudieron restablecer los valores por defecto. "
                "Se mantiene la configuración actual.",
            )
            return
        self._emit_fresh(fresh)
        self.refresh(fresh)
        # La apariencia restablecida se aplica en caliente.
        try:
            from core.config import sanitize_ui_settings

            _theme, _density = sanitize_ui_settings(fresh.get("ui"))
            self._apply_appearance_live(_theme, _density)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_reset_defaults fallo ignorado: %r", exc)
        self._refresh_vault_autolock()
        # El volumen restablecido se aplicará al abrir la próxima
        # reproducción (OcioTab sincroniza desde la configuración).
        try:
            self.general_status.setText(
                "Valores por defecto restablecidos. El sondeo de "
                "tareas se aplica al reiniciar."
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_on_reset_defaults fallo ignorado: %r", exc)

    def _refresh_general_from_config(self, cfg: dict[str, Any]) -> None:
        self.chk_close_to_tray.setChecked(bool(cfg.get("close_to_tray", True)))
        notif = cfg.get("notifications")
        enabled = True
        if isinstance(notif, dict):
            enabled = bool(notif.get("enabled", True))
        self.chk_notifications.setChecked(enabled)
        try:
            from core.config import sanitize_headset_low_setting

            self.chk_headset_low.setChecked(sanitize_headset_low_setting(notif))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_refresh_general_from_config fallo ignorado: %r", exc)
            self.chk_headset_low.setChecked(True)
        self.chk_headset_low.setEnabled(enabled)
        try:
            from core.config import sanitize_notifications_settings

            _notif_on, notif_expire_ms = sanitize_notifications_settings(notif)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_refresh_general_from_config fallo ignorado: %r", exc)
            notif_expire_ms = 8000
        try:
            self.spin_notif_expire.setValue(
                max(1, min(60, int(round(notif_expire_ms / 1000.0))))
            )
        except (TypeError, ValueError):
            self.spin_notif_expire.setValue(8)
        self.spin_notif_expire.setEnabled(enabled)
        # Avanzado: intervalos y límites internos.
        try:
            from core.config import (
                MONITOR_INTERVAL_MAX_MS,
                MONITOR_INTERVAL_MIN_MS,
                TASK_HISTORY_LIMIT_MAX,
                TASK_HISTORY_LIMIT_MIN,
                TASK_POLL_INTERVAL_MAX_MS,
                TASK_POLL_INTERVAL_MIN_MS,
            )

            monitor_ms = int(cfg.get("monitor_interval_ms", 1500))
            poll_ms = int(cfg.get("task_poll_interval_ms", 1000))
            task_limit = int(cfg.get("task_history_limit", 500))
            monitor_ms = max(
                MONITOR_INTERVAL_MIN_MS, min(MONITOR_INTERVAL_MAX_MS, monitor_ms)
            )
            poll_ms = max(
                TASK_POLL_INTERVAL_MIN_MS,
                min(TASK_POLL_INTERVAL_MAX_MS, poll_ms),
            )
            task_limit = max(
                TASK_HISTORY_LIMIT_MIN,
                min(TASK_HISTORY_LIMIT_MAX, task_limit),
            )
        except (TypeError, ValueError):
            monitor_ms, poll_ms, task_limit = 1500, 1000, 500
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_refresh_general_from_config fallo ignorado: %r", exc)
            monitor_ms, poll_ms, task_limit = 1500, 1000, 500
        self.spin_monitor_interval.setValue(monitor_ms)
        self.spin_task_poll.setValue(poll_ms)
        self.spin_task_history_limit.setValue(task_limit)
        try:
            from core import autostart as _autostart

            self.chk_autostart.setChecked(bool(_autostart.is_enabled()))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_general.py:_refresh_general_from_config fallo ignorado: %r", exc)
