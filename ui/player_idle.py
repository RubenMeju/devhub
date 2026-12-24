"""Subsistema de ``PlayerWidget`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.player_widget``: mismos metodos y
contratos; ``PlayerWidget`` compone este mixin y la API/
señales publicas no cambian.
"""

from __future__ import annotations

import logging
import time


from ui.player_helpers import (  # noqa: F401
    AUDIO_OUTPUT_DEFAULT,
    FS_WATCHDOG_RETRY_MS,
    INHIBIT_RELEASE_GRACE_MS,
    MANUAL_SEEK_THROTTLE_MS,
    RESUME_CONFIRM_RATIO,
    RESUME_CONFIRM_TOLERANCE_MS,
    RESUME_TIMEOUT_MS,
    SAVE_INTERVAL_MS,  # noqa: F401 - re-export (pw.SAVE_INTERVAL_MS)
    SESSION_HEARTBEAT_MS,
    SKIP_MS,
    _PLAYER_KEY_ACTIONS,
    _action_style,
    _ghost_style,  # noqa: F401 - re-export (pw._ghost_style)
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
from ui.player_time import format_time_ms  # noqa: F401 - re-export (pw.format_time_ms)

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


class PlayerIdleMixin:
    def _idle_inhibitor_get(self):  # type: ignore[no-untyped-def]
        """Devuelve el inhibidor, creándolo una vez. Nunca lanza."""
        try:
            if self._idle_inhibitor is None:
                from core.idle_inhibit import IdleInhibitor

                self._idle_inhibitor = IdleInhibitor()
            return self._idle_inhibitor
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_idle_inhibitor_get fallo ignorado: %r", exc)
            return None

    def _release_idle_inhibit_now(self) -> None:
        """Suelta la inhibición al instante (fin de la gracia o apagado)."""
        try:
            timer = getattr(self, "_inhibit_grace_timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_idle.py:_release_idle_inhibit_now fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_release_idle_inhibit_now fallo ignorado: %r", exc)
        try:
            inh = self._idle_inhibitor_get()
            if inh is not None:
                inh.release()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_release_idle_inhibit_now fallo ignorado: %r", exc)

    def set_idle_inhibit_mode(self, mode: str) -> None:
        """Fija el modo de inhibición (media.idle_inhibit_mode). Nunca lanza.

        ``"fullscreen"`` (histórico), ``"playing"`` (también embebido) o
        ``"never"`` (nunca inhibir). Re-sincroniza al momento: pasar a
        ``"never"`` libera sin gracia; pasar a ``"playing"`` con algo en
        reproducción adquiere enseguida. OcioTab lo sincroniza al abrir;
        Ajustes lo aplica en caliente.
        """
        try:
            from core.config import sanitize_idle_inhibit_mode

            self._idle_inhibit_mode = sanitize_idle_inhibit_mode(mode)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/player_idle.py:set_idle_inhibit_mode fallo ignorado: %r", exc)
            return
        try:
            self._sync_idle_inhibit(immediate=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/player_idle.py:set_idle_inhibit_mode sync ignorado: %r", exc)

    def _sync_idle_inhibit(self, immediate: bool = False) -> None:
        """Inhibición según el modo vigente; sin hold, gracia de liberación.

        Sin condición de hold no se libera al instante (salvo
        ``immediate=True`` en apagado): se inicia/rearma la gracia de
        :data:`INHIBIT_RELEASE_GRACE_MS` y solo al expirar se suelta.
        Un re-hold (p. ej. autoplay del siguiente episodio) cancela la
        gracia pendiente sin huecos. Idempotente y silencioso.
        """
        try:
            state_playing = False
            state_paused = False
            try:
                if HAS_MULTIMEDIA and self._player is not None:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    _state = self._player.playbackState()
                    state_playing = _state == _P.PlaybackState.PlayingState
                    state_paused = _state == _P.PlaybackState.PausedState
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
                state_playing = False
                state_paused = False
            # Modo (media.idle_inhibit_mode): "never" nunca retiene;
            # "playing" retiene en Playing/Paused también embebido;
            # "fullscreen" (histórico) exige además pantalla completa.
            _mode = str(
                getattr(self, "_idle_inhibit_mode", "fullscreen") or "fullscreen"
            ).lower()
            _active_state = bool(state_playing or state_paused)
            if _mode == "never":
                hold = False
            elif _mode == "playing":
                hold = _active_state
            else:
                hold = bool(getattr(self, "_is_fullscreen", False)) and _active_state
            if hold:
                try:
                    timer = getattr(self, "_inhibit_grace_timer", None)
                    if timer is not None:
                        timer.stop()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
                try:
                    inh = self._idle_inhibitor_get()
                    if inh is not None:
                        # Backoff: tras un fallo no reintentar en cada
                        # poll de 200 ms (spawns dbus-send bloqueantes
                        # en el hilo GUI). Al adquirir, rearme limpio.
                        _now_ms = time.monotonic() * 1000.0
                        _retry_at = float(
                            getattr(self, "_inhibit_retry_at_ms", 0.0) or 0.0
                        )
                        if _now_ms < _retry_at and not bool(inh.is_active):
                            pass  # aún en backoff: no tocar el inhibidor
                        elif bool(inh.acquire()):
                            self._inhibit_retry_at_ms = 0.0
                        else:
                            self._inhibit_retry_at_ms = (
                                _now_ms + FS_WATCHDOG_RETRY_MS
                            )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
            elif immediate:
                # Sin hold: el próximo FS reintenta de inmediato.
                self._inhibit_retry_at_ms = 0.0
                try:
                    self._release_idle_inhibit_now()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
            else:
                # Sin hold: el próximo FS reintenta de inmediato.
                self._inhibit_retry_at_ms = 0.0
                try:
                    timer = getattr(self, "_inhibit_grace_timer", None)
                    if timer is not None:
                        timer.start()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
                    try:
                        inh = self._idle_inhibitor_get()
                        if inh is not None:
                            inh.release()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
            # Criterio para aliviar el monitor del dashboard: FS + vídeo
            # en marcha o en pausa (no solo Playing, para no subir/bajar
            # la cadencia en cada pausa).
            try:
                self._sync_hd_mode(bool(getattr(self, "_is_fullscreen", False)) and (state_playing or state_paused))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_sync_idle_inhibit fallo ignorado: %r", exc)

    def _sync_hd_mode(self, active: bool) -> None:
        """Avisa a la ventana principal (duck-typed) del modo vídeo."""
        try:
            win = self.window()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_sync_hd_mode fallo ignorado: %r", exc)
            return
        try:
            setter = getattr(win, "set_video_hd_mode", None)
            if callable(setter):
                setter(bool(active))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_sync_hd_mode fallo ignorado: %r", exc)

    def _mouse_led_get(self):  # type: ignore[no-untyped-def]
        """Devuelve el governor del LED, creándolo una vez. Nunca lanza."""
        try:
            if self._mouse_led is None:
                from core.mouse_led import MouseLedGovernor

                self._mouse_led = MouseLedGovernor()
            return self._mouse_led
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_mouse_led_get fallo ignorado: %r", exc)
            return None

    def set_mouse_led_off_in_fullscreen(self, enabled: bool) -> None:
        """Activa/desactiva apagar el LED del ratón en FS. Nunca lanza.

        Al cambiar el flag se re-sincroniza al momento: desactivarlo a
        media reproducción en FS restaura el LED sin salir de FS, y
        activarlo lo apaga en el acto. Con el flag apagado jamás se
        llama a ``acquire()`` (ni prompt udev en Linux).
        """
        try:
            self._mouse_led_off_in_fullscreen = bool(enabled)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:set_mouse_led_off_in_fullscreen fallo ignorado: %r", exc)
            return
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:set_mouse_led_off_in_fullscreen fallo ignorado: %r", exc)

    def _sync_mouse_led(self) -> None:
        """Apaga el LED en FS + Playing/Paused; si no, lo restaura.

        Con ``media.mouse_led_off_in_fullscreen`` desactivada nunca hay
        hold: se libera al instante y jamás se llama a ``acquire()``.
        Sin gracia a diferencia de ``_sync_idle_inhibit``: al salir de
        FS el LED debe volver al instante a su estado anterior.
        Idempotente y silencioso; sin G203/ratbagctl/OpenRGB es no-op.
        """
        try:
            state_playing = False
            state_paused = False
            try:
                if HAS_MULTIMEDIA and self._player is not None:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    _state = self._player.playbackState()
                    state_playing = _state == _P.PlaybackState.PlayingState
                    state_paused = _state == _P.PlaybackState.PausedState
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_idle.py:_sync_mouse_led fallo ignorado: %r", exc)
                state_playing = False
                state_paused = False
            hold = (
                bool(getattr(self, "_mouse_led_off_in_fullscreen", True))
                and bool(getattr(self, "_is_fullscreen", False))
                and (state_playing or state_paused)
            )
            try:
                gov = self._mouse_led_get()
                if gov is None:
                    return
                if hold:
                    # Backoff: sin G203 usable no reintentar en cada
                    # poll de 200 ms (escaneos hidraw / spawns ratbagctl
                    # en el hilo GUI tumbaban frames). Ver el inhibidor.
                    _now_ms = time.monotonic() * 1000.0
                    _retry_at = float(
                        getattr(self, "_led_retry_at_ms", 0.0) or 0.0
                    )
                    if _now_ms < _retry_at and not bool(gov.is_active):
                        return
                try:
                    from core.mouse_led import dlog as _led_log

                    _led_log(
                        f"sync: fs={bool(getattr(self, '_is_fullscreen', False))} "
                        f"playing={state_playing} paused={state_paused} "
                        f"hold={hold} activo={bool(gov.is_active)}"
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_idle.py:_sync_mouse_led fallo ignorado: %r", exc)
                if hold:
                    if bool(gov.acquire()):
                        self._led_retry_at_ms = 0.0
                        self._led_fail_warned = False
                    else:
                        self._led_retry_at_ms = (
                            time.monotonic() * 1000.0 + FS_WATCHDOG_RETRY_MS
                        )
                        # Un solo aviso por sesión de FS (solo log, sin
                        # diálogos): que el LED no se apague nunca más
                        # sea invisible. El detalle fino va al log de
                        # diagnóstico con DEVHUB_MOUSE_LED_DEBUG=1.
                        if not bool(getattr(self, "_led_fail_warned", False)):
                            self._led_fail_warned = True
                            logger.warning(
                                "player: no se pudo apagar el LED del "
                                "G203 en pantalla completa; se reintenta "
                                "en 30 s. Detalle con "
                                "DEVHUB_MOUSE_LED_DEBUG=1"
                            )
                else:
                    # Sin hold: el próximo FS reintenta de inmediato.
                    self._led_retry_at_ms = 0.0
                    self._led_fail_warned = False
                    gov.release()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_idle.py:_sync_mouse_led fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_idle.py:_sync_mouse_led fallo ignorado: %r", exc)
