"""Pestaña Actualizaciones de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)


import logging

logger = logging.getLogger("ui.settings_dialog")

class UpdatesTabMixin(SettingsHostAttrs):
    def _build_updates_tab(self) -> None:
        self._updates_tab = QWidget()
        layout = self._scrollable_content(self._updates_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Comprobación de actualizaciones (solo informativa: nunca "
                "descarga ni instala nada por su cuenta)."
            )
        )

        # Versión actual y última comprobación: única ubicación de estos
        # datos (fuente: core.version y update_check.last_check_iso).
        try:
            from core.version import __version__ as _app_version
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_build_updates_tab fallo ignorado: %r", exc)
            _app_version = "—"
        self.lbl_app_version = QLabel(f"Versión actual: {_app_version}")
        self.lbl_app_version.setAccessibleName("Versión actual de DevHub")
        layout.addWidget(self.lbl_app_version)
        self.lbl_last_update_check = self._make_info_label(
            "Última comprobación: —"
        )
        self.lbl_last_update_check.setAccessibleName(
            "Fecha de la última comprobación de actualizaciones"
        )
        layout.addWidget(self.lbl_last_update_check)

        self.chk_auto_update_check = QCheckBox(
            "Comprobar actualizaciones automáticamente"
        )
        self.chk_auto_update_check.setToolTip(
            "Consulta al arrancar si hay una versión nueva según el intervalo"
        )
        self.chk_auto_update_check.toggled.connect(
            self._on_auto_update_check_toggled
        )
        layout.addWidget(self.chk_auto_update_check)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        interval_row.addWidget(QLabel("Comprobar cada:"))
        self.spin_update_interval = QSpinBox()
        self.spin_update_interval.setMinimum(1)
        self.spin_update_interval.setMaximum(168)
        self.spin_update_interval.setSuffix(" h")
        self.spin_update_interval.setToolTip(
            "De 1 a 168 horas (24 h por defecto)"
        )
        self.spin_update_interval.valueChanged.connect(
            self._on_update_interval_changed
        )
        interval_row.addWidget(self.spin_update_interval)
        interval_row.addStretch(1)
        interval_wrap = QWidget()
        interval_wrap.setLayout(interval_row)
        layout.addWidget(interval_wrap)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        self.btn_check_updates_now = QPushButton("Comprobar ahora")
        self.btn_check_updates_now.setToolTip(
            "Lanza una comprobación manual de actualizaciones"
        )
        self.btn_check_updates_now.clicked.connect(self._on_check_updates_now)
        actions_row.addWidget(self.btn_check_updates_now)
        self.btn_clear_skipped_update = QPushButton(
            "Olvidar versión omitida"
        )
        self.btn_clear_skipped_update.setToolTip(
            "Vuelve a avisar de la versión que marcaste como omitida"
        )
        self.btn_clear_skipped_update.clicked.connect(
            self._on_clear_skipped_update
        )
        actions_row.addWidget(self.btn_clear_skipped_update)
        actions_row.addStretch(1)
        actions_wrap = QWidget()
        actions_wrap.setLayout(actions_row)
        layout.addWidget(actions_wrap)

        self.updates_status = self._make_status_label()
        layout.addWidget(self.updates_status)

        self.update_skipped_label = self._make_info_label("")
        layout.addWidget(self.update_skipped_label)
        layout.addStretch(1)

    def _save_update_check(
        self,
        auto_enabled: bool | None = None,
        interval_hours: int | None = None,
        clear_skipped: bool = False,
    ) -> bool:
        try:
            from core.config import (
                UPDATE_CHECK_MAX_INTERVAL_HOURS,
                UPDATE_CHECK_MIN_INTERVAL_HOURS,
                update_config,
            )

            def _mut(c: dict[str, Any]) -> None:
                section = c.get("update_check")
                if not isinstance(section, dict):
                    section = {}
                    c["update_check"] = section
                if auto_enabled is not None:
                    section["auto_check_enabled"] = bool(auto_enabled)
                if interval_hours is not None:
                    value = int(interval_hours)
                    if not (
                        UPDATE_CHECK_MIN_INTERVAL_HOURS
                        <= value
                        <= UPDATE_CHECK_MAX_INTERVAL_HOURS
                    ):
                        from core.config import ConfigWriteError as _CWE

                        raise _CWE("Intervalo de actualizaciones fuera de rango.")
                    section["check_interval_hours"] = value
                if clear_skipped:
                    section["skipped_version"] = ""

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_save_update_check fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar la preferencia de actualizaciones. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_auto_update_check_toggled(self, checked: bool) -> None:
        try:
            self.spin_update_interval.setEnabled(bool(checked))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_on_auto_update_check_toggled fallo ignorado: %r", exc)
        if self._save_update_check(auto_enabled=bool(checked)):
            try:
                self.updates_status.setText(
                    "Comprobación automática activada."
                    if checked
                    else "Comprobación automática desactivada."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_updates.py:_on_auto_update_check_toggled fallo ignorado: %r", exc)
        else:
            self.refresh()

    def _on_update_interval_changed(self, value: int) -> None:
        if self._save_update_check(interval_hours=int(value)):
            try:
                self.updates_status.setText(
                    f"Intervalo de comprobación: cada {int(value)} h."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_updates.py:_on_update_interval_changed fallo ignorado: %r", exc)
        else:
            self.refresh()

    def _on_clear_skipped_update(self) -> None:
        if not self._save_update_check(clear_skipped=True):
            self.refresh()
            return
        try:
            self.update_skipped_label.setText("Sin versión omitida.")
            self.updates_status.setText("Versión omitida olvidada.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_on_clear_skipped_update fallo ignorado: %r", exc)

    def _on_check_updates_now(self) -> None:
        parent = self.parent()
        fn = getattr(parent, "check_updates_manual", None)
        if callable(fn):
            try:
                fn()
                for _label in (
                    getattr(self, "updates_status", None),
                    getattr(self, "general_status", None),
                ):
                    try:
                        if _label is not None:
                            _label.setText("Comprobación manual lanzada…")
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/settings_tabs_updates.py:_on_check_updates_now fallo ignorado: %r", exc)
                return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_updates.py:_on_check_updates_now fallo ignorado: %r", exc)
        for _label in (
            getattr(self, "updates_status", None),
            getattr(self, "general_status", None),
        ):
            try:
                if _label is not None:
                    _label.setText(
                        "No se pudo lanzar la comprobación manual ahora."
                    )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_updates.py:_on_check_updates_now fallo ignorado: %r", exc)

    def _refresh_updates_from_config(self, cfg: dict[str, Any]) -> None:
        # Actualizaciones automáticas.
        try:
            from core.config import sanitize_update_check_settings

            auto_update, update_hours = sanitize_update_check_settings(
                cfg.get("update_check")
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_refresh_updates_from_config fallo ignorado: %r", exc)
            auto_update, update_hours = True, 24
        self.chk_auto_update_check.setChecked(bool(auto_update))
        try:
            self.spin_update_interval.setValue(int(update_hours))
        except (TypeError, ValueError):
            self.spin_update_interval.setValue(24)
        self.spin_update_interval.setEnabled(bool(auto_update))
        skipped = ""
        update_section = cfg.get("update_check")
        if isinstance(update_section, dict):
            skipped = str(update_section.get("skipped_version") or "")
        try:
            if skipped:
                self.update_skipped_label.setText(
                    f"Versión omitida: {skipped}"
                )
            else:
                self.update_skipped_label.setText("Sin versión omitida.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_refresh_updates_from_config fallo ignorado: %r", exc)
        # Actualizaciones: última comprobación (de last_check_iso).
        try:
            _last_raw = ""
            if isinstance(update_section, dict):
                _last_raw = str(
                    update_section.get("last_check_iso") or ""
                ).strip()
            if _last_raw:
                try:
                    from datetime import datetime as _dt

                    _when = _dt.fromisoformat(_last_raw).astimezone()
                    _last_text = _when.strftime("%Y-%m-%d %H:%M")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_updates.py:_refresh_updates_from_config fallo ignorado: %r", exc)
                    _last_text = _last_raw
                self.lbl_last_update_check.setText(
                    f"Última comprobación: {_last_text}"
                )
            else:
                self.lbl_last_update_check.setText(
                    "Última comprobación: nunca "
                    "(se hará tras arrancar)"
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_updates.py:_refresh_updates_from_config fallo ignorado: %r", exc)
