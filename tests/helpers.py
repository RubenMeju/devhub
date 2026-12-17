"""Ayudas compartidas para tests Qt (sin lógica de producto).

Centraliza el patrón de teardown determinista de reproductores y el
bombeo de eventos: un PlayerWidget abandonado (solo ``shutdown()``)
se destruye en un GC arbitrario y sus filtros/eventos pendientes hacia
un C++ a medio destruir provocan segfault en el siguiente test que
bombee eventos (ver ``ui.player_widget._cleanup_fs``).

Uso (compatible unittest y pytest; este fichero nunca se colecta
porque no empieza por ``test_``):

    from helpers import qapp, teardown_player_widget
"""

from __future__ import annotations

from typing import Any


def qapp():  # type: ignore[no-untyped-def]
    """QApplication única del proceso (la crea si no existe)."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def pump(app=None, rounds: int = 20) -> None:
    """Bombea la cola de eventos Qt unas rondas (best-effort)."""
    if app is None:
        app = qapp()
    try:
        for _ in range(max(0, int(rounds))):
            app.processEvents()
    except Exception:
        pass


def wait_deleted(app, obj: Any, timeout_ms: int = 3000) -> None:
    """Bombea hasta destruir el C++ de ``obj`` o agotar timeout.

    Procesa explícitamente los ``DeferredDelete`` pendientes: sin esto
    un ``deleteLater`` anterior puede ejecutarse durante el event-loop
    de otro test posterior (segfault clásico de esta suite).
    """
    if obj is None:
        return
    try:
        import shiboken6

        if not shiboken6.isValid(obj):
            return
    except Exception:
        return
    done: dict[str, bool] = {}
    try:
        obj.destroyed.connect(lambda _o=None: done.__setitem__("ok", True))
    except Exception:
        pass
    try:
        from PySide6.QtCore import QCoreApplication, QElapsedTimer, QEvent

        timer = QElapsedTimer()
        timer.start()
        while not done.get("ok"):
            try:
                if not shiboken6.isValid(obj):
                    break
            except Exception:
                break
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            except Exception:
                pass
            try:
                app.processEvents()
            except Exception:
                break
            if timer.hasExpired(int(timeout_ms)):
                break
    except Exception:
        try:
            app.processEvents()
        except Exception:
            pass


def stop_timers(widget: Any, names=("_poll_timer", "_resume_timer", "_hide_timer",
                                   "_emb_follow_timer",
                                   "_session_heartbeat_timer",
                                   "_inhibit_grace_timer")) -> None:
    """Para los timers conocidos del reproductor (best-effort)."""
    for name in names:
        try:
            timer = getattr(widget, name, None)
            if timer is not None:
                timer.stop()
        except Exception:
            pass


def teardown_player_widget(widget: Any, app=None) -> None:
    """Cierre determinista de PlayerWidget (idempotente).

    Secuencia: shutdown() → parar timers → neutralizar el player
    (los dobles mock no se tocan como C++; el real se para y se
    suelta su fuente) → hide → deleteLater → bombeo hasta destruir.
    """
    if widget is None:
        return
    if app is None:
        app = qapp()
    try:
        widget.shutdown()
    except Exception:
        pass
    stop_timers(widget)
    try:
        from unittest.mock import Mock as _Mock

        player = getattr(widget, "_player", None)
        if isinstance(player, _Mock):
            try:
                widget._player = None
            except Exception:
                pass
        elif player is not None:
            try:
                player.stop()
            except Exception:
                pass
            try:
                from PySide6.QtCore import QUrl

                player.setSource(QUrl())
            except Exception:
                pass
            try:
                player.setVideoOutput(None)
            except Exception:
                pass
    except Exception:
        pass
    try:
        widget.hide()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        return
    wait_deleted(app, widget)
