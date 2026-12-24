"""Subsistema de ``PlayerWidget`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.player_widget``: mismos metodos y
contratos; ``PlayerWidget`` compone este mixin y la API/
señales publicas no cambian.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from PySide6.QtCore import Qt, QTimer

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


class PlayerSessionMixin:
    def _start_session(self, item: dict[str, Any]) -> None:
        """Crea el tracker y su meta (started_at/date locales). No hace I/O.

        La música no abre sesión: no hay estadísticas de escucha (decisión
        de producto). El historial sigue marcando lo escuchado, pero
        ``watch_sessions.jsonl`` solo registra películas y series.
        """
        try:
            if isinstance(item, dict) and str(item.get("kind") or "") == "music":
                self._session_tracker = None
                self._session_meta = None
                self._session_open = False
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_sessions.py:_start_session fallo ignorado: %r", exc)
        try:
            from datetime import datetime as _dt

            from core import watch_sessions as _ws

            now = _dt.now().astimezone()
            self._session_meta = _ws.build_session_meta(
                dict(item), now.isoformat(), now.date().isoformat()
            )
            self._session_tracker = _ws.SessionTracker()
            self._session_open = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_sessions.py:_start_session fallo ignorado: %r", exc)
            self._session_tracker = None
            self._session_meta = None
            self._session_open = False
        # Heartbeat (Fase 1): checkpoint cada SESSION_HEARTBEAT_MS
        # mientras la sesión siga abierta. Se crea una sola vez.
        try:
            timer = getattr(self, "_session_heartbeat_timer", None)
            if timer is None:
                timer = QTimer(self)
                timer.setInterval(SESSION_HEARTBEAT_MS)
                try:
                    timer.setTimerType(Qt.TimerType.CoarseTimer)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_sessions.py:_start_session fallo ignorado: %r", exc)
                timer.timeout.connect(self._on_session_heartbeat)
                self._session_heartbeat_timer = timer
            if self._session_open and not timer.isActive():
                timer.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_sessions.py:_start_session fallo ignorado: %r", exc)

    def _on_session_heartbeat(self) -> None:
        """Checkpoint periódico de la sesión (nunca lanza)."""
        try:
            if self._session_open:
                self._flush_session_checkpoint()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_sessions.py:_on_session_heartbeat fallo ignorado: %r", exc)

    def _stop_session_heartbeat(self) -> None:
        try:
            timer = getattr(self, "_session_heartbeat_timer", None)
            if timer is not None:
                timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_sessions.py:_stop_session_heartbeat fallo ignorado: %r", exc)

    def _feed_session(self) -> None:
        """Alimenta el tracker con la posición/estado actuales. Nunca lanza."""
        try:
            tracker = self._session_tracker
            if tracker is None or not self._session_open:
                return
            if self._player is None:
                return
            try:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                playing = (
                    self._player.playbackState() == _P.PlaybackState.PlayingState
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_sessions.py:_feed_session fallo ignorado: %r", exc)
                return
            tracker.feed(self._position_ms, playing, time.monotonic())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_sessions.py:_feed_session fallo ignorado: %r", exc)

    def _flush_session_pause(self) -> None:
        """Checkpoint en pausa (compat): delega en el checkpoint común."""
        self._flush_session_checkpoint()

    def _flush_session_checkpoint(self) -> None:
        """Checkpoint de sesión: si hay >= 10 s, escribe el segmento.

        Evita duplicar dividiendo la sesión en segmentos: tras un append
        con éxito se renueva ``started_at``/``date`` y se reinicia el
        acumulado; el cierre final solo escribe el resto pendiente.
        Usado en pausa, en el heartbeat periódico y en guardados pasivos.
        """
        try:
            tracker = self._session_tracker
            if tracker is None or not self._session_open:
                return
            if tracker.seconds() < 10.0:
                return
            from datetime import datetime as _dt

            from core import watch_sessions as _ws

            record = tracker.finalize(self._session_meta or {})
            if record is None:
                return
            if not _ws.append_session(record, path=self._session_file):
                logger.warning(
                    "player: checkpoint de sesión no escrito para %s",
                    record.get("path"),
                )
                return
            now = _dt.now().astimezone()
            meta = dict(self._session_meta or {})
            meta["started_at"] = now.isoformat()
            meta["date"] = now.date().isoformat()
            self._session_meta = meta
            tracker.reset()
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.warning(
                "player: checkpoint de sesión perdido por excepción",
                exc_info=True,
            )

    def _close_session(self) -> None:
        """Cierra y escribe la sesión si dura >= 10 s. Idempotente."""
        try:
            tracker = self._session_tracker
            meta = self._session_meta
            if tracker is None or not self._session_open:
                return
            self._session_open = False
            self._stop_session_heartbeat()
            # El tracker/meta se anulan DESPUÉS de intentar escribir el
            # registro finalizado: si finalize/append lanzan, el
            # registro no se pierde en silencio (queda logueado abajo
            # y el estado sigue siendo consistente para el cierre).
            record = tracker.finalize(meta or {})
            self._session_tracker = None
            self._session_meta = None
            if record is None:
                return
            from core import watch_sessions as _ws

            if not _ws.append_session(record, path=self._session_file):
                logger.warning(
                    "player: cierre de sesión no escrito para %s (se conserva el resto)",
                    record.get("path"),
                )
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.warning(
                "player: cierre de sesión perdido por excepción",
                exc_info=True,
            )
