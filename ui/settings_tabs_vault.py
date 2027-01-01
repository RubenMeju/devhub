"""Pestaña Bóveda de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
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

class VaultTabMixin(SettingsHostAttrs):
    def _build_vault_tab(self) -> None:
        self._vault_tab = QWidget()
        layout = self._scrollable_content(self._vault_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Seguridad y copias de la bóveda. La clave TMDB se "
                "gestiona en Biblioteca → Clave TMDB."
            )
        )

        # Fase 1 (F3): bloqueo automático por inactividad (on por defecto).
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

        backups = QGroupBox("Copias automáticas de la bóveda")
        backup_layout = QVBoxLayout(backups)
        backup_layout.setSpacing(8)
        backup_layout.addWidget(
            self._make_info_label(
                "Se crean copias locales al modificar la bóveda. Se conservan "
                "las últimas copias indicadas (1-20) en la carpeta de datos."
            )
        )
        self.chk_backup = QCheckBox("Activar copias automáticas")
        self.chk_backup.setToolTip(
            "Crea una copia de seguridad tras guardar cambios en la bóveda"
        )
        self.chk_backup.toggled.connect(self._on_backup_enabled_toggled)
        backup_layout.addWidget(self.chk_backup)

        backup_row = QHBoxLayout()
        backup_row.setSpacing(8)
        backup_row.addWidget(QLabel("Copias a conservar:"))
        self.spin_backup_count = QSpinBox()
        self.spin_backup_count.setMinimum(1)
        self.spin_backup_count.setMaximum(20)
        self.spin_backup_count.setSingleStep(1)
        self.spin_backup_count.setToolTip("De 1 a 20 copias")
        self.spin_backup_count.valueChanged.connect(
            self._on_backup_count_changed
        )
        backup_row.addWidget(self.spin_backup_count)
        backup_row.addStretch(1)
        backup_wrap = QWidget()
        backup_wrap.setLayout(backup_row)
        backup_layout.addWidget(backup_wrap)

        self.btn_verify_backups = QPushButton("Verificar copias")
        self.btn_verify_backups.setToolTip(
            "Comprueba la integridad de las copias de la bóveda"
        )
        self.btn_verify_backups.clicked.connect(self._verify_backups)
        backup_layout.addWidget(self.btn_verify_backups)

        self.vault_status = self._make_status_label()
        backup_layout.addWidget(self.vault_status)
        layout.addWidget(backups)
        layout.addStretch(1)

    def _verify_backups(self) -> None:
        """Verifica las copias de la bóveda y muestra el resultado."""
        vault_path = self._vault_path_resolved()
        if vault_path is None:
            return
        try:
            from core.vault_backup import backup_dir_for_vault, list_backups

            backup_dir = backup_dir_for_vault(vault_path)
            infos = list_backups(backup_dir, verify=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_verify_backups fallo ignorado: %r", exc)
            self._set_backup_status("No se pudieron verificar las copias.")
            return
        ok = sum(1 for i in infos if getattr(i, "status", "") == "ok")
        bad = len(infos) - ok
        if not infos:
            self._set_backup_status("Sin copias de la bóveda para verificar.")
        elif bad:
            self._set_backup_status(
                f"Copias: {ok} verificadas, {bad} con error "
                f"de {len(infos)}. Revisa la tarjeta de copias en Bóveda."
            )
        else:
            self._set_backup_status(
                f"Copias verificadas: {ok} de {len(infos)} correctas."
            )

    def _set_backup_status(self, text: str) -> None:
        """Muestra el resultado en Bóveda y en Mantenimiento (compat)."""
        for attr in ("vault_status", "maintenance_status"):
            label = getattr(self, attr, None)
            if label is not None:
                try:
                    label.setText(text)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_vault.py:_set_backup_status fallo ignorado: %r", exc)

    def _save_autolock(self, enabled: bool | None = None,
                       minutes: int | None = None) -> bool:
        """Persiste vault_autolock y propaga a la pestaña Bóveda."""
        try:
            from core.config import (
                AUTOLOCK_MAX_MINUTES,
                AUTOLOCK_MIN_MINUTES,
                update_config,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_save_autolock fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_save_autolock fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refresca el temporizador de Bóveda sin reabrir la pestaña.
        self._refresh_vault_autolock()
        return True

    def _refresh_vault_autolock(self) -> None:
        """Relee los ajustes de autobloqueo en la pestaña Bóveda."""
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_refresh_vault_autolock fallo ignorado: %r", exc)

    def _on_autolock_toggled(self, checked: bool) -> None:
        try:
            self.spin_autolock.setEnabled(bool(checked))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_on_autolock_toggled fallo ignorado: %r", exc)
        if not self._save_autolock(enabled=bool(checked)):
            self.refresh()

    def _on_autolock_minutes_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_autolock(minutes=int(value)):
            self.refresh()

    def _save_backup(
        self,
        enabled: bool | None = None,
        count: int | None = None,
    ) -> bool:
        """Persiste la sección ``vault_backup`` (enabled + count)."""
        try:
            from core.config import (
                BACKUP_MAX_COUNT,
                BACKUP_MIN_COUNT,
                update_config,
            )

            def _mut(c: dict[str, Any]) -> None:
                section = c.get("vault_backup")
                if not isinstance(section, dict):
                    section = {}
                    c["vault_backup"] = section
                if enabled is not None:
                    section["enabled"] = bool(enabled)
                if count is not None:
                    value = int(count)
                    if not (BACKUP_MIN_COUNT <= value <= BACKUP_MAX_COUNT):
                        from core.config import ConfigWriteError as _CWE

                        raise _CWE("Número de copias fuera de rango (1-20).")
                    section["count"] = value

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_save_backup fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar la preferencia de copias. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_backup_enabled_toggled(self, checked: bool) -> None:
        try:
            self.spin_backup_count.setEnabled(bool(checked))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_on_backup_enabled_toggled fallo ignorado: %r", exc)
        if self._save_backup(enabled=bool(checked)):
            try:
                self.vault_status.setText(
                    "Copias automáticas activadas."
                    if checked
                    else "Copias automáticas desactivadas."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_vault.py:_on_backup_enabled_toggled fallo ignorado: %r", exc)
        else:
            self.refresh()

    def _on_backup_count_changed(self, value: int) -> None:
        if self._save_backup(count=int(value)):
            try:
                self.vault_status.setText(
                    f"Se conservarán {int(value)} copia(s) de la bóveda."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_vault.py:_on_backup_count_changed fallo ignorado: %r", exc)
        else:
            self.refresh()

    def _refresh_vault_from_config(self, cfg: dict[str, Any]) -> None:
        # Fase 1 (F3): saneado seguro (autolock activado por defecto).
        try:
            from core.config import sanitize_vault_autolock_settings

            auto_enabled, auto_minutes = sanitize_vault_autolock_settings(
                cfg.get("vault_autolock")
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_refresh_vault_from_config fallo ignorado: %r", exc)
            auto_enabled, auto_minutes = False, 10
        self.chk_autolock.setChecked(bool(auto_enabled))
        try:
            self.spin_autolock.setValue(int(auto_minutes))
        except (TypeError, ValueError):
            self.spin_autolock.setValue(10)
        self.spin_autolock.setEnabled(bool(auto_enabled))
        # Copias automáticas de la bóveda.
        try:
            from core.config import sanitize_vault_backup_settings

            backup_enabled, backup_count = sanitize_vault_backup_settings(
                cfg.get("vault_backup")
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_vault.py:_refresh_vault_from_config fallo ignorado: %r", exc)
            backup_enabled, backup_count = True, 5
        self.chk_backup.setChecked(bool(backup_enabled))
        try:
            self.spin_backup_count.setValue(int(backup_count))
        except (TypeError, ValueError):
            self.spin_backup_count.setValue(5)
        self.spin_backup_count.setEnabled(bool(backup_enabled))
