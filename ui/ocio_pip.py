"""Subsistema PiP de ``OcioTab``: miniatura de vídeo al minimizar/ocultar.

- Vídeo: delega en ``PlayerWidget.enter_pip_video()`` (conmuta el
  ``VideoOutput`` a su ventana flotante, sin detener).
- Música: minimizado simple (sigue sonando, sin flotante); su
  mini-vista es el modo compacto de la app (botón «—» de la barra de
  título) y fuera de Ocio manda la mini-barra global.
- La PiP SOLO se abre al minimizar/ocultar la ventana principal con
  un vídeo en reproducción. Cambiar de pestaña no la abre: un vídeo
  se pausa y guarda (``pause_video_and_save``).
- Restaurar (botón ⤢ de la PiP) emite ``pip_restore_requested``;
  ``MainWindow`` muestra la ventana (si estaba oculta), aterriza en la
  pestaña Ocio y al hacerlo llama a ``exit_pip()``.

Todo defensivo (nunca lanza) y perezoso: la ventana se crea al primer
uso. Sin reproducción activa, entrar/salir no hace nada.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("ui.ocio_tab")


class OcioPipMixin:
    # -- API pública para MainWindow --------------------------------------
    def enter_pip(self) -> bool:
        """Muestra la miniatura solo si hay algo REPRODUCIÉNDOSE.

        Único disparador: minimizar/ocultar la ventana principal
        (MainWindow lo invoca desde ``changeEvent``/``closeEvent``).
        Pausado/parado/terminado ⇒ sin PiP (minimización completa
        normal). Respeta la supresión del ✕ de la propia PiP hasta que
        la ventana principal vuelve a mostrarse.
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
                # Sin flotante musical: minimizado simple sonando
                # (la mini-vista musical es el modo compacto, por «—»).
                return False
            enter = getattr(player, "enter_pip_video", None)
            if callable(enter):
                return bool(enter())
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:enter_pip fallo ignorado: %r", exc)
            return False

    def exit_pip(self) -> None:
        """Sale de la PiP (restaura el vídeo embebido).

        La llaman los caminos de «volver a la ventana» (restaurar,
        bandeja, cerrar el reproductor): limpia la supresión del ✕,
        porque mostrar la ventana es un gesto nuevo del usuario.
        """
        try:
            self._pip_suppressed = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:exit_pip supresión fallo ignorado: %r", exc)
        try:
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
        """✕ desde la PiP de vídeo: pausar y ocultar."""
        try:
            self.close_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_pip.py:_on_pip_close_requested fallo ignorado: %r", exc)

    def is_pip_active(self) -> bool:
        try:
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
