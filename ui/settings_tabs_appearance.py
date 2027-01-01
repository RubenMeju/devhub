"""Pestaña Apariencia de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from typing import Any

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ui.theme import TEXT_MUTED

import logging

logger = logging.getLogger("ui.settings_dialog")

class AppearanceTabMixin(SettingsHostAttrs):
    def _build_appearance_tab(self) -> None:
        self._appearance_tab = QWidget()
        layout = QVBoxLayout(self._appearance_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Tema oscuro y densidad de la interfaz. "
            "Se aplica al momento y se guarda en la configuración."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName("Tema visual")
        for label, value in self._THEME_LABELS:
            self.theme_combo.addItem(label, value)
        self.theme_combo.setToolTip("Oscuro u oscuro de alto contraste")
        self.theme_combo.currentIndexChanged.connect(self._on_appearance_changed)
        form.addRow("Tema:", self.theme_combo)

        self.density_combo = QComboBox()
        self.density_combo.setAccessibleName("Densidad de interfaz")
        for label, value in self._DENSITY_LABELS:
            self.density_combo.addItem(label, value)
        self.density_combo.setToolTip("Cómoda o compacta")
        self.density_combo.currentIndexChanged.connect(self._on_appearance_changed)
        form.addRow("Densidad:", self.density_combo)

        layout.addLayout(form)

        self.appearance_status = QLabel("")
        self.appearance_status.setWordWrap(True)
        self.appearance_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.appearance_status)
        layout.addStretch(1)

    def _on_appearance_changed(self) -> None:
        theme = self._combo_value(
            getattr(self, "theme_combo", None), "dark"
        )
        density = self._combo_value(
            getattr(self, "density_combo", None), "comfortable"
        )
        try:
            from core.config import sanitize_ui_settings, update_config

            theme, density = sanitize_ui_settings(
                {"theme": theme, "density": density}
            )
            fresh, _res = update_config(
                lambda c: (c.setdefault("ui", {}).update(
                    {"theme": theme, "density": density}
                ) if isinstance(c.get("ui"), dict)
                    else c.__setitem__("ui", {"theme": theme,
                                              "density": density}))
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_appearance.py:_on_appearance_changed fallo ignorado: %r", exc)
            self.appearance_status.setText(
                "No se pudo guardar la apariencia. "
                "Se mantiene el último valor guardado."
            )
            self.refresh()
            return
        self._emit_fresh(fresh)
        self._apply_appearance_live(theme, density)
        self._block_signals(True)
        try:
            self._select_combo_value(self.theme_combo, theme)
            self._select_combo_value(self.density_combo, density)
        finally:
            self._block_signals(False)
        try:
            self.appearance_status.setText(
                f"Apariencia aplicada: {theme}, {density}."
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_appearance.py:_on_appearance_changed fallo ignorado: %r", exc)

    @staticmethod
    def _apply_appearance_live(theme: str, density: str) -> None:
        """Aplica el tema a la app en ejecución (best-effort)."""
        try:
            from ui.theme import apply_theme

            app = QApplication.instance()
            if isinstance(app, QApplication):
                apply_theme(app, theme, density)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_appearance.py:_apply_appearance_live fallo ignorado: %r", exc)

    def _refresh_appearance_from_config(self, cfg: dict[str, Any]) -> None:
        # Fase 4: apariencia saneada (tema oscuro / densidad).
        try:
            from core.config import sanitize_ui_settings

            theme, density = sanitize_ui_settings(cfg.get("ui"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_appearance.py:_refresh_appearance_from_config fallo ignorado: %r", exc)
            theme, density = "dark", "comfortable"
        self._select_combo_value(self.theme_combo, theme)
        self._select_combo_value(self.density_combo, density)
