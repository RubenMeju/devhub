"""Subsistema de ``PlayerWidget`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.player_widget``: mismos metodos y
contratos; ``PlayerWidget`` compone este mixin y la API/
señales publicas no cambian.
"""

from __future__ import annotations

import logging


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


class PlayerNextMixin:
    def set_autoplay_enabled(self, enabled: bool) -> None:
        """Activa/desactiva la cuenta atrás de autoplay. Nunca lanza."""
        try:
            self._autoplay_enabled = bool(enabled)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:set_autoplay_enabled fallo ignorado: %r", exc)

    def set_autoplay_countdown(self, seconds: int) -> None:
        """Fija los segundos de cuenta atrás (media.autoplay_countdown_seconds).

        0 = siguiente episodio inmediato al terminar, sin cuenta visible.
        OcioTab lo sincroniza al abrir; Ajustes lo aplica en caliente.
        Nunca lanza.
        """
        try:
            from core.config import sanitize_autoplay_countdown

            self._autoplay_countdown_seconds = sanitize_autoplay_countdown(seconds)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/player_next.py:set_autoplay_countdown fallo ignorado: %r", exc)

    def _next_cards(self) -> list:
        """Tarjetas existentes (embebida + FS). Nunca lanza."""
        try:
            return [c for c in (self._next_card, self._next_card_fs)
                    if c is not None]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_next_cards fallo ignorado: %r", exc)
            return []

    def _next_active_card(self):
        """Tarjeta del modo actual (o la embebida si no hay FS)."""
        try:
            if bool(self._is_fullscreen) and self._next_card_fs is not None:
                return self._next_card_fs
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_next_active_card fallo ignorado: %r", exc)
        return self._next_card

    def _next_eligible(self) -> bool:
        """¿Tarjeta de siguiente? La fuente la declara el proveedor.

        ``_next_source`` lo fija ``open_item(next_source=...)`` desde
        OcioTab (``"series"`` = con tarjeta y cuenta atrás; ``"music"``
        = avance inmediato por cola, sin tarjeta). Sin fuente declarada
        (tests / aperturas directas) se conserva la deducción histórica
        por ``kind``.
        """
        try:
            if bool(self._next_dismissed):
                return False
            if self._next_item is None:
                return False
            source = str(getattr(self, "_next_source", "") or "")
            if source:
                return source == "series"
            item = self._item or {}
            return str(item.get("kind") or "") == "series"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_next_eligible fallo ignorado: %r", exc)
            return False

    def _fill_next_cards(self) -> None:
        """Rellena contenido (una vez por episodio). Nunca lanza."""
        try:
            nxt = self._next_item or {}
            item = self._item or {}
            show = str(nxt.get("show") or item.get("title") or "")
            season = nxt.get("season")
            episode = nxt.get("episode")
            ep_title = str(nxt.get("episode_title") or "")
            poster = nxt.get("poster")
            for card in self._next_cards():
                try:
                    card.set_next(show, season, episode, ep_title, poster)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_fill_next_cards fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_fill_next_cards fallo ignorado: %r", exc)

    def _sync_next_visibility(self) -> None:
        """Solo la tarjeta del modo actual puede estar visible."""
        try:
            active = self._next_active_card()
            any_visible = False
            for card in self._next_cards():
                try:
                    if card is active:
                        if card.state() != card.HIDDEN:
                            card.setVisible(True)
                            any_visible = True
                    else:
                        card.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_sync_next_visibility fallo ignorado: %r", exc)
            self._next_cards_hidden = not any_visible
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_sync_next_visibility fallo ignorado: %r", exc)

    def _hide_next_cards(self) -> None:
        """Oculta ambas (para timers). No toca flags. Nunca lanza."""
        try:
            for card in self._next_cards():
                try:
                    if card.is_counting():
                        return  # cuenta en curso: no interferir
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_hide_next_cards fallo ignorado: %r", exc)
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_hide_next_cards fallo ignorado: %r", exc)
            self._next_cards_hidden = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_hide_next_cards fallo ignorado: %r", exc)

    def _cancel_next_timers(self) -> None:
        """Para las cuentas sin cambiar estados ni flags. Nunca lanza."""
        try:
            for card in self._next_cards():
                try:
                    card.cancel_countdown()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_cancel_next_timers fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_cancel_next_timers fallo ignorado: %r", exc)

    def _reset_next_episode(self) -> None:
        """Episodio nuevo: oculta y limpia flags. Nunca lanza.

        El contenido se rellena aparte (``_fill_next_cards``) cuando el
        nuevo ``_next_item`` ya está asignado.
        """
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_reset_next_episode fallo ignorado: %r", exc)
            self._next_dismissed = False
            self._next_no_rearm = False
            self._next_cards_hidden = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_reset_next_episode fallo ignorado: %r", exc)

    def _start_next_countdown(self) -> None:
        """Cuenta atrás solo en la tarjeta activa. Nunca lanza."""
        try:
            if not bool(self._autoplay_enabled):
                return
            if bool(self._next_no_rearm):
                return
            active = self._next_active_card()
            if active is None:
                return
            try:
                if active.is_counting():
                    return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_next.py:_start_next_countdown fallo ignorado: %r", exc)
            try:
                seconds = int(getattr(self, "_autoplay_countdown_seconds", 8))
            except (TypeError, ValueError, OverflowError):
                seconds = 8
            seconds = max(0, min(30, seconds))
            if seconds == 0:
                # Inmediato: misma señal que al expirar la cuenta (la
                # tarjeta clampa start_countdown a mínimo 1 s).
                active.play_requested.emit()
                self._sync_next_visibility()
                return
            active.start_countdown(seconds)
            self._sync_next_visibility()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_start_next_countdown fallo ignorado: %r", exc)

    def _update_next_state(self) -> None:
        """Decide el estado de la tarjeta. Idempotente. Nunca lanza.

        Llamar SOLO al final de los slots existentes (nunca antes de la
        lógica actual ni dentro de ``_emit_save``).
        """
        try:
            if not self._next_eligible():
                self._hide_next_cards()
                return
            if bool(self._ended):
                # Al terminar: tarjeta + cuenta (solo autoplay ON).
                active = self._next_active_card()
                try:
                    counting = bool(active is not None and active.is_counting())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_update_next_state fallo ignorado: %r", exc)
                    counting = False
                if counting:
                    self._sync_next_visibility()
                    return
                for card in self._next_cards():
                    try:
                        card.show_finished()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_next.py:_update_next_state fallo ignorado: %r", exc)
                if bool(self._autoplay_enabled) and not bool(self._next_no_rearm):
                    self._start_next_countdown()
                else:
                    self._sync_next_visibility()
                return
            # Sugerencia en los últimos 30 s (con duración conocida).
            try:
                if bool(self._stopping) or bool(self._seeking_resume):
                    return
                duration = int(self._duration_ms or 0)
                position = int(self._position_ms or 0)
            except (TypeError, ValueError):
                return
            if duration <= 0:
                return
            try:
                if any(c.is_counting() for c in self._next_cards()):
                    self._sync_next_visibility()
                    return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_next.py:_update_next_state fallo ignorado: %r", exc)
            if 0 <= duration - position <= self.NEXT_SUGGEST_MS:
                active = self._next_active_card()
                try:
                    if (active is not None
                            and active.state() == active.SUGGESTION):
                        self._sync_next_visibility()
                        return
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_update_next_state fallo ignorado: %r", exc)
                for card in self._next_cards():
                    try:
                        card.show_suggestion()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_next.py:_update_next_state fallo ignorado: %r", exc)
                self._sync_next_visibility()
                return
            self._hide_next_cards()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_update_next_state fallo ignorado: %r", exc)

    def _relocate_next_card(self) -> None:
        """Cambio de modo: traslada el restante sin reiniciar. Nunca lanza."""
        try:
            cards = self._next_cards()
            if not cards:
                return
            remaining = 0
            prior = None
            for card in cards:
                try:
                    if card.state() != card.HIDDEN and prior is None:
                        prior = card.state()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_relocate_next_card fallo ignorado: %r", exc)
                try:
                    remaining = max(remaining, int(card.countdown_remaining()))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_relocate_next_card fallo ignorado: %r", exc)
            for card in cards:
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_relocate_next_card fallo ignorado: %r", exc)
            if prior is None:
                return
            active = self._next_active_card()
            if active is None:
                return
            if prior == active.COUNTDOWN and remaining > 0:
                active.start_countdown(remaining)
            elif prior == active.SUGGESTION:
                active.show_suggestion()
            else:
                active.show_finished()
            self._sync_next_visibility()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_relocate_next_card fallo ignorado: %r", exc)

    def _fit_next_card(self) -> None:
        """Ventanas pequeñas: tarjeta compacta sin póster. Nunca lanza."""
        try:
            card = self._next_card
            if card is None or not card.isVisible():
                return
            try:
                card.set_compact(int(self.width() or 0) < 640)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_next.py:_fit_next_card fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_fit_next_card fallo ignorado: %r", exc)

    def _note_manual_seek(self, target_ms: int) -> None:
        """Seek atrás durante la cuenta: cancela y no rearma. Nunca lanza."""
        try:
            counting = any(c.is_counting() for c in self._next_cards())
            if not counting:
                return
            try:
                position = int(self._position_ms or 0)
                target = int(target_ms)
            except (TypeError, ValueError):
                return
            if target < position - 2000:
                self._next_no_rearm = True
                self._cancel_next_timers()
                for card in self._next_cards():
                    try:
                        card.show_finished()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_next.py:_note_manual_seek fallo ignorado: %r", exc)
                self._sync_next_visibility()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_note_manual_seek fallo ignorado: %r", exc)

    def _on_next_cancel(self) -> None:
        """Botón Cancelar: para la cuenta, queda ▶ manual. Nunca lanza."""
        try:
            self._next_no_rearm = True
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.show_finished()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_on_next_cancel fallo ignorado: %r", exc)
            self._sync_next_visibility()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_on_next_cancel fallo ignorado: %r", exc)

    def _on_next_dismissed(self) -> None:
        """X: no reaparece en este episodio. Nunca lanza."""
        try:
            self._next_dismissed = True
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_next.py:_on_next_dismissed fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_next.py:_on_next_dismissed fallo ignorado: %r", exc)
