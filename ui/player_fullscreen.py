"""Subsistema de ``PlayerWidget`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.player_widget``: mismos metodos y
contratos; ``PlayerWidget`` compone este mixin y la API/
señales publicas no cambian.
"""

from __future__ import annotations

from ui.player_host import PlayerHostAttrs

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,
)

from ui.player_overlay import HIDE_DELAY_MS, TRACKED_PROP
from ui.player_helpers import (  # noqa: F401
    AUDIO_OUTPUT_DEFAULT,
    FS_FLASH_SUPPRESS_S,
    FS_WATCHDOG_RETRY_MS,
    INHIBIT_RELEASE_GRACE_MS,
    MANUAL_SEEK_THROTTLE_MS,
    RESUME_CONFIRM_RATIO,
    RESUME_CONFIRM_TOLERANCE_MS,
    RESUME_TIMEOUT_MS,
    SESSION_HEARTBEAT_MS,
    SKIP_MS,
    _PLAYER_KEY_ACTIONS,
    _action_style,
    audio_device_id_str,
    audio_device_label,
    build_dropped_item,
    extract_dropped_media_path,  # noqa: F401 - re-export
    extract_dropped_video_path,
    format_fs_title,
    has_multimedia,  # noqa: F401 - re-export (pw.has_multimedia)
    is_supported_audio_path,  # noqa: F401 - re-export
    is_supported_media_path,  # noqa: F401 - re-export
    is_supported_video_path,  # noqa: F401 - re-export
    player_button_qss,  # noqa: F401 - re-export
    should_throttled_save,
)

logger = logging.getLogger("ui.player_widget")  # namespace histórico (Fase C)

try:  # Import opcional: las distribuciones oficiales no incluyen Multimedia.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_MULTIMEDIA = True
except ImportError:  # pragma: no cover - depende del entorno
    QAudioOutput = None  # type: ignore[assignment,misc]
    QMediaPlayer = None  # type: ignore[assignment,misc]
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_MULTIMEDIA = False


class PlayerFullscreenMixin(PlayerHostAttrs):
    def toggle_fullscreen(self) -> None:
        """Alterna la ventana dedicada de pantalla completa.

        No usa ``QVideoWidget.setFullScreen(True)`` (dejaba los controles
        en la ventana original): conmuta el VideoOutput del único
        QMediaPlayer a la ventana dedicada, que lleva su propia barra
        superpuesta. La reproducción no se detiene ni se recrea.
        En FS + Playing/Paused se inhibe el bloqueo/suspensión del
        equipo (ver ``core/idle_inhibit.py``); al salir se libera.
        """
        try:
            # Música: sin pantalla completa de vídeo (Now Playing manda).
            if bool(getattr(self, "_is_audio_mode", False)) and not bool(
                getattr(self, "_is_fullscreen", False)
            ):
                return
            if self._is_fullscreen:
                self.exit_fullscreen()
            else:
                self._enter_fullscreen()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:toggle_fullscreen fallo ignorado: %r", exc)
            self.error_message.emit(f"No se pudo activar la pantalla completa: {exc}")

    def exit_fullscreen(self) -> None:
        """Sale de pantalla completa restaurando el VideoOutput original."""
        if not self._is_fullscreen:
            return
        try:
            if self._hide_timer is not None:
                try:
                    self._hide_timer.stop()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            if self._poll_timer is not None:
                try:
                    self._poll_timer.stop()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            self._fs_last_cursor_pos = None
            # Restaurar el sumidero original ANTES de ocultar: el backend
            # sigue reproduciendo sin pausa ni pérdida de posición.
            if self._player is not None and self._video is not None:
                try:
                    self._player.setVideoOutput(self._video)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            # Las OSDs son top-level: no se ocultan con la ventana, hacerlo aquí.
            if self._fs_overlay is not None:
                try:
                    self._fs_overlay.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            if self._fs_title is not None:
                try:
                    self._fs_title.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            try:
                _flash = getattr(self, "_fs_flash", None)
                if _flash is not None:
                    _flash.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            if self._fs_window is not None:
                try:
                    self._fs_window.hide()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            # Compatibilidad: por si algún estado heredado dejó el
            # QVideoWidget embebido en fullscreen nativo.
            if self._video is not None:
                try:
                    self._video.setFullScreen(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
            try:
                self.unsetCursor()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
        finally:
            self._is_fullscreen = False
            self._set_status_message("")
        # Fase 4: trasladar la tarjeta al modo embebido (sin reiniciar).
        try:
            self._relocate_next_card()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
        # Fuera de FS nunca se inhibe: liberar por si acaso.
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
        # Fuera de FS el LED vuelve a su estado anterior.
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)
        # Al salir de FS vuelve la OSD embebida sobre el vídeo.
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:exit_fullscreen fallo ignorado: %r", exc)

    def _ensure_fs_window(self) -> bool:
        """Crea (una vez) y conecta la ventana + overlays. False si no hay backend."""
        if (
            self._fs_window is not None
            and self._fs_overlay is not None
            and self._fs_title is not None
        ):
            # El flash puede faltar en ventanas creadas por versiones
            # antiguas: crearlo de forma perezosa sin reconstruir todo.
            try:
                if getattr(self, "_fs_flash", None) is None:
                    from ui.player_overlay import CenterFlashOverlay as _Flash

                    flash = _Flash()
                    self._fs_flash = flash
                    try:
                        self._fs_window.flash_overlay = flash
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc
                        )
                    try:
                        self._install_fs_tracking(flash)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc
                        )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            # Fase 4: tarjeta FS perezosa para ventanas de versiones
            # antiguas (mismo patrón que el flash).
            try:
                if getattr(self, "_next_card_fs", None) is None:
                    from ui.next_episode_card import NextEpisodeCard as _Card

                    card = _Card(None, top_level=True)
                    card.setVisible(False)
                    try:
                        self._fs_window.card_overlay = card
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc
                        )
                    try:
                        card.play_requested.connect(self._on_next_clicked)
                        card.cancel_requested.connect(self._on_next_cancel)
                        card.dismissed.connect(self._on_next_dismissed)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc
                        )
                    self._next_card_fs = card
                    self._fill_next_cards()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            return True
        if not HAS_MULTIMEDIA or self._player is None:
            return False
        try:
            from ui.player_overlay import (
                CenterFlashOverlay,
                ControlOverlay,
                FullscreenWindow,
                TitleOverlay,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            return False
        try:
            fs_window = FullscreenWindow()
            # OSDs top-level (no hijas): la ventana nativa del vídeo tapa
            # a cualquier hermana en el servidor X.
            overlay = ControlOverlay(None, top_level=True)
            fs_window.overlay = overlay
            title = TitleOverlay(None, top_level=True)
            title.set_title(format_fs_title(self._item))
            fs_window.title_overlay = title
            flash = CenterFlashOverlay()
            fs_window.flash_overlay = flash
            # Fase 4: tarjeta del siguiente como OSD top-level (mismas
            # flags que ControlOverlay). Contenido sincronizado aparte.
            from ui.next_episode_card import NextEpisodeCard as _Card

            card = _Card(None, top_level=True)
            card.setVisible(False)
            fs_window.card_overlay = card
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            return False
        try:
            # Misma conexión que la barra embebida (salvo salir de FS).
            self._connect_controls_bar(overlay, embedded=False)
            try:
                card.play_requested.connect(self._on_next_clicked)
                card.cancel_requested.connect(self._on_next_cancel)
                card.dismissed.connect(self._on_next_dismissed)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            fs_window.mouse_moved.connect(self._on_fs_activity)
            fs_window.exit_requested.connect(self.exit_fullscreen)
            fs_window.key_value.connect(self._on_fs_key_value)
            fs_window.key_action.connect(self._on_fs_key_action)
            # El QVideoWidget de Qt6 renderiza en un hijo interno
            # (contenedor de QVideoWindow, detalle de implementación de
            # Qt) que recibe el cursor en lugar del propio QVideoWidget.
            # Sin tracking en ESE hijo no se genera ningún MouseMove.
            # Se rastrea ventana + vídeo (+ sus descendientes) + overlays.
            try:
                fs_window.destroyed.connect(self._on_fs_window_destroyed)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            for watched in [fs_window, fs_window.video_widget, overlay, title, flash]:
                self._install_fs_tracking(watched)
            try:
                for child in overlay.findChildren(QWidget):
                    self._install_fs_tracking(child)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            try:
                for child in title.findChildren(QWidget):
                    self._install_fs_tracking(child)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            self._track_fs_video_children()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
        self._fs_window = fs_window
        self._fs_overlay = overlay
        # El botón «mover» de la OSD de FS sigue el estado del item actual
        # (la barra se construyó antes de asignar self._fs_overlay).
        try:
            self._refresh_move_library_button()
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window mover fallo ignorado: %r", exc)
        # Salto rápido vigente (media.skip_interval_seconds) para la
        # ventana recién creada (overlay FS reutilizable entre entradas).
        try:
            _skip_ms = int(getattr(self, "_skip_ms", 20000))
        except (TypeError, ValueError, OverflowError):
            _skip_ms = 20000
        for _target in (overlay, fs_window):
            _setter = getattr(_target, "set_skip_interval_ms", None)
            if callable(_setter):
                try:
                    _setter(_skip_ms)
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug(
                        "ui/player_fullscreen.py:_ensure_fs_window salto ignorado: %r", exc
                    )
        self._fs_title = title
        self._fs_flash = flash
        # Fase 4: guardar la tarjeta FS (contenido sync en _fill_next).
        try:
            self._next_card_fs = card
            self._fill_next_cards()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
        # Suprime el flash automático justo al entrar (autoplay inicial).
        try:
            import time as _time

            self._fs_flash_suppress_until = _time.monotonic() + FS_FLASH_SUPPRESS_S
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
            self._fs_flash_suppress_until = 0.0
        # Mismo menú contextual que en la vista integrada, sobre el
        # vídeo de pantalla completa (instalación única por widget).
        try:
            self._install_track_menu(fs_window.video_widget)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
        # Tooltip de salida de audio al día en el botón del overlay.
        try:
            self._refresh_output_button()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_fs_window fallo ignorado: %r", exc)
        return True

    def _install_fs_tracking(self, obj) -> None:
        """Activa tracking e instala el filtro UNA sola vez por widget.

        Sin lista de referencias: la marca viaja en el propio widget
        (propiedad dinámica) y Qt retira filtros de objetos destruidos.
        """
        if obj is None:
            return
        try:
            if bool(obj.property(TRACKED_PROP)):
                return
            obj.setMouseTracking(True)
            obj.installEventFilter(self)
            obj.setProperty(TRACKED_PROP, True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_install_fs_tracking fallo ignorado: %r", exc)

    def _track_fs_video_children(self) -> None:
        """Rastrea los descendientes del vídeo (hijo interno de Qt6).

        El hijo interno puede crearse tarde (tras show/play), por eso se
        re-escanea al entrar en fullscreen, al empezar a reproducir y ante
        cada ChildAdded. Idempotente gracias a la marca TRACKED_PROP.
        """
        if self._fs_window is None:
            return
        try:
            video = self._fs_window.video_widget
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_fs_video_children fallo ignorado: %r", exc)
            return
        self._install_fs_tracking(video)
        try:
            for child in video.findChildren(QWidget):
                self._install_fs_tracking(child)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_fs_video_children fallo ignorado: %r", exc)

    def _cleanup_fs(self) -> None:
        """Limpieza total del modo fullscreen (sin filtros ni ventanas colgadas).

        - Retira este eventFilter de la ventana, el vídeo, sus hijos y las OSDs.
        - Para los timers de ocultación y sondeo.
        - Oculta y destruye la ventana fullscreen y las OSDs top-level.
        Se llama desde shutdown(), desde destroyed() y si la ventana muere
        sola: un filtro hacia un PlayerWidget destruido = segfault.
        """
        try:
            if self._hide_timer is not None:
                self._hide_timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            if self._poll_timer is not None:
                self._poll_timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        watched: list = []
        try:
            if self._fs_window is not None:
                watched.append(self._fs_window)
                try:
                    watched.extend(self._fs_window.findChildren(QWidget))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            if self._fs_overlay is not None:
                watched.append(self._fs_overlay)
                try:
                    watched.extend(self._fs_overlay.findChildren(QWidget))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            if self._fs_title is not None:
                watched.append(self._fs_title)
                try:
                    watched.extend(self._fs_title.findChildren(QWidget))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            _flash = getattr(self, "_fs_flash", None)
            if _flash is not None:
                watched.append(_flash)
                try:
                    watched.extend(_flash.findChildren(QWidget))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        # Fase 4: la tarjeta FS es top-level (padre None): no sale en los
        # findChildren; retirarla explícitamente.
        try:
            _card = getattr(self, "_next_card_fs", None)
            if _card is not None:
                watched.append(_card)
                try:
                    watched.extend(_card.findChildren(QWidget))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        for obj in watched:
            try:
                obj.removeEventFilter(self)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        # Devolver el sumidero al vídeo embebido ANTES de destruir la
        # ventana fs: nunca destruir un VideoOutput en uso por el player.
        try:
            if self._is_fullscreen and self._player is not None and self._video is not None:
                self._player.setVideoOutput(self._video)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            if self._fs_overlay is not None:
                self._fs_overlay.hide()
                self._fs_overlay.deleteLater()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            if self._fs_title is not None:
                self._fs_title.hide()
                self._fs_title.deleteLater()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            _flash = getattr(self, "_fs_flash", None)
            if _flash is not None:
                try:
                    _flash.hide()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
                try:
                    _flash.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        # Fase 4: destruir la OSD de tarjeta (nunca huérfana).
        try:
            _card = getattr(self, "_next_card_fs", None)
            if _card is not None:
                try:
                    _card.hide()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
                try:
                    _card.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            if self._fs_window is not None:
                self._fs_window.hide()
                self._fs_window.deleteLater()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        self._fs_last_cursor_pos = None
        self._fs_window = None
        self._fs_overlay = None
        self._fs_title = None
        try:
            self._fs_flash = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        try:
            self._next_card_fs = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        self._is_fullscreen = False
        # La ventana FS murió: nada que inhibir.
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        # La ventana FS murió: restaurar el LED.
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)
        # Re-mostrar la OSD embebida si el widget sigue visible.
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_cleanup_fs fallo ignorado: %r", exc)

    def _on_fs_window_destroyed(self, _obj=None) -> None:
        """La ventana murió fuera de exit_fullscreen: limpiar todo."""
        try:
            self._cleanup_fs()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_fs_window_destroyed fallo ignorado: %r", exc)

    def _player_screen(self):
        """Pantalla donde está la ventana principal (para fullscreen).

        Prioridad: pantalla en el centro de la ventana (geometrías de
        monitores adyacentes), su ``screen()``, la del propio widget y
        por último la primaria del sistema. Nunca lanza.
        """
        try:
            from PySide6.QtGui import QGuiApplication
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_player_screen fallo ignorado: %r", exc)
            return None
        try:
            _win = self.window()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_player_screen fallo ignorado: %r", exc)
            _win = None
        try:
            if _win is not None:
                _screen = QGuiApplication.screenAt(_win.frameGeometry().center())
                if _screen is not None:
                    return _screen
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_player_screen fallo ignorado: %r", exc)
        try:
            if _win is not None:
                _screen = _win.screen()
                if _screen is not None:
                    return _screen
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_player_screen fallo ignorado: %r", exc)
        try:
            _screen = self.screen()
            if _screen is not None:
                return _screen
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_player_screen fallo ignorado: %r", exc)
        try:
            return QGuiApplication.primaryScreen()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_player_screen fallo ignorado: %r", exc)
            return None

    def _enter_fullscreen(self) -> None:
        if self._video is None or self._player is None:
            return
        if not HAS_MULTIMEDIA:
            self.error_message.emit("Reproductor integrado no disponible en este paquete.")
            return
        # Guarda simétrica con la PiP: nunca FS y PiP a la vez (la
        # miniatura quedaba visible con un frame congelado si se
        # entraba en FS con ella activa).
        if bool(getattr(self, "_is_pip", False)):
            try:
                _exit_pip = getattr(self, "exit_pip_video", None)
                if callable(_exit_pip):
                    _exit_pip()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/player_fullscreen.py:_enter_fullscreen salir de PiP fallo ignorado: %r", exc
                )
        if not self._ensure_fs_window():
            return
        if self._fs_window is None or self._fs_overlay is None:
            return
        # Sincronizar overlay con el estado actual antes de mostrar.
        self._sync_fs_all()
        # Garantiza el menú contextual aunque la ventana existiera de
        # una versión anterior (instalación idempotente por widget).
        try:
            self._install_track_menu(self._fs_window.video_widget)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        try:
            self._player.setVideoOutput(self._fs_window.video_widget)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
            self.error_message.emit(f"No se pudo activar la pantalla completa: {exc}")
            return
        self._set_status_message("Pantalla completa (Esc para salir)")
        # Suprimir el flash del autoplay inicial (~1s).
        try:
            import time as _time

            self._fs_flash_suppress_until = _time.monotonic() + FS_FLASH_SUPPRESS_S
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        # Abrir en el monitor de la ventana principal: la ventana FS es
        # top-level reutilizable y nunca se ha movido; sin fijar pantalla
        # ni geometría, showFullScreen() caía en la primaria aunque la
        # app estuviera en otro monitor. Se recalcula en cada entrada
        # porque la ventana principal puede cambiar de monitor.
        try:
            _screen = self._player_screen()
            if _screen is not None:
                try:
                    _set_screen = getattr(self._fs_window, "setScreen", None)
                    if callable(_set_screen):
                        _set_screen(_screen)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc
                    )
                try:
                    self._fs_window.setGeometry(_screen.geometry())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        try:
            self._fs_window.showFullScreen()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        # El flag va DESPUÉS de mostrar: entre setVideoOutput y aquí,
        # un evento reentrante veía _is_fullscreen=False y podía
        # re-mostrar la OSD embebida justo al entrar en FS.
        self._is_fullscreen = True
        # Fase 1: darle el foco a la ventana FS para que su teclado
        # (Espacio/←/→/M/↑↓) funcione nada más entrar.
        try:
            self._fs_window.setFocus(Qt.FocusReason.PopupFocusReason)
            self._fs_window.activateWindow()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        self._show_fs_controls()
        # El hijo interno puede aparecer con show/play: re-escanear y
        # arrancar el sondeo de respaldo con la posición actual.
        self._track_fs_video_children()
        try:
            from PySide6.QtGui import QCursor

            self._fs_last_cursor_pos = QCursor.pos()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
            self._fs_last_cursor_pos = None
        try:
            if not self._poll_timer.isActive():
                self._poll_timer.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        # Fase 4: trasladar la tarjeta al modo FS (sin reiniciar cuenta).
        try:
            self._relocate_next_card()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        # FS + reproduciendo: evitar bloqueo/suspensión del equipo.
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        # FS + reproduciendo: apagar el LED del ratón (restaura al salir).
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)
        # En FS manda la OSD de la ventana dedicada: ocultar la embebida.
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is not None:
                ov.setVisible(False)
            if getattr(self, "_emb_follow_timer", None) is not None:
                self._emb_follow_timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_enter_fullscreen fallo ignorado: %r", exc)

    def _show_fs_controls(self) -> None:
        if self._fs_overlay is None or self._fs_window is None:
            return
        # No recolocar ni re-animar si ya están visibles: cada MouseMove
        # llama aquí y el setGeometry + reinicio de fade era el parpadeo.
        try:
            overlay_visible = bool(self._fs_overlay.isVisible())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
            overlay_visible = False
        try:
            title_visible = bool(self._fs_title is not None and self._fs_title.isVisible())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
            title_visible = False
        if not overlay_visible:
            try:
                self._fs_window.place_overlay(self._fs_overlay)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
            # fade_in deja isVisible()==True de inmediato (tests) + anima
            # solo en la transición oculto→visible (no-op si ya visible).
            try:
                fade = getattr(self._fs_overlay, "fade_in", None)
                if callable(fade):
                    fade()
                else:
                    self._fs_overlay.setVisible(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
                try:
                    self._fs_overlay.setVisible(True)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc
                    )
        else:
            # Visible: asegurar opacidad completa si un fade-out quedó a
            # medias (p. ej. movimiento justo al ocultar), sin reiniciar.
            try:
                fade = getattr(self._fs_overlay, "fade_in", None)
                if callable(fade):
                    fade()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
        if self._fs_title is not None and not title_visible:
            try:
                self._fs_window.place_title(self._fs_title)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
            try:
                fade_t = getattr(self._fs_title, "fade_in", None)
                if callable(fade_t):
                    fade_t()
                else:
                    self._fs_title.setVisible(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
                try:
                    self._fs_title.setVisible(True)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc
                    )
        try:
            if self._fs_window.cursor().shape() != Qt.CursorShape.ArrowCursor:
                self._fs_window.setCursor(Qt.CursorShape.ArrowCursor)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
        try:
            if self._fs_overlay is not None:
                try:
                    cur = self._fs_overlay.cursor().shape()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc
                    )
                    cur = None
                if cur != Qt.CursorShape.ArrowCursor:
                    self._fs_overlay.setCursor(Qt.CursorShape.ArrowCursor)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_show_fs_controls fallo ignorado: %r", exc)
        self._restart_hide_timer()

    def _place_fs_card(self) -> None:
        """Recoloca la OSD de tarjeta si está visible. Nunca lanza."""
        try:
            if self._fs_window is None or self._next_card_fs is None:
                return
            if self._next_card_fs.isVisible():
                self._fs_window.place_card(self._next_card_fs)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_place_fs_card fallo ignorado: %r", exc)

    def _hide_fs_controls(self) -> None:
        if self._fs_overlay is None or self._fs_window is None:
            return
        # Cursor oculto de inmediato (tests lo exigen) aunque el fade
        # tarde ~180ms en ocultar la ventana en escritorio real.
        # Fase 4: con tarjeta visible el cursor debe verse (Arrow) para
        # poder pulsar ▶/Cancelar.
        try:
            card_visible = self._next_card_fs is not None and self._next_card_fs.isVisible()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_hide_fs_controls fallo ignorado: %r", exc)
            card_visible = False
        try:
            if card_visible:
                self._fs_window.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                self._fs_window.setCursor(Qt.CursorShape.BlankCursor)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_hide_fs_controls fallo ignorado: %r", exc)
        try:
            fade = getattr(self._fs_overlay, "fade_out", None)
            if callable(fade):
                fade()
            else:
                self._fs_overlay.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_hide_fs_controls fallo ignorado: %r", exc)
            try:
                self._fs_overlay.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_hide_fs_controls fallo ignorado: %r", exc)
        try:
            if self._fs_title is not None:
                fade_t = getattr(self._fs_title, "fade_out", None)
                if callable(fade_t):
                    fade_t()
                else:
                    self._fs_title.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_hide_fs_controls fallo ignorado: %r", exc)

    def _ensure_center_flash(self):
        """Crea el flash central compartido (embebido + fullscreen)."""
        try:
            flash = getattr(self, "_fs_flash", None)
            if flash is not None:
                return flash
            from ui.player_overlay import CenterFlashOverlay as _Flash

            flash = _Flash()
            try:
                flash.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_center_flash fallo ignorado: %r", exc)
            self._fs_flash = flash
            try:
                if self._fs_window is not None:
                    self._fs_window.flash_overlay = flash
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_center_flash fallo ignorado: %r", exc)
            return flash
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_center_flash fallo ignorado: %r", exc)
            return None

    def _ensure_emb_overlay(self) -> bool:
        """Crea la OSD embebida (una vez). True si lista.

        Ventana hija de tipo Tool: el gestor la mantiene por encima del
        vídeo nativo (en X11 los hijos pintados por Qt quedarían tapados)
        y la trata como parte de la app (se minimiza/oculta con ella y no
        flota sobre otros programas). Sin StaysOnTop ni bypass del WM, a
        diferencia de la OSD de pantalla completa. Contiene los mismos
        widgets (seek + botones, sin cambiar tamaños/estilos); solo
        cambia el padre del layout, no los objetos.
        """
        try:
            if getattr(self, "_emb_overlay", None) is not None:
                return True
            from PySide6.QtWidgets import QVBoxLayout as _VL

            from ui.theme import player_slider_qss as _ss
            from ui.theme import player_volume_slider_qss as _vs
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            return False
        try:
            ov = QWidget(
                self._qwidget(),
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus,
            )
            try:
                ov.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            try:
                ov.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            try:
                ov.setStyleSheet(
                    "QWidget#embOverlay {"
                    " background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
                    " stop:0 rgba(0, 0, 0, 0),"
                    " stop:0.45 rgba(0, 0, 0, 110),"
                    " stop:1 rgba(0, 0, 0, 190));"
                    " border: none; border-radius: 0px;"
                    "}"
                    "QLabel { color: #dbe2ef; background: transparent; border: none; }"
                    f"{_ss()}"
                    f"{_vs()}"
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            try:
                ov.setObjectName("embOverlay")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            lay = _VL(ov)
            try:
                lay.setContentsMargins(12, 6, 12, 10)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            try:
                lay.setSpacing(2)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            try:
                ov.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            self._emb_overlay = ov
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_ensure_emb_overlay fallo ignorado: %r", exc)
            return False

    def _place_emb_overlay(self) -> bool:
        """Posiciona la OSD al fondo del vídeo. False si no se puede."""
        try:
            ov = getattr(self, "_emb_overlay", None)
            container = getattr(self, "video_container", None)
            if ov is None or container is None:
                return False
            if not bool(container.isVisible()):
                return False
            # Coordenadas globales (la OSD es una ventana: su geometría va
            # en pantalla aunque tenga padre). mapToGlobal funciona en
            # X11 y Wayland para transitorias del mismo grupo.
            try:
                geo = container.geometry()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc)
                return False
            try:
                from PySide6.QtCore import QPoint as _QP

                top_left = container.mapToGlobal(_QP(0, 0))
                base_x, base_y = int(top_left.x()), int(top_left.y())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc)
                try:
                    base_x, base_y = int(geo.x()), int(geo.y())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc
                    )
                    return False
            w = max(200, int(geo.width() or 0))
            try:
                hint_h = int(ov.sizeHint().height() or 0)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc)
                hint_h = 0
            h_ov = max(90, min(160, hint_h or 110))
            h = max(120, int(geo.height() or 0))
            x = int(base_x)
            y = int(base_y + max(0, h - h_ov))
            try:
                ov.setGeometry(x, y, w, h_ov)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc)
                return False
            try:
                ov.raise_()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc)
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_place_emb_overlay fallo ignorado: %r", exc)
            return False

    def _sync_emb_overlay(self) -> None:
        """Muestra/oculta y coloca la OSD embebida. Nunca lanza."""
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is None:
                return
            show = False
            try:
                show = bool(self.isVisible()) and not bool(getattr(self, "_is_fullscreen", False))
                # Modo audio: la OSD de vídeo se oculta; manda la barra
                # de transporte musical de Ocio en el layout.
                if show and bool(getattr(self, "_is_audio_mode", False)):
                    show = False
                if show:
                    try:
                        show = bool(
                            getattr(self, "video_container", None) is not None
                            and self.video_container.isVisible()
                        )
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc
                        )
                        show = True
                # Con un diálogo modal abierto la OSD no debe taparlo.
                if show:
                    try:
                        from PySide6.QtWidgets import QApplication as _QA

                        if _QA.activeModalWidget() is not None:
                            show = False
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc
                        )
                # Minimizada: no mostrar (la OSD es hija y se oculta con
                # el padre de todos modos; esto evita parpadeos).
                if show:
                    try:
                        win = self.window()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc
                        )
                        win = None
                    if win is not None and win is not self:
                        try:
                            if bool(win.isMinimized()):
                                show = False
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc
                            )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)
                show = False
            if not show:
                try:
                    ov.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc
                    )
                # Si la página está visible y no estamos en fullscreen ni
                # en modo audio, el ocultamiento es transitorio (diálogo
                # modal como la ficha de película, o ventana minimizada):
                # mantener el sondeo activo para re-mostrar la OSD en
                # cuanto se libere. Sin esto, reproducir una película
                # desde su ficha modal dejaba los controles ocultos para
                # siempre (el showEvent ocurre con el modal aún abierto
                # y nada re-sincronizaba al cerrarse; las series no
                # fallaban porque reproducen tras cerrar su diálogo).
                # Solo se para el timer al ocultar la página, entrar en
                # fullscreen o pasar a modo audio (la OSD de vídeo manda
                # callada ahí: sin sondeo no-op cada 500 ms).
                try:
                    timer = getattr(self, "_emb_follow_timer", None)
                    if timer is not None:
                        page_visible = (
                            bool(self.isVisible())
                            and not bool(getattr(self, "_is_fullscreen", False))
                            and not bool(getattr(self, "_is_audio_mode", False))
                        )
                        if page_visible:
                            if not timer.isActive():
                                timer.start()
                        else:
                            timer.stop()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc
                    )
                return
            try:
                self._track_emb_window()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)
            try:
                self._place_emb_overlay()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)
            try:
                if not bool(ov.isVisible()):
                    ov.setVisible(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)
            # Re-colocar tras mostrar: el sizeHint ya es real.
            try:
                self._place_emb_overlay()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)
            try:
                if getattr(self, "_emb_follow_timer", None) is not None:
                    if not self._emb_follow_timer.isActive():
                        self._emb_follow_timer.start()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_sync_emb_overlay fallo ignorado: %r", exc)

    def _track_emb_window(self) -> None:
        """Sigue la ventana principal para recolocar al mover/redimensionar."""
        try:
            win = self.window()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_emb_window fallo ignorado: %r", exc)
            return
        try:
            prev = getattr(self, "_emb_win_tracked", None)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_emb_window fallo ignorado: %r", exc)
            prev = None
        if win is prev:
            return
        try:
            if prev is not None:
                prev.removeEventFilter(self)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_emb_window fallo ignorado: %r", exc)
        try:
            self._emb_win_tracked = win
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_emb_window fallo ignorado: %r", exc)
        try:
            if win is not None and win is not self:
                win.installEventFilter(self)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_track_emb_window fallo ignorado: %r", exc)

    def _on_emb_follow(self) -> None:
        """Sondeo ligero: la OSD sigue al vídeo y no flota sola."""
        try:
            if bool(getattr(self, "_is_fullscreen", False)):
                return
            # Re-sincroniza (coloca + oculta ante modal/minimizar/foco).
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_emb_follow fallo ignorado: %r", exc)

    def _place_embedded_flash(self, flash) -> bool:
        """Posiciona el flash sobre el centro del vídeo embebido."""
        try:
            from PySide6.QtCore import QRect
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_place_embedded_flash fallo ignorado: %r", exc)
            return False
        try:
            container = getattr(self, "video_container", None)
            if container is None:
                return False
            top_left = container.mapToGlobal(container.rect().topLeft())
            w = max(200, int(container.width() or 0))
            h = max(120, int(container.height() or 0))
            try:
                from ui.player_overlay import CenterFlashOverlay as _FO

                size = int(_FO.FLASH_SIZE)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/player_fullscreen.py:_place_embedded_flash fallo ignorado: %r", exc
                )
                size = 104
            x = int(top_left.x() + (w - size) // 2)
            y = int(top_left.y() + (h - size) // 2)
            flash.setGeometry(QRect(x, y, size, size))
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_place_embedded_flash fallo ignorado: %r", exc)
            return False

    def _flash_center(self, playing: bool) -> None:
        """Flash central play/pausa en fullscreen o embebido."""
        try:
            flash = self._ensure_center_flash()
            if flash is None:
                return
            if bool(getattr(self, "_is_fullscreen", False)):
                if self._fs_window is None:
                    return
                try:
                    self._fs_window.place_flash(flash)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_flash_center fallo ignorado: %r", exc)
                try:
                    flash.flash(bool(playing))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_flash_center fallo ignorado: %r", exc)
                try:
                    self._restart_hide_timer()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_flash_center fallo ignorado: %r", exc)
                return
            # Embebido: solo si hay item en reproducción y vídeo visible.
            try:
                if self._item is None or self._player is None:
                    return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_flash_center fallo ignorado: %r", exc)
                return
            if not self._place_embedded_flash(flash):
                return
            try:
                flash.flash(bool(playing))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_flash_center fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_flash_center fallo ignorado: %r", exc)

    def _flash_fs(self, playing: bool) -> None:
        """Compat: antes solo fullscreen; ahora delega al flash unificado."""
        try:
            self._flash_center(bool(playing))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_flash_fs fallo ignorado: %r", exc)

    def _restart_hide_timer(self) -> None:
        try:
            self._hide_timer.stop()
            self._hide_timer.start(HIDE_DELAY_MS)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_restart_hide_timer fallo ignorado: %r", exc)

    def _on_fs_activity(self) -> None:
        """Movimiento de ratón en fullscreen: mostrar + rearmar ocultación."""
        if not self._is_fullscreen:
            return
        self._show_fs_controls()

    def _on_hide_timeout(self) -> None:
        if not self._is_fullscreen:
            return
        # No ocultar mientras se arrastra seek/volumen: rearmar y esperar
        # a que termine la interacción (evita parpadeos/desapariciones).
        try:
            if self._fs_overlay is not None and self._fs_overlay.is_interacting():
                self._restart_hide_timer()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_hide_timeout fallo ignorado: %r", exc)
        # Fase 4: hover/botones de la tarjeta también cuentan.
        try:
            if self._next_card_fs is not None and self._next_card_fs.is_interacting():
                self._restart_hide_timer()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_hide_timeout fallo ignorado: %r", exc)
        self._hide_fs_controls()

    def _on_fs_poll(self) -> None:
        """Sondeo de respaldo (B): si el cursor cambió, mostrar controles.

        Inmune a la entrega de eventos (hijo interno nativo de Qt6):
        compara la posición global con la última conocida. Con el cursor
        quieto no hace NADA: nunca oculta ni reinicia la ocultación.
        Además actúa como vigilante de la inhibición/LED: si seguimos
        en FS + reproduciendo pero alguno murió (p. ej. proceso
        systemd-inhibit caído o cookie D-Bus perdida), lo readquiere —
        con backoff de :data:`FS_WATCHDOG_RETRY_MS` tras cada fallo
        (ver `_sync_idle_inhibit`/`_sync_mouse_led`), para que un
        mecanismo no disponible no dispare spawns en cada poll.
        Best-effort, nunca lanza.
        """
        if not self._is_fullscreen or self._fs_window is None:
            return
        try:
            # Mismo criterio que la condición de hold (FS + Playing/
            # Paused): en pausa el LED también debe estar apagado, y
            # si el primer intento falló hay que reintentarlo igual.
            playing = False
            paused = False
            if HAS_MULTIMEDIA and self._player is not None:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                _state = self._player.playbackState()
                playing = _state == _P.PlaybackState.PlayingState
                paused = _state == _P.PlaybackState.PausedState
            if playing or paused:
                inh = getattr(self, "_idle_inhibitor", None)
                if inh is not None:
                    try:
                        if not bool(inh.is_active):
                            self._sync_idle_inhibit()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_fullscreen.py:_on_fs_poll fallo ignorado: %r", exc)
                # Vigilante del LED: si seguimos en FS (playing o
                # paused) pero el governor perdió el estado, readquirir.
                try:
                    led = getattr(self, "_mouse_led", None)
                    if led is not None and not bool(led.is_active):
                        self._sync_mouse_led()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_on_fs_poll fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_fs_poll fallo ignorado: %r", exc)
        try:
            from PySide6.QtGui import QCursor

            pos = QCursor.pos()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_fs_poll fallo ignorado: %r", exc)
            return
        if self._fs_last_cursor_pos is None:
            self._fs_last_cursor_pos = pos
            return
        try:
            moved = pos != self._fs_last_cursor_pos
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_fs_poll fallo ignorado: %r", exc)
            return
        if moved:
            self._fs_last_cursor_pos = pos
            # El cursor puede moverse en otro monitor (multi-pantalla):
            # solo cuenta si está sobre la ventana de vídeo. Si la
            # geometría aún no es válida (offscreen/tests), no filtrar.
            try:
                geo = self._fs_window.geometry()
                if geo.isValid() and not geo.isEmpty() and not geo.contains(pos):
                    return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_fullscreen.py:_on_fs_poll fallo ignorado: %r", exc)
            self._on_fs_activity()

    def _on_fs_key_value(self, value: int) -> None:
        try:
            self._fs_key_value = int(value)
        except (TypeError, ValueError):
            self._fs_key_value = -1

    def _on_fs_key_action(self, action: str) -> None:
        try:
            if action == "play_toggle":
                self.toggle_play()
            elif action == "mute":
                self.toggle_mute()
            elif action == "exit":
                self.exit_fullscreen()
            elif action == "seek_delta":
                # Misma vía y guards que los botones ±20 s: se ignora
                # durante resume/parada en vez de forzar un setPosition.
                try:
                    delta = int(self._fs_key_value)
                except (TypeError, ValueError):
                    delta = 0
                if delta:
                    try:
                        self.seek_by(delta)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_on_fs_key_action fallo ignorado: %r", exc
                        )
            elif action == "vol_delta":
                delta = self._fs_key_value
                if delta:
                    try:
                        self.volume_slider.setValue(
                            max(0, min(200, int(self.volume_slider.value()) + int(delta)))
                        )
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_fullscreen.py:_on_fs_key_action fallo ignorado: %r", exc
                        )
            self._on_fs_activity()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_on_fs_key_action fallo ignorado: %r", exc)

    def _sync_fs_title(self) -> None:
        """Actualiza la OSD superior con el item actual (sin tocar timers)."""
        # Espejo en la miniatura PiP (exista o no la ventana FS).
        try:
            _pip = getattr(self, "_pip_window", None)
            if _pip is not None:
                _pip.set_title(format_fs_title(getattr(self, "_item", None)))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_sync_fs_title PiP fallo ignorado: %r", exc)
        if self._fs_title is None:
            return
        try:
            self._fs_title.set_title(format_fs_title(self._item))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_sync_fs_title fallo ignorado: %r", exc)

    def _sync_fs_all(self) -> None:
        """Copia el estado actual (título, play, tiempos, volumen) al overlay."""
        if self._fs_overlay is None:
            return
        self._sync_fs_title()
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            playing = (
                self._player is not None
                and self._player.playbackState() == _P.PlaybackState.PlayingState
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_sync_fs_all fallo ignorado: %r", exc)
            playing = False
        try:
            self._fs_overlay.set_playing(bool(playing))
            # Criterio único del «siguiente» (fuente _next_source manda
            # sobre kind; descartado oculta): el mismo que la tarjeta.
            self._fs_overlay.set_series_next_visible(self._next_eligible())
            self._fs_overlay.set_duration(int(self._duration_ms or 0))
            try:
                _set_ch = getattr(self._fs_overlay, "set_chapters", None)
                if callable(_set_ch):
                    _set_ch(self.chapters())
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug(
                    "ui/player_fullscreen.py:_sync_fs_all capítulos fallo ignorado: %r", exc
                )
            self._fs_overlay.set_position(int(self._position_ms or 0), int(self._duration_ms or 0))
            muted = False
            if self._audio is not None:
                try:
                    muted = bool(self._audio.isMuted())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_fullscreen.py:_sync_fs_all fallo ignorado: %r", exc)
                    muted = False
            self._fs_overlay.set_volume(int(self.volume_slider.value()), muted)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_fullscreen.py:_sync_fs_all fallo ignorado: %r", exc)
