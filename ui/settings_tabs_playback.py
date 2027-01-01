"""Pestaña Reproducción de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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

#: Idiomas ofrecidos para las pistas preferidas (código -> etiqueta).
_TRACK_LANGUAGE_ITEMS = (
    ("Español", "es"),
    ("Inglés", "en"),
    ("Francés", "fr"),
    ("Alemán", "de"),
    ("Italiano", "it"),
    ("Portugués", "pt"),
)


class PlaybackTabMixin(SettingsHostAttrs):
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

        # -- Vídeo y episodios -------------------------------------------
        video_group = QGroupBox("Vídeo y episodios")
        video_layout = QVBoxLayout(video_group)
        video_layout.setSpacing(8)
        layout.addWidget(video_group)

        self.chk_autoplay_next = QCheckBox(
            "Reproducir automáticamente el siguiente episodio"
        )
        self.chk_autoplay_next.setToolTip(
            "Al terminar un capítulo de una serie, cuenta atrás y "
            "reproduce el siguiente. Se puede cancelar."
        )
        self.chk_autoplay_next.toggled.connect(self._on_autoplay_next_toggled)
        video_layout.addWidget(self.chk_autoplay_next)

        countdown_row = QHBoxLayout()
        countdown_row.setSpacing(8)
        countdown_row.addWidget(
            QLabel("Cuenta atrás antes del siguiente episodio:"))
        self.spin_autoplay_countdown = QSpinBox()
        self.spin_autoplay_countdown.setMinimum(0)
        self.spin_autoplay_countdown.setMaximum(30)
        self.spin_autoplay_countdown.setSuffix(" s")
        self.spin_autoplay_countdown.setAccessibleName(
            "Cuenta atrás del siguiente episodio en segundos")
        self.spin_autoplay_countdown.setToolTip(
            "Segundos de espera antes de reproducir el siguiente "
            "episodio. 0 = inmediato, sin cuenta atrás."
        )
        try:
            self.spin_autoplay_countdown.valueChanged.connect(
                self._on_autoplay_countdown_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        countdown_row.addWidget(self.spin_autoplay_countdown, 1)
        countdown_wrap = QWidget()
        countdown_wrap.setLayout(countdown_row)
        video_layout.addWidget(countdown_wrap)

        self.chk_video_resume = QCheckBox(
            "Reanudar los vídeos donde se dejaron"
        )
        self.chk_video_resume.setToolTip(
            "Películas y episodios continúan en la posición guardada. "
            "Si está desactivado, cada vídeo empieza desde el principio."
        )
        self.chk_video_resume.toggled.connect(self._on_video_resume_toggled)
        video_layout.addWidget(self.chk_video_resume)

        finished_row = QHBoxLayout()
        finished_row.setSpacing(8)
        finished_row.addWidget(QLabel("Considerar terminado al llegar al:"))
        self.combo_finished_threshold = QComboBox()
        self.combo_finished_threshold.setAccessibleName(
            "Porcentaje para considerar un vídeo terminado")
        self.combo_finished_threshold.setToolTip(
            "Al reabrir algo ya visto en este porcentaje, se reinicia "
            "desde el principio en vez de reanudar."
        )
        self.combo_finished_threshold.addItem("90 %", 90)
        self.combo_finished_threshold.addItem("95 %", 95)
        self.combo_finished_threshold.addItem("98 %", 98)
        self.combo_finished_threshold.addItem("100 % (hasta el final)", 100)
        try:
            self.combo_finished_threshold.currentIndexChanged.connect(
                self._on_finished_threshold_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        finished_row.addWidget(self.combo_finished_threshold, 1)
        finished_wrap = QWidget()
        finished_wrap.setLayout(finished_row)
        video_layout.addWidget(finished_wrap)

        skip_row = QHBoxLayout()
        skip_row.setSpacing(8)
        skip_row.addWidget(QLabel("Salto rápido (botones ± y teclas ←/→):"))
        self.combo_skip_interval = QComboBox()
        self.combo_skip_interval.setAccessibleName(
            "Intervalo del salto rápido en segundos")
        self.combo_skip_interval.setToolTip(
            "Segundos que avanzan o retroceden los botones ±20 s del "
            "reproductor y las teclas ←/→."
        )
        for _secs in (5, 10, 20, 30, 60):
            self.combo_skip_interval.addItem(f"{_secs} segundos", _secs)
        try:
            self.combo_skip_interval.currentIndexChanged.connect(
                self._on_skip_interval_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        skip_row.addWidget(self.combo_skip_interval, 1)
        skip_wrap = QWidget()
        skip_wrap.setLayout(skip_row)
        video_layout.addWidget(skip_wrap)

        # -- Música --------------------------------------------------------
        music_group = QGroupBox("Música")
        music_layout = QVBoxLayout(music_group)
        music_layout.setSpacing(8)
        layout.addWidget(music_group)

        music_layout.addWidget(
            self._make_info_label(
                "La mini-barra sigue sonando en todas las pestañas; al "
                "terminar una canción suena la siguiente de la cola. "
                "Las canciones empiezan desde el principio salvo que "
                "actives la reanudación."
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
        music_layout.addWidget(self.chk_music_mini)

        self.chk_music_shuffle = QCheckBox(
            "Reproducir la cola musical en orden aleatorio"
        )
        self.chk_music_shuffle.setToolTip(
            "Aleatorio sobre la cola actual (álbum/carpeta/artista). "
            "Se puede cambiar en caliente desde la mini-barra."
        )
        self.chk_music_shuffle.toggled.connect(self._on_music_shuffle_toggled)
        music_layout.addWidget(self.chk_music_shuffle)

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
        music_layout.addWidget(repeat_wrap)

        self.chk_music_resume = QCheckBox(
            "Reanudar las canciones donde se dejaron"
        )
        self.chk_music_resume.setToolTip(
            "Si está desactivado (por defecto), cada canción empieza "
            "desde 0:00, como en los reproductores de música habituales."
        )
        self.chk_music_resume.toggled.connect(self._on_music_resume_toggled)
        music_layout.addWidget(self.chk_music_resume)

        self.chk_music_ambient = QCheckBox(
            "Tinte ambiental según la carátula (reproductor y mini-barra)"
        )
        self.chk_music_ambient.setToolTip(
            "Tiñe sutilmente el fondo del reproductor y el borde de la "
            "mini-barra con el color dominante de la carátula actual."
        )
        self.chk_music_ambient.toggled.connect(self._on_music_ambient_toggled)
        music_layout.addWidget(self.chk_music_ambient)

        layout.addWidget(self._build_scrobble_group())

        # -- Pantalla y sistema --------------------------------------------
        screen_group = QGroupBox("Pantalla y sistema")
        screen_layout = QVBoxLayout(screen_group)
        screen_layout.setSpacing(8)
        layout.addWidget(screen_group)

        self.chk_player_pip = QCheckBox(
            "Mostrar miniatura flotante de vídeo al minimizar u ocultar la ventana"
        )
        self.chk_player_pip.setToolTip(
            "Si hay un vídeo en reproducción, al minimizar la ventana "
            "(o cerrarla a la bandeja) queda una miniatura flotante "
            "siempre visible con la imagen. Arrástrala para moverla; "
            "pulsa ⤢ para volver. La música no abre flotante: seguir "
            "sonando minimizada, y su mini-vista es el modo compacto "
            "(botón «—» con música activa)."
        )
        self.chk_player_pip.toggled.connect(self._on_player_pip_toggled)
        screen_layout.addWidget(self.chk_player_pip)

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
        screen_layout.addWidget(self.chk_mouse_led_off)

        idle_row = QHBoxLayout()
        idle_row.setSpacing(8)
        idle_row.addWidget(QLabel("Impedir bloqueo/suspensión del equipo:"))
        self.combo_idle_inhibit = QComboBox()
        self.combo_idle_inhibit.setAccessibleName(
            "Modo de inhibición de bloqueo/suspensión")
        self.combo_idle_inhibit.setToolTip(
            "Solo en pantalla completa: comportamiento habitual. "
            "También al reproducir: inhibe igualmente en modo embebido. "
            "Nunca: el salvapantallas puede bloquear durante la "
            "reproducción."
        )
        self.combo_idle_inhibit.addItem("Solo en pantalla completa", "fullscreen")
        self.combo_idle_inhibit.addItem("También al reproducir", "playing")
        self.combo_idle_inhibit.addItem("Nunca", "never")
        try:
            self.combo_idle_inhibit.currentIndexChanged.connect(
                self._on_idle_inhibit_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        idle_row.addWidget(self.combo_idle_inhibit, 1)
        idle_wrap = QWidget()
        idle_wrap.setLayout(idle_row)
        screen_layout.addWidget(idle_wrap)

        # -- Audio ---------------------------------------------------------
        audio_group = QGroupBox("Audio")
        audio_layout = QVBoxLayout(audio_group)
        audio_layout.setSpacing(8)
        layout.addWidget(audio_group)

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
        audio_layout.addWidget(audio_wrap)

        volume_row = QHBoxLayout()
        volume_row.setSpacing(8)
        volume_row.addWidget(QLabel("Volumen al abrir el reproductor:"))
        self.spin_volume_initial = QSpinBox()
        self.spin_volume_initial.setMinimum(0)
        self.spin_volume_initial.setMaximum(200)
        self.spin_volume_initial.setSuffix(" %")
        self.spin_volume_initial.setAccessibleName(
            "Volumen inicial del reproductor")
        self.spin_volume_initial.setToolTip(
            "Volumen con el que arranca cada reproducción (0-200 %; "
            "por encima de 100 solo amplifica en Linux/PipeWire). "
            "El slider del reproductor guarda el último nivel usado."
        )
        try:
            self.spin_volume_initial.valueChanged.connect(
                self._on_volume_initial_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        volume_row.addWidget(self.spin_volume_initial, 1)
        volume_wrap = QWidget()
        volume_wrap.setLayout(volume_row)
        audio_layout.addWidget(volume_wrap)

        audio_lang_row = QHBoxLayout()
        audio_lang_row.setSpacing(8)
        audio_lang_row.addWidget(QLabel("Idioma preferido del audio:"))
        self.combo_audio_language = QComboBox()
        self.combo_audio_language.setAccessibleName(
            "Idioma preferido de la pista de audio")
        self.combo_audio_language.setToolTip(
            "Al cargar un vídeo se activa la primera pista de audio en "
            "este idioma si existe. Automático respeta el orden del "
            "archivo."
        )
        self.combo_audio_language.addItem("Automático (según el archivo)", "")
        for _label, _code in _TRACK_LANGUAGE_ITEMS:
            self.combo_audio_language.addItem(_label, _code)
        try:
            self.combo_audio_language.currentIndexChanged.connect(
                self._on_audio_language_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        audio_lang_row.addWidget(self.combo_audio_language, 1)
        audio_lang_wrap = QWidget()
        audio_lang_wrap.setLayout(audio_lang_row)
        audio_layout.addWidget(audio_lang_wrap)

        subs_row = QHBoxLayout()
        subs_row.setSpacing(8)
        subs_row.addWidget(QLabel("Subtítulos:"))
        self.combo_subtitle_preference = QComboBox()
        self.combo_subtitle_preference.setAccessibleName(
            "Preferencia de subtítulos")
        self.combo_subtitle_preference.setToolTip(
            "Al cargar un vídeo: Automático respeta el archivo; Nunca "
            "los desactiva siempre; un idioma activa la primera pista "
            "de subtítulos en ese idioma si existe."
        )
        self.combo_subtitle_preference.addItem(
            "Automático (según el archivo)", "auto")
        self.combo_subtitle_preference.addItem("Nunca mostrar subtítulos", "off")
        for _label, _code in _TRACK_LANGUAGE_ITEMS:
            self.combo_subtitle_preference.addItem(_label, _code)
        try:
            self.combo_subtitle_preference.currentIndexChanged.connect(
                self._on_subtitle_preference_changed
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_playback.py:_build_playback_tab fallo ignorado: %r", exc)
        subs_row.addWidget(self.combo_subtitle_preference, 1)
        subs_wrap = QWidget()
        subs_wrap.setLayout(subs_row)
        audio_layout.addWidget(subs_wrap)

        audio_layout.addWidget(
            self._make_info_label(
                "La salida de audio también puede cambiarse desde el menú "
                "de controles del reproductor. «Sistema» sigue la salida "
                "predeterminada del equipo."
            )
        )

        diag_row = QHBoxLayout()
        diag_row.setSpacing(8)
        diag_row.addWidget(QLabel("¿Problemas con el vídeo?"))
        self.btn_player_diagnostics = QPushButton("Copiar diagnóstico")
        self.btn_player_diagnostics.setAccessibleName(
            "Copiar diagnóstico del reproductor")
        self.btn_player_diagnostics.setToolTip(
            "Copia backend, plataforma, salida de audio y último error "
            "del reproductor (sin rutas) para adjuntar a un informe")
        self.btn_player_diagnostics.clicked.connect(
            self._on_copy_playback_diagnostics)
        diag_row.addWidget(self.btn_player_diagnostics, 1)
        diag_wrap = QWidget()
        diag_wrap.setLayout(diag_row)
        audio_layout.addWidget(diag_wrap)

        self.playback_status = self._make_status_label()
        layout.addWidget(self.playback_status)
        layout.addStretch(1)

    @staticmethod
    def _combo_int_value(combo: Any, fallback: int) -> int:
        """Lee el dato entero de un combo (``currentData``); fallback si no."""
        try:
            if combo is not None:
                data = combo.currentData()
                if isinstance(data, bool):
                    return fallback
                return int(data)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/settings_tabs_playback.py:_combo_int_value ignorado: %r", exc)
        return fallback

    def _on_copy_playback_diagnostics(self) -> None:
        """Copia el diagnóstico del reproductor al portapapeles."""
        try:
            text = ""
            try:
                player = getattr(
                    getattr(self, "_ocio", None), "_player_widget", None)
                getter = getattr(player, "playback_diagnostics_text", None)
                if callable(getter):
                    text = str(getter() or "")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: texto genérico
                logger.debug(
                    "ui/settings_tabs_playback.py:_on_copy_playback_diagnostics fallo ignorado: %r", exc)
            if not text:
                try:
                    from core.playback_diagnostics import build_playback_diagnostics
                    from PySide6.QtCore import qVersion
                    from PySide6.QtGui import QGuiApplication

                    text = build_playback_diagnostics(
                        qt_version=str(qVersion()),
                        platform=str(QGuiApplication.platformName() or ""),
                        backend="QtMultimedia (reproductor aún no creado)",
                        screens=len(QGuiApplication.screens() or []),
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: texto mínimo
                    logger.debug(
                        "ui/settings_tabs_playback.py:_on_copy_playback_diagnostics genérico fallo ignorado: %r", exc)
                    text = "Diagnóstico del reproductor no disponible."
            try:
                from PySide6.QtWidgets import QApplication

                QApplication.clipboard().setText(text)
            except Exception as exc:  # noqa: BLE001 - sin portapapeles si falla
                logger.debug(
                    "ui/settings_tabs_playback.py:_on_copy_playback_diagnostics portapapeles fallo ignorado: %r", exc)
                return
            status = getattr(self, "playback_status", None)
            if status is not None:
                status.setText("Diagnóstico del reproductor copiado.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el botón no rompe
            logger.debug(
                "ui/settings_tabs_playback.py:_on_copy_playback_diagnostics fallo ignorado: %r", exc)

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
        try:
            spin = getattr(self, "spin_autoplay_countdown", None)
            if spin is not None:
                spin.setEnabled(bool(checked))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/settings_tabs_playback.py:_on_autoplay_next_toggled spin "
                "ignorado: %r", exc)
        if not self._save_media(autoplay_next=bool(checked)):
            self.refresh()

    def _on_autoplay_countdown_changed(self, value: int) -> None:
        if not self._save_media(autoplay_countdown_seconds=int(value)):
            self.refresh()

    def _on_video_resume_toggled(self, checked: bool) -> None:
        if not self._save_media(video_resume=bool(checked)):
            self.refresh()

    def _on_finished_threshold_changed(self, *_args: object) -> None:
        value = self._combo_int_value(
            getattr(self, "combo_finished_threshold", None), 95)
        if not self._save_media(finished_threshold_percent=int(value)):
            self.refresh()

    def _on_skip_interval_changed(self, *_args: object) -> None:
        value = self._combo_int_value(
            getattr(self, "combo_skip_interval", None), 20)
        if not self._save_media(skip_interval_seconds=int(value)):
            self.refresh()

    def _on_idle_inhibit_changed(self, *_args: object) -> None:
        value = self._combo_value(
            getattr(self, "combo_idle_inhibit", None), "fullscreen")
        if not self._save_media(idle_inhibit_mode=str(value)):
            self.refresh()

    def _on_volume_initial_changed(self, value: int) -> None:
        if not self._save_media(volume=int(value)):
            self.refresh()

    def _on_audio_language_changed(self, *_args: object) -> None:
        value = self._combo_value(
            getattr(self, "combo_audio_language", None), "")
        if not self._save_media(audio_language=str(value)):
            self.refresh()

    def _on_subtitle_preference_changed(self, *_args: object) -> None:
        value = self._combo_value(
            getattr(self, "combo_subtitle_preference", None), "auto")
        if not self._save_media(subtitle_preference=str(value)):
            self.refresh()

    def _on_mouse_led_off_toggled(self, checked: bool) -> None:
        if not self._save_media(mouse_led_off_in_fullscreen=bool(checked)):
            self.refresh()

    def _on_player_pip_toggled(self, checked: bool) -> None:
        if not self._save_media(player_pip=bool(checked)):
            self.refresh()

    # -- Scrobbling (ListenBrainz) -------------------------------------
    # Espejo del grupo TMDB (Biblioteca): el token vive cifrado en la
    # bóveda vía ListenBrainzKeyStore; aquí solo se configura/valida.

    def _build_scrobble_group(self) -> QGroupBox:
        """Grupo «Scrobbling»: token de ListenBrainz en la bóveda."""
        group = QGroupBox("Scrobbling (ListenBrainz)")
        glayout = QVBoxLayout(group)
        glayout.setSpacing(8)
        glayout.addWidget(
            self._make_info_label(
                "Envía lo que escuchas a tu cuenta de ListenBrainz "
                "(historial y estadísticas). El token se guarda cifrado "
                "en la bóveda y nunca se muestra. En listenbrainz.org "
                "está en tu perfil («User Settings → API Tokens»)."
            )
        )
        row = QHBoxLayout()
        row.setSpacing(8)
        self.scrobble_status_label = QLabel("Sin configurar.")
        self.scrobble_status_label.setObjectName("muted")
        self.scrobble_status_label.setWordWrap(True)
        row.addWidget(self.scrobble_status_label, 1)
        self.btn_scrobble_retry = QPushButton("Reintentar")
        self.btn_scrobble_retry.setToolTip(
            "Vuelve a consultar si hay token de ListenBrainz en la bóveda.")
        self.btn_scrobble_retry.clicked.connect(self.refresh_scrobble_status)
        row.addWidget(self.btn_scrobble_retry)
        glayout.addLayout(row)
        self.scrobble_locked_note = self._make_info_label(
            "Desbloquea la bóveda (pestaña Bóveda) para configurar "
            "o eliminar el token de ListenBrainz."
        )
        glayout.addWidget(self.scrobble_locked_note)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_scrobble_save = QPushButton("Configurar token")
        self.btn_scrobble_save.setObjectName("primaryButton")
        self.btn_scrobble_save.setToolTip(
            "Guarda tu token de ListenBrainz solo en la bóveda cifrada.")
        self.btn_scrobble_save.clicked.connect(self._on_scrobble_save)
        actions.addWidget(self.btn_scrobble_save)
        self.btn_scrobble_delete = QPushButton("Eliminar token")
        self.btn_scrobble_delete.setObjectName("dangerButton")
        self.btn_scrobble_delete.setToolTip(
            "Elimina el token de ListenBrainz de la bóveda.")
        self.btn_scrobble_delete.clicked.connect(self._on_scrobble_delete)
        actions.addWidget(self.btn_scrobble_delete)
        actions.addStretch(1)
        glayout.addLayout(actions)
        try:
            self.refresh_scrobble_status()
        except Exception as exc:  # noqa: BLE001 - el grupo se construye igual
            logger.debug("ui/settings_tabs_playback.py: fallo ignorado %r", exc)
        return group

    def refresh_scrobble_status(self) -> None:
        """Pinta el estado del token (bloqueada / sin token / configurado)."""
        try:
            store = getattr(self, "_scrobble_store", None)
            locked = store is None or not getattr(store, "is_available", False)
            has = False
            if not locked:
                try:
                    has = bool(store is not None and store.has_token())
                except Exception:  # noqa: BLE001 - bloqueada a mitad de lectura
                    locked = True
            user = str(getattr(self, "_scrobble_user", "") or "")
            if locked:
                self.scrobble_status_label.setText(
                    "Bóveda bloqueada: el scrobbling no puede configurarse.")
                self.scrobble_locked_note.setVisible(True)
                self.btn_scrobble_save.setEnabled(False)
                self.btn_scrobble_delete.setEnabled(False)
            elif has:
                self.scrobble_status_label.setText(
                    f"Configurado{f' como {user}' if user else ''}: "
                    "lo que escuches se enviará a ListenBrainz.")
                self.scrobble_locked_note.setVisible(False)
                self.btn_scrobble_save.setEnabled(True)
                self.btn_scrobble_delete.setEnabled(True)
            else:
                self.scrobble_status_label.setText(
                    "Sin token: el scrobbling está desactivado.")
                self.scrobble_locked_note.setVisible(False)
                self.btn_scrobble_save.setEnabled(True)
                self.btn_scrobble_delete.setEnabled(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza al pintar
            logger.debug(
                "ui/settings_tabs_playback.py:refresh_scrobble_status "
                "fallo ignorado: %r", exc)

    def _scrobble_store_or_none(self):  # type: ignore[no-untyped-def]
        return getattr(self, "_scrobble_store", None)

    def _on_scrobble_save(self) -> None:
        """Configura/sustituye el token (valida formato y, si hay red, el token)."""
        try:
            store = self._scrobble_store_or_none()
            if store is None or not getattr(store, "is_available", False):
                return
            from ui.vault_dialogs import TmdbKeyInputDialog

            dialog = TmdbKeyInputDialog(
                self._qwidget(),
                title="Configurar token de ListenBrainz",
                field_label="Token de ListenBrainz",
                placeholder="Pega aquí tu token de ListenBrainz",
                info_text=(
                    "El token se guarda solo en la bóveda cifrada. "
                    "Está en listenbrainz.org, en tu perfil "
                    "(«User Settings → API Tokens»)."
                ),
            )
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            token = dialog.key()
            if not token:
                return
            from core.scrobbler import validate_listenbrainz_token

            valid, detail = validate_listenbrainz_token(token)
            if not valid and "no reconoce" in detail:
                QMessageBox.warning(
                    self._qwidget(), "Scrobbling",
                    "ListenBrainz no reconoce este token; no se ha guardado.")
                return
            store.set_token(token)
            self._scrobble_user = detail if valid else ""
            if not valid:
                QMessageBox.information(
                    self._qwidget(), "Scrobbling",
                    "Token guardado, pero no se pudo verificar ahora "
                    f"({detail}). Se reintentará al enviar.")
            self.refresh_scrobble_status()
        except Exception as exc:  # noqa: BLE001 - nunca lanza al usuario
            logger.debug(
                "ui/settings_tabs_playback.py:_on_scrobble_save fallo "
                "ignorado: %r", exc)
            try:
                QMessageBox.warning(
                    self._qwidget(), "Scrobbling",
                    "No se pudo guardar el token en la bóveda.")
            except Exception as exc:  # noqa: BLE001 - diálogo muerto: silencio
                logger.debug("ui/settings_tabs_playback.py: fallo ignorado %r", exc)

    def _on_scrobble_delete(self) -> None:
        """Elimina el token de la bóveda (con confirmación)."""
        try:
            store = self._scrobble_store_or_none()
            if store is None or not getattr(store, "is_available", False):
                return
            answer = QMessageBox.question(
                self._qwidget(), "Scrobbling",
                "¿Eliminar el token de ListenBrainz de la bóveda?\n"
                "Dejará de enviarse lo que escuchas; tu historial en "
                "ListenBrainz no se borra.",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            store.delete_token()
            self._scrobble_user = ""
            self.refresh_scrobble_status()
        except Exception as exc:  # noqa: BLE001 - nunca lanza al usuario
            logger.debug(
                "ui/settings_tabs_playback.py:_on_scrobble_delete fallo "
                "ignorado: %r", exc)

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
            "chk_video_resume", "spin_autoplay_countdown",
            "combo_finished_threshold", "combo_skip_interval",
            "combo_idle_inhibit", "spin_volume_initial",
            "combo_audio_language", "combo_subtitle_preference",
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
        # Nuevas preferencias de vídeo/audio (A–G): defaults = histórico.
        try:
            from core.config import (
                sanitize_autoplay_countdown,
                sanitize_finished_threshold,
                sanitize_idle_inhibit_mode,
                sanitize_player_volume,
                sanitize_skip_interval,
                sanitize_subtitle_preference,
                sanitize_track_language,
                sanitize_video_resume,
            )

            _video_resume = sanitize_video_resume(media.get("video_resume"))
            _countdown = sanitize_autoplay_countdown(
                media.get("autoplay_countdown_seconds"))
            _skip = sanitize_skip_interval(media.get("skip_interval_seconds"))
            _finished = sanitize_finished_threshold(
                media.get("finished_threshold_percent"))
            _idle_mode = sanitize_idle_inhibit_mode(
                media.get("idle_inhibit_mode"))
            _audio_lang = sanitize_track_language(media.get("audio_language"))
            _subs_pref = sanitize_subtitle_preference(
                media.get("subtitle_preference"))
            _volume = sanitize_player_volume(media.get("volume"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/settings_tabs_playback.py:_refresh_playback_from_config "
                "preferencias ignoradas: %r", exc)
            _video_resume, _countdown, _skip, _finished = True, 8, 20, 95
            _idle_mode, _audio_lang, _subs_pref, _volume = (
                "fullscreen", "", "auto", 70)
        for _control, _value in (
            (getattr(self, "chk_video_resume", None), bool(_video_resume)),
        ):
            try:
                if _control is not None:
                    _control.setChecked(_value)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug(
                    "ui/settings_tabs_playback.py:_refresh_playback_from_config "
                    "ignorado: %r", exc)
        try:
            spin = getattr(self, "spin_autoplay_countdown", None)
            if spin is not None:
                spin.setValue(int(_countdown))
                spin.setEnabled(bool(autoplay))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/settings_tabs_playback.py:_refresh_playback_from_config "
                "cuenta atrás ignorada: %r", exc)
        for _combo, _data in (
            (getattr(self, "combo_finished_threshold", None), int(_finished)),
            (getattr(self, "combo_skip_interval", None), int(_skip)),
            (getattr(self, "combo_idle_inhibit", None), str(_idle_mode)),
            (getattr(self, "combo_audio_language", None), str(_audio_lang)),
            (getattr(self, "combo_subtitle_preference", None), str(_subs_pref)),
        ):
            try:
                if _combo is not None:
                    self._select_combo_value(_combo, _data)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug(
                    "ui/settings_tabs_playback.py:_refresh_playback_from_config "
                    "combo ignorado: %r", exc)
        try:
            spin_vol = getattr(self, "spin_volume_initial", None)
            if spin_vol is not None:
                spin_vol.setValue(int(_volume))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/settings_tabs_playback.py:_refresh_playback_from_config "
                "volumen ignorado: %r", exc)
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
            music_mini, music_shuffle, music_repeat, music_resume, music_ambient = \
                (True, False, "off", False, True)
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
