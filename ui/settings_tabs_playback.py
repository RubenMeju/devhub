"""Pestaña Reproducción de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QWidget,
)


import logging

logger = logging.getLogger("ui.settings_dialog")

class PlaybackTabMixin:
    def _build_playback_tab(self) -> None:
        self._playback_tab = QWidget()
        layout = self._scrollable_content(self._playback_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Preferencias del reproductor integrado de Ocio. "
                "Los cambios se aplican y guardan al momento."
            )
        )

        self.chk_autoplay_next = QCheckBox(
            "Reproducir automáticamente el siguiente episodio"
        )
        self.chk_autoplay_next.setToolTip(
            "Al terminar un capítulo de una serie, cuenta atrás de 8 s "
            "y reproduce el siguiente. Se puede cancelar."
        )
        self.chk_autoplay_next.toggled.connect(self._on_autoplay_next_toggled)
        layout.addWidget(self.chk_autoplay_next)

        hist_row = QHBoxLayout()
        hist_row.addWidget(QLabel("Historial conservado:"))
        self.spin_history = QSpinBox()
        self.spin_history.setMinimum(10)
        self.spin_history.setMaximum(5000)
        self.spin_history.setSingleStep(10)
        self.spin_history.setToolTip(
            "Entradas del historial que se conservan (máx. 5000). "
            "La pestaña Historial las pagina de 50 en 50: este valor "
            "ya no recorta la vista en silencio."
        )
        self.spin_history.valueChanged.connect(self._on_history_limit_changed)
        hist_row.addWidget(self.spin_history)
        hist_row.addStretch(1)
        hist_wrap = QWidget()
        hist_wrap.setLayout(hist_row)
        layout.addWidget(hist_wrap)

        audio_row = QHBoxLayout()
        audio_row.setSpacing(8)
        audio_row.addWidget(QLabel("Salida de audio:"))
        self.combo_audio_output = QComboBox()
        self.combo_audio_output.setAccessibleName("Salida de audio del reproductor")
        self.combo_audio_output.setToolTip(
            "Salida predeterminada del sistema o un dispositivo concreto"
        )
        try:
            self.combo_audio_output.currentIndexChanged.connect(
                self._on_audio_output_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        audio_row.addWidget(self.combo_audio_output, 1)
        self.btn_audio_refresh = QPushButton("Actualizar")
        self.btn_audio_refresh.setToolTip(
            "Vuelve a detectar los dispositivos de audio conectados"
        )
        self.btn_audio_refresh.clicked.connect(self._refresh_audio_outputs)
        audio_row.addWidget(self.btn_audio_refresh)
        audio_wrap = QWidget()
        audio_wrap.setLayout(audio_row)
        layout.addWidget(audio_wrap)

        layout.addWidget(
            self._make_info_label(
                "La salida de audio también puede cambiarse desde el menú "
                "de controles del reproductor. «Sistema» sigue la salida "
                "predeterminada del equipo."
            )
        )

        self.playback_status = self._make_status_label()
        layout.addWidget(self.playback_status)
        layout.addStretch(1)

    def _populate_audio_outputs(self, preferred: str | None = None) -> None:
        """Rellena el combo con «Sistema» + dispositivos disponibles."""
        combo = getattr(self, "combo_audio_output", None)
        if combo is None:
            return
        try:
            from core.config import sanitize_audio_output

            wanted = sanitize_audio_output(preferred)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_populate_audio_outputs fallo ignorado: %r", exc)
            wanted = str(preferred or "default")
        entries: list[tuple[str, str]] = [("Sistema (predeterminado)", "default")]
        seen = {"default"}
        try:
            from PySide6.QtMultimedia import QMediaDevices
            from ui.player_helpers import audio_device_id_str, audio_device_label

            for dev in QMediaDevices.audioOutputs() or []:
                try:
                    if dev.isNull():
                        continue
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_playback.py:_populate_audio_outputs fallo ignorado: %r", exc)
                    continue
                dev_id = audio_device_id_str(dev)
                if not dev_id or dev_id in seen:
                    continue
                seen.add(dev_id)
                entries.append((audio_device_label(dev) or dev_id, dev_id))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_populate_audio_outputs fallo ignorado: %r", exc)
        if wanted not in seen:
            entries.append((f"{wanted} (no disponible)", wanted))
        try:
            combo.blockSignals(True)
            combo.clear()
            for label, value in entries:
                combo.addItem(label, value)
            self._select_combo_value(combo, wanted)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_populate_audio_outputs fallo ignorado: %r", exc)
        finally:
            try:
                combo.blockSignals(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_playback.py:_populate_audio_outputs fallo ignorado: %r", exc)

    def _refresh_audio_outputs(self) -> None:
        """Reenumera dispositivos conservando la elección actual."""
        current = "default"
        try:
            current = self._combo_value(
                getattr(self, "combo_audio_output", None), "default"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_audio_outputs fallo ignorado: %r", exc)
        self._populate_audio_outputs(current)
        try:
            self.playback_status.setText(
                "Dispositivos de audio actualizados."
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_audio_outputs fallo ignorado: %r", exc)

    def _on_audio_output_changed(self, *_args: object) -> None:
        pref = self._combo_value(
            getattr(self, "combo_audio_output", None), "default"
        )
        if not self._save_media(audio_output=pref):
            self.refresh()
            return
        try:
            label = self.combo_audio_output.currentText() or pref
            self.playback_status.setText(f"Salida de audio: {label}.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_on_audio_output_changed fallo ignorado: %r", exc)

    def _on_autoplay_next_toggled(self, checked: bool) -> None:
        if not self._save_media(autoplay_next=bool(checked)):
            self.refresh()

    def _on_history_limit_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_media(history_limit=int(value)):
            self.refresh()

    def _refresh_playback_from_config(self, cfg: dict[str, Any]) -> None:
        media = cfg.get("media")
        if not isinstance(media, dict):
            media = {}
        try:
            from core.config import sanitize_audio_output

            audio_pref = sanitize_audio_output(media.get("audio_output"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
            audio_pref = "default"
        self._populate_audio_outputs(audio_pref)
        try:
            from core.config import sanitize_autoplay_next

            autoplay = sanitize_autoplay_next(media.get("autoplay_next"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
            autoplay = True
        self.chk_autoplay_next.setChecked(bool(autoplay))
        try:
            self.spin_history.setValue(int(media.get("history_limit", 200)))
        except (TypeError, ValueError):
            self.spin_history.setValue(200)
