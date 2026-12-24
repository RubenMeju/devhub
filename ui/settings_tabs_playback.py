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

        self.chk_mouse_led_off = QCheckBox(
            "Apagar el LED del ratón en pantalla completa"
        )
        self.chk_mouse_led_off.setToolTip(
            "Solo Logitech G203 (Prodigy/Lightsync): apaga su LED al "
            "entrar en pantalla completa reproduciendo o en pausa y lo "
            "restaura al salir. En Linux, la primera vez puede pedir la "
            "contraseña del sistema una vez para instalar la regla de "
            "permiso del dispositivo."
        )
        self.chk_mouse_led_off.toggled.connect(self._on_mouse_led_off_toggled)
        layout.addWidget(self.chk_mouse_led_off)

        self.chk_player_pip = QCheckBox(
            "Mostrar miniatura flotante al minimizar u ocultar la ventana"
        )
        self.chk_player_pip.setToolTip(
            "Si hay un vídeo o música en reproducción, al minimizar la "
            "ventana (o cerrarla a la bandeja) queda una miniatura "
            "flotante siempre visible con la imagen o el reproductor "
            "musical. Arrástrala para moverla; pulsa ⤢ para volver."
        )
        self.chk_player_pip.toggled.connect(self._on_player_pip_toggled)
        layout.addWidget(self.chk_player_pip)

        layout.addWidget(
            self._make_info_label(
                "Música (Ocio): la mini-barra sigue sonando en todas las "
                "pestañas; al terminar una canción suena la siguiente de "
                "la cola. Las canciones empiezan desde el principio "
                "salvo que actives la reanudación."
            )
        )
        self.chk_music_mini = QCheckBox(
            "Mostrar mini-reproductor musical en todas las pestañas"
        )
        self.chk_music_mini.setToolTip(
            "Barra inferior con carátula, controles y cola mientras "
            "suena música, visible también en Dashboard y Bóveda."
        )
        self.chk_music_mini.toggled.connect(self._on_music_mini_toggled)
        layout.addWidget(self.chk_music_mini)

        self.chk_music_shuffle = QCheckBox(
            "Reproducir la cola musical en orden aleatorio"
        )
        self.chk_music_shuffle.setToolTip(
            "Aleatorio sobre la cola actual (álbum/carpeta/artista). "
            "Se puede cambiar en caliente desde la mini-barra."
        )
        self.chk_music_shuffle.toggled.connect(self._on_music_shuffle_toggled)
        layout.addWidget(self.chk_music_shuffle)

        repeat_row = QHBoxLayout()
        repeat_row.setSpacing(8)
        repeat_row.addWidget(QLabel("Al terminar la cola musical:"))
        self.combo_music_repeat = QComboBox()
        self.combo_music_repeat.setAccessibleName("Repetir cola musical")
        self.combo_music_repeat.setToolTip(
            "Desactivado: la cola se detiene al final. Toda la cola: "
            "vuelve a empezar. Esta canción: repite el tema actual."
        )
        self.combo_music_repeat.addItem("Detener", "off")
        self.combo_music_repeat.addItem("Repetir toda la cola", "all")
        self.combo_music_repeat.addItem("Repetir esta canción", "one")
        try:
            self.combo_music_repeat.currentIndexChanged.connect(
                self._on_music_repeat_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        repeat_row.addWidget(self.combo_music_repeat, 1)
        repeat_wrap = QWidget()
        repeat_wrap.setLayout(repeat_row)
        layout.addWidget(repeat_wrap)

        self.chk_music_resume = QCheckBox(
            "Reanudar las canciones donde se dejaron"
        )
        self.chk_music_resume.setToolTip(
            "Si está desactivado (por defecto), cada canción empieza "
            "desde 0:00, como en los reproductores de música habituales."
        )
        self.chk_music_resume.toggled.connect(self._on_music_resume_toggled)
        layout.addWidget(self.chk_music_resume)

        self.chk_music_ambient = QCheckBox(
            "Tinte ambiental según la carátula (reproductor y mini-barra)"
        )
        self.chk_music_ambient.setToolTip(
            "Tiñe sutilmente el fondo del reproductor y el borde de la "
            "mini-barra con el color dominante de la carátula actual."
        )
        self.chk_music_ambient.toggled.connect(self._on_music_ambient_toggled)
        layout.addWidget(self.chk_music_ambient)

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

    def _on_mouse_led_off_toggled(self, checked: bool) -> None:
        if not self._save_media(mouse_led_off_in_fullscreen=bool(checked)):
            self.refresh()

    def _on_player_pip_toggled(self, checked: bool) -> None:
        if not self._save_media(player_pip=bool(checked)):
            self.refresh()

    def _on_music_mini_toggled(self, checked: bool) -> None:
        if not self._save_media(music_mini_player=bool(checked)):
            self.refresh()

    def _on_music_shuffle_toggled(self, checked: bool) -> None:
        if not self._save_media(music_shuffle=bool(checked)):
            self.refresh()

    def _on_music_repeat_changed(self, *_args: object) -> None:
        value = self._combo_value(
            getattr(self, "combo_music_repeat", None), "off"
        )
        if not self._save_media(music_repeat=str(value)):
            self.refresh()

    def _on_music_resume_toggled(self, checked: bool) -> None:
        if not self._save_media(music_resume=bool(checked)):
            self.refresh()

    def _on_music_ambient_toggled(self, checked: bool) -> None:
        if not self._save_media(music_ambient=bool(checked)):
            self.refresh()

    def _refresh_playback_from_config(self, cfg: dict[str, Any]) -> None:
        media = cfg.get("media")
        if not isinstance(media, dict):
            media = {}
        # Refrescar NO debe guardar: bloquear señales de los controles
        # (setChecked/programático emitiría toggled y persistiría un
        # valor no elegido por el usuario). Se desbloquea al final.
        _blocked_controls: list[Any] = []
        for _name in (
            "chk_autoplay_next", "chk_mouse_led_off", "chk_player_pip",
            "chk_music_mini",
            "chk_music_shuffle", "combo_music_repeat", "chk_music_resume",
            "chk_music_ambient",
        ):
            _control = getattr(self, _name, None)
            if _control is not None:
                try:
                    _control.blockSignals(True)
                    _blocked_controls.append(_control)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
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
            from core.config import sanitize_mouse_led_off_in_fullscreen

            mouse_led_off = sanitize_mouse_led_off_in_fullscreen(
                media.get("mouse_led_off_in_fullscreen")
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
            mouse_led_off = True
        self.chk_mouse_led_off.setChecked(bool(mouse_led_off))
        try:
            from core.config import sanitize_player_pip

            player_pip = sanitize_player_pip(media.get("player_pip"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
            player_pip = True
        try:
            self.chk_player_pip.setChecked(bool(player_pip))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
        try:
            from core.config import (
                sanitize_music_ambient,
                sanitize_music_mini_player,
                sanitize_music_repeat,
                sanitize_music_resume,
                sanitize_music_shuffle,
            )

            music_mini = sanitize_music_mini_player(
                media.get("music_mini_player"))
            music_shuffle = sanitize_music_shuffle(
                media.get("music_shuffle"))
            music_repeat = sanitize_music_repeat(
                media.get("music_repeat"))
            music_resume = sanitize_music_resume(
                media.get("music_resume"))
            music_ambient = sanitize_music_ambient(
                media.get("music_ambient"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
            music_mini, music_shuffle, music_repeat, music_resume, music_ambient = (
                True, False, "off", False, True)
        try:
            self.chk_music_mini.setChecked(bool(music_mini))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
        try:
            self.chk_music_shuffle.setChecked(bool(music_shuffle))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallo documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
        try:
            combo = getattr(self, "combo_music_repeat", None)
            if combo is not None:
                idx = combo.findData(music_repeat)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
        try:
            self.chk_music_resume.setChecked(bool(music_resume))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
        try:
            self.chk_music_ambient.setChecked(bool(music_ambient))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
        for _control in _blocked_controls:
            try:
                _control.blockSignals(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_playback.py:_refresh_playback_from_config fallo ignorado: %r", exc)
