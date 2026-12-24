"""Subsistema PiP de ``PlayerWidget``: miniatura de vídeo al ocultar la app.

Hermano del fullscreen (`ui/player_fullscreen.py`): conmuta el
``VideoOutput`` del único ``QMediaPlayer`` a una ventana flotante
(`ui/pip_window.PipVideoWindow`) SIN detener ni recrear la reproducción.
La entrada/salida la gobierna OcioTab (al minimizar/ocultar la ventana
principal, al salir de la pestaña Ocio con un vídeo sonando o al
volver a ella); este mixin solo sabe adjuntar y desadjuntar la
ventana de vídeo. Nunca lanza.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("ui.player_widget")  # namespace histórico


class PlayerPipMixin:
    """Ventana flotante de vídeo (PiP). ``_is_pip`` = salida en la PiP."""

    # -- consulta --------------------------------------------------------
    def is_pip_active(self) -> bool:
        try:
            return bool(getattr(self, "_is_pip", False))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:is_pip_active fallo ignorado: %r", exc)
            return False

    # -- entrada/salida ---------------------------------------------------
    def enter_pip_video(self) -> bool:
        """Mueve el ``VideoOutput`` a la ventana PiP. False si no aplica.

        No aplica con: sin backend, sin item, modo audio (la PiP musical
        la muestra OcioTab), fullscreen activo o PiP ya activa.
        """
        try:
            if bool(getattr(self, "_is_pip", False)):
                return True
            if bool(getattr(self, "_is_fullscreen", False)):
                return False
            if bool(getattr(self, "_ended", False)):
                # Episodio terminado: sin miniatura (fotograma final).
                return False
            if bool(getattr(self, "_is_audio_mode", False)):
                return False
            item = getattr(self, "_item", None)
            if not isinstance(item, dict) or not item:
                return False
            if str(item.get("kind") or "") == "music":
                return False
            player = getattr(self, "_player", None)
            if player is None or getattr(self, "_video", None) is None:
                return False
            if not self._ensure_pip_window():
                return False
            win = getattr(self, "_pip_window", None)
            if win is None or getattr(win, "video_widget", None) is None:
                return False
            # Adjuntar ANTES de mostrar: el backend sigue sin pausa.
            player.setVideoOutput(win.video_widget)
            self._is_pip = True
            try:
                win.set_title(self._pip_title())
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug("ui/player_pip.py:enter_pip_video título fallo ignorado: %r", exc)
            try:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                win.set_playing(
                    player.playbackState() == _P.PlaybackState.PlayingState
                )
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug("ui/player_pip.py:enter_pip_video estado fallo ignorado: %r", exc)
            self._place_pip_window(win)
            try:
                win.show()
                win.raise_()
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:enter_pip_video show fallo ignorado: %r", exc)
            # La OSD embebida no debe flotar sobre la ventana oculta.
            try:
                ov = getattr(self, "_emb_overlay", None)
                if ov is not None:
                    ov.setVisible(False)
                timer = getattr(self, "_emb_follow_timer", None)
                if timer is not None:
                    timer.stop()
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:enter_pip_video OSD fallo ignorado: %r", exc)
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:enter_pip_video fallo ignorado: %r", exc)
            return False

    def exit_pip_video(self) -> None:
        """Devuelve el ``VideoOutput`` al vídeo embebido y oculta la PiP.

        Restaurar ANTES de ocultar (espejo de ``exit_fullscreen``): el
        backend sigue reproduciendo sin pausa ni pérdida de posición.
        Idempotente; sin PiP activa no hace nada.
        """
        try:
            if not bool(getattr(self, "_is_pip", False)):
                return
            player = getattr(self, "_player", None)
            video = getattr(self, "_video", None)
            if player is not None and video is not None:
                try:
                    player.setVideoOutput(video)
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/player_pip.py:exit_pip_video fallo ignorado: %r", exc)
            self._is_pip = False
            win = getattr(self, "_pip_window", None)
            if win is not None:
                try:
                    self._save_pip_geometry(win)
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/player_pip.py:exit_pip_video guardar fallo ignorado: %r", exc)
                try:
                    win.hide()
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/player_pip.py:exit_pip_video ocultar fallo ignorado: %r", exc)
            # La ventana principal vuelve a verse: recolocar su OSD.
            try:
                sync = getattr(self, "_sync_emb_overlay", None)
                if callable(sync):
                    sync()
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:exit_pip_video OSD fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:exit_pip_video fallo ignorado: %r", exc)

    def _cleanup_pip(self) -> None:
        """Sale de la PiP y destruye su ventana (shutdown / destroyed)."""
        try:
            self.exit_pip_video()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_cleanup_pip salida fallo ignorado: %r", exc)
        try:
            win = getattr(self, "_pip_window", None)
            if win is not None:
                try:
                    win.hide()
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/player_pip.py:_cleanup_pip ocultar fallo ignorado: %r", exc)
                try:
                    win.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/player_pip.py:_cleanup_pip destruir fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_cleanup_pip fallo ignorado: %r", exc)
        self._pip_window = None
        self._is_pip = False

    # -- construcción perezosa -------------------------------------------
    def _ensure_pip_window(self) -> bool:
        """Crea (una vez) y conecta la ventana PiP. False sin backend."""
        try:
            if getattr(self, "_pip_window", None) is not None:
                return True
            from ui.pip_window import PipVideoWindow

            win = PipVideoWindow()
            try:
                win.restore_requested.connect(self._on_pip_restore_requested)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:_ensure_pip_window restore fallo ignorado: %r", exc)
            try:
                win.close_requested.connect(self._on_pip_close_requested)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:_ensure_pip_window close fallo ignorado: %r", exc)
            try:
                win.play_pause_requested.connect(self._on_pip_play_pause)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:_ensure_pip_window play fallo ignorado: %r", exc)
            try:
                win.geometry_released.connect(self._on_pip_geometry_released)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:_ensure_pip_window geo fallo ignorado: %r", exc)
            try:
                win.destroyed.connect(self._on_pip_window_destroyed)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/player_pip.py:_ensure_pip_window destroyed fallo ignorado: %r", exc)
            self._pip_window = win
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_ensure_pip_window fallo ignorado: %r", exc)
            self._pip_window = None
            return False

    # -- slots de la ventana ---------------------------------------------
    def _on_pip_restore_requested(self) -> None:
        """«Volver»: lo consume OcioTab/MainWindow (muestra la app).

        Al mostrarse, MainWindow llama a ``exit_pip`` que devuelve el
        ``VideoOutput`` ANTES de enseñar la ventana principal.
        """
        try:
            sig = getattr(self, "pip_restore_requested", None)
            if sig is not None:
                sig.emit()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_restore_requested fallo ignorado: %r", exc)
        # Sin puente (uso directo en tests): salir de la PiP en local.
        try:
            self.exit_pip_video()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_restore_requested fallback fallo ignorado: %r", exc)

    def _on_pip_close_requested(self) -> None:
        """✕ de la PiP de vídeo: OcioTab pausa si suena y la suprime.

        Sin puente (tests directos) se sale de la PiP en local; la
        reproducción continúa en segundo plano, no se detiene nada.
        """
        try:
            sig = getattr(self, "pip_close_requested", None)
            if sig is not None:
                sig.emit()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_close_requested fallo ignorado: %r", exc)
        try:
            self.exit_pip_video()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_close_requested fallback fallo ignorado: %r", exc)

    def _on_pip_play_pause(self) -> None:
        try:
            toggle = getattr(self, "toggle_play", None)
            if callable(toggle):
                toggle()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_play_pause fallo ignorado: %r", exc)

    def _on_pip_geometry_released(self) -> None:
        try:
            win = getattr(self, "_pip_window", None)
            if win is not None:
                self._save_pip_geometry(win)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_geometry_released fallo ignorado: %r", exc)

    def _on_pip_window_destroyed(self, _obj: Any = None) -> None:
        """La ventana murió fuera de exit: devolver la salida y limpiar."""
        try:
            was_pip = bool(getattr(self, "_is_pip", False))
            self._is_pip = False
            self._pip_window = None
            if was_pip:
                player = getattr(self, "_player", None)
                video = getattr(self, "_video", None)
                if player is not None and video is not None:
                    player.setVideoOutput(video)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_on_pip_window_destroyed fallo ignorado: %r", exc)

    # -- título / geometría ----------------------------------------------
    def _pip_title(self) -> str:
        try:
            item = getattr(self, "_item", None) or {}
            if isinstance(item, dict):
                title = str(item.get("title") or "")
                subtitle = str(item.get("subtitle") or "")
                if title and subtitle and item.get("kind") == "series":
                    return f"{title} · {subtitle}"
                return title or subtitle or "DevHub"
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_pip.py:_pip_title fallo ignorado: %r", exc)
        return "DevHub"

    def _place_pip_window(self, win: Any) -> None:
        """Restaura la geometría recordada o ancla abajo a la derecha."""
        try:
            geo = self._pip_saved_geometry()
            if geo is not None:
                try:
                    win.setFixedSize(geo[2], geo[3])
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug("ui/player_pip.py:_place_pip_window tamaño fallo ignorado: %r", exc)
                win.setGeometry(*geo)
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_place_pip_window recordada fallo ignorado: %r", exc)
        try:
            from ui.pip_window import PIP_DEFAULT_HEIGHT, PIP_DEFAULT_WIDTH

            screen = None
            getter = getattr(self, "_player_screen", None)
            if callable(getter):
                screen = getter()
            if screen is None:
                from PySide6.QtGui import QGuiApplication

                screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            avail = screen.availableGeometry()
            w = PIP_DEFAULT_WIDTH
            h = PIP_DEFAULT_HEIGHT + 26
            win.setFixedSize(w, h)
            win.move(avail.x() + avail.width() - w - 16,
                     avail.y() + avail.height() - h - 16)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_place_pip_window fallo ignorado: %r", exc)

    def _pip_saved_geometry(self) -> tuple[int, int, int, int] | None:
        try:
            from PySide6.QtCore import QSettings
            from PySide6.QtGui import QGuiApplication

            raw = str(QSettings("DevHub", "DevHub").value("ocio/pip_video_geometry", "") or "")
            parts = [int(p) for p in raw.split(",") if p.strip() != ""]
            if len(parts) != 4:
                return None
            x, y, w, h = parts
            if w < 160 or h < 90:
                return None
            # Fuera de todas las pantallas (monitor desenchufado): descartar.
            for scr in QGuiApplication.screens():
                if scr.availableGeometry().contains(x + w // 2, y + h // 2):
                    return x, y, w, h
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_pip_saved_geometry fallo ignorado: %r", exc)
        return None

    def _save_pip_geometry(self, win: Any) -> None:
        try:
            from PySide6.QtCore import QSettings

            geo = win.geometry()
            QSettings("DevHub", "DevHub").setValue(
                "ocio/pip_video_geometry",
                f"{geo.x()},{geo.y()},{geo.width()},{geo.height()}",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/player_pip.py:_save_pip_geometry fallo ignorado: %r", exc)
