"""Subsistema PiP de ``OcioTab``: miniatura al minimizar/ocultar la app.

- Vídeo: delega en ``PlayerWidget.enter_pip_video()`` (conmuta el
  ``VideoOutput`` a su ventana flotante, sin detener).
- Música: muestra ``PipMusicWindow`` (mini-reproductor flotante) y lo
  alimenta con la misma foto que al transporte y a la mini-barra global
  (``_music_push_state``); sus señales de intención reutilizan las APIs
  ``music_*`` del puente (`ocio_player_bridge`).
- Salir de la pestaña Ocio con un vídeo sonando entra con
  ``video_only=True`` (la música ya sigue con la mini-barra global:
  no se duplica en flotante).
- Restaurar (botón ⤢ de cualquier PiP) emite ``pip_restore_requested``;
  ``MainWindow`` muestra la ventana (si estaba oculta), aterriza en la
  pestaña Ocio y al hacerlo llama a ``exit_pip()``.

Todo defensivo (nunca lanza) y perezoso: las ventanas se crean al primer
uso. Sin reproducción activa, entrar/salir no hace nada.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("ui.ocio_tab")


class OcioPipMixin:
    # -- API pública para MainWindow --------------------------------------
    def enter_pip(self, *, video_only: bool = False) -> bool:
        """Muestra la miniatura solo si hay algo REPRODUCIÉNDOSE.

        Pausado/parado/terminado ⇒ sin PiP (minimización completa
        normal). Respeta la supresión del ✕ de la propia PiP hasta que
        la ventana principal vuelve a mostrarse. Con ``video_only``
        (cambio de pestaña) la música no abre flotante: ya manda la
        mini-barra global de ``MainWindow``.
        """
        try:
            if bool(getattr(self, "_pip_suppressed", False)):
                return False
            player = getattr(self, "_player_widget", None)
            if player is None:
                return False
            item = getattr(player, "_item", None) or getattr(self, "_player_item", None)
            if not isinstance(item, dict) or not item:
                return False
            snap = {}
            getter = getattr(player, "playback_snapshot", None)
            if callable(getter):
                try:
                    data = getter()
                    if isinstance(data, dict):
                        snap = data
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/ocio_pip.py:enter_pip snapshot fallo ignorado: %r", exc)
            # Solo en reproducción real: pausado/parado/terminado/búfer
            # de resume ⇒ minimización completa, sin miniatura. Ojo al
            # fin de episodio: Qt puede reportar Paused con ended=True,
            # por eso ended se comprueba antes que nada.
            if snap and (bool(snap.get("ended")) or not snap.get("playing")):
                return False
            kind = str(item.get("kind") or snap.get("kind") or "")
            if kind == "music":
                if video_only:
                    return False
                return self._show_pip_music()
            enter = getattr(player, "enter_pip_video", None)
            if callable(enter):
                return bool(enter())
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:enter_pip fallo ignorado: %r", exc)
            return False

    def exit_pip(self) -> None:
        """Sale de la PiP (restaura el vídeo embebido y oculta la musical).

        La llaman los caminos de «volver a la ventana» (restaurar,
        bandeja, cerrar el reproductor): limpia la supresión del ✕,
        porque mostrar la ventana es un gesto nuevo del usuario.
        """
        try:
            self._pip_suppressed = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:exit_pip supresión fallo ignorado: %r", exc)
        try:
            win = getattr(self, "_pip_music_window", None)
            if win is not None:
                try:
                    self._save_pip_music_geometry(win)
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/ocio_pip.py:exit_pip guardar fallo ignorado: %r", exc)
                try:
                    win.hide()
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/ocio_pip.py:exit_pip ocultar fallo ignorado: %r", exc)
            player = getattr(self, "_player_widget", None)
            exit_video = getattr(player, "exit_pip_video", None) if player is not None else None
            if callable(exit_video):
                exit_video()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:exit_pip fallo ignorado: %r", exc)

    def close_pip(self) -> None:
        """✕ de la PiP: PAUSA si está sonando y minimiza del todo.

        Es la acción de «cerrar» de la miniatura: si hay reproducción
        en marcha se pausa antes de ocultarla (nunca al revés: con el
        vídeo ya en pausa no se pulsa toggle, que reanudaría). La
        ventana principal sigue minimizada/oculta y la supresión evita
        que la PiP reaparezca hasta volver a mostrarla.
        """
        try:
            player = getattr(self, "_player_widget", None)
            getter = getattr(player, "playback_snapshot", None) if player is not None else None
            snap = getter() if callable(getter) else {}
            if isinstance(snap, dict) and snap.get("playing"):
                toggle = getattr(player, "toggle_play", None)
                if callable(toggle):
                    toggle()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:close_pip pausa fallo ignorado: %r", exc)
        try:
            self.ocultar_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:close_pip ocultar fallo ignorado: %r", exc)

    def ocultar_pip(self) -> None:
        """Oculta la miniatura y suprime su reaparición (sin pausar).

        La supresión dura hasta que la ventana principal vuelve a
        mostrarse (``exit_pip`` la limpia). La acción del botón ✕ es
        ``close_pip`` (pausa + esto); este método queda como primitive.
        """
        try:
            self.exit_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:ocultar_pip salida fallo ignorado: %r", exc)
        try:
            self._pip_suppressed = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:ocultar_pip supresión fallo ignorado: %r", exc)

    def _on_pip_close_requested(self) -> None:
        """✕ desde cualquier PiP (vídeo o música): pausar y ocultar."""
        try:
            self.close_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_on_pip_close_requested fallo ignorado: %r", exc)

    def is_pip_active(self) -> bool:
        try:
            win = getattr(self, "_pip_music_window", None)
            if win is not None and win.isVisible():
                return True
            player = getattr(self, "_player_widget", None)
            getter = getattr(player, "is_pip_active", None) if player is not None else None
            return bool(getter()) if callable(getter) else False
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:is_pip_active fallo ignorado: %r", exc)
            return False

    # -- restauración ------------------------------------------------------
    def _on_pip_restore_requested(self) -> None:
        """«Volver» desde una PiP: lo consume MainWindow (muestra la app)."""
        try:
            sig = getattr(self, "pip_restore_requested", None)
            if sig is not None:
                sig.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_on_pip_restore_requested fallo ignorado: %r", exc)

    # -- PiP musical --------------------------------------------------------
    def _show_pip_music(self) -> bool:
        try:
            win = self._ensure_pip_music_window()
            if win is None:
                return False
            self._place_pip_music_window(win)
            try:
                win.show()
                win.raise_()
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_show_pip_music show fallo ignorado: %r", exc)
            # Foto inicial con la cola ya reflejada.
            push = getattr(self, "_music_push_state", None)
            if callable(push):
                push()
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_show_pip_music fallo ignorado: %r", exc)
            return False

    def _ensure_pip_music_window(self) -> Any | None:
        try:
            win = getattr(self, "_pip_music_window", None)
            if win is not None:
                return win
            from ui.pip_window import PipMusicWindow

            win = PipMusicWindow()
            mini = win.mini
            # Mismo cableado de intenciones que el transporte Now Playing.
            try:
                mini.play_pause_requested.connect(self.music_toggle_play)
                mini.next_requested.connect(self.music_next_track)
                mini.prev_requested.connect(self.music_prev_track)
                mini.seek_requested.connect(lambda v: self.music_seek(int(v)))
                mini.seek_released_requested.connect(
                    lambda v: self.music_seek_final(int(v))
                )
                mini.volume_requested.connect(lambda v: self.music_set_volume(int(v)))
                mini.mute_requested.connect(self.music_toggle_mute)
                mini.shuffle_toggled.connect(
                    lambda on=False: self.music_set_shuffle(bool(on))
                )
                mini.repeat_requested.connect(self.music_cycle_repeat)
                mini.queue_requested.connect(self.show_music_queue_panel)
                mini.stop_requested.connect(self.music_stop)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_ensure_pip_music_window cableado fallo ignorado: %r", exc)
            try:
                mini.expand_requested.connect(self._on_pip_restore_requested)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_ensure_pip_music_window expand fallo ignorado: %r", exc)
            try:
                win.restore_requested.connect(self._on_pip_restore_requested)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_ensure_pip_music_window restore fallo ignorado: %r", exc)
            try:
                win.close_requested.connect(self._on_pip_close_requested)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_ensure_pip_music_window close fallo ignorado: %r", exc)
            try:
                win.geometry_released.connect(
                    lambda: self._save_pip_music_geometry(win)
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_ensure_pip_music_window geo fallo ignorado: %r", exc)
            try:
                win.destroyed.connect(self._on_pip_music_destroyed)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/ocio_pip.py:_ensure_pip_music_window destroyed fallo ignorado: %r", exc)
            self._pip_music_window = win
            return win
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_ensure_pip_music_window fallo ignorado: %r", exc)
            self._pip_music_window = None
            return None

    def _on_pip_music_destroyed(self, _obj: Any = None) -> None:
        try:
            self._pip_music_window = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_on_pip_music_destroyed fallo ignorado: %r", exc)

    def _place_pip_music_window(self, win: Any) -> None:
        try:
            geo = self._pip_music_saved_geometry()
            if geo is not None:
                win.setGeometry(*geo)
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_place_pip_music_window recordada fallo ignorado: %r", exc)
        try:
            from PySide6.QtGui import QGuiApplication

            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            avail = screen.availableGeometry()
            win.adjustSize()
            w = max(int(win.width()), 360)
            h = max(int(win.height()), 120)
            win.setFixedSize(w, h)
            win.move(avail.x() + avail.width() - w - 16,
                     avail.y() + avail.height() - h - 16)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_place_pip_music_window fallo ignorado: %r", exc)

    def _pip_music_saved_geometry(self) -> tuple[int, int, int, int] | None:
        try:
            from PySide6.QtCore import QSettings
            from PySide6.QtGui import QGuiApplication

            raw = str(QSettings("DevHub", "DevHub").value("ocio/pip_music_geometry", "") or "")
            parts = [int(p) for p in raw.split(",") if p.strip() != ""]
            if len(parts) != 4:
                return None
            x, y, w, h = parts
            if w < 240 or h < 80:
                return None
            for scr in QGuiApplication.screens():
                if scr.availableGeometry().contains(x + w // 2, y + h // 2):
                    return x, y, w, h
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_pip_music_saved_geometry fallo ignorado: %r", exc)
        return None

    def _save_pip_music_geometry(self, win: Any) -> None:
        try:
            from PySide6.QtCore import QSettings

            geo = win.geometry()
            QSettings("DevHub", "DevHub").setValue(
                "ocio/pip_music_geometry",
                f"{geo.x()},{geo.y()},{geo.width()},{geo.height()}",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_save_pip_music_geometry fallo ignorado: %r", exc)
