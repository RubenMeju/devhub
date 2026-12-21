"""Instancia única multiplataforma mediante QLocalServer/QLocalSocket.

Sin archivos de bloqueo permanentes: si la app muere, el socket local se
libera con el proceso (y se limpia un socket huérfano con
``QLocalServer.removeServer``). La segunda instancia envía ``"show"`` a la
primera y termina limpiamente.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_logger = logging.getLogger(__name__)

SERVER_NAME = "devhub-single-instance"


class SingleInstanceBusy(Exception):
    """Hay otra instancia en ejecución (ya se le pidió mostrarse)."""


class SingleInstance(QObject):
    """Escucha principal o sale si ya existe otra instancia."""

    def __init__(
        self,
        on_show_requested: Callable[[], None] | None = None,
        parent: Any = None,
    ):
        super().__init__(parent)
        self._server: QLocalServer | None = None
        self._on_show = on_show_requested

        # ¿Hay servidor activo? Intentar conectar.
        probe = QLocalSocket()
        probe.connectToServer(SERVER_NAME)
        if probe.waitForConnected(500):
            try:
                probe.write(b"show\n")
                probe.flush()
                probe.waitForBytesWritten(500)
            finally:
                probe.disconnectFromServer()
            raise SingleInstanceBusy()

        # Socket huérfano de un cierre inesperado: limpiar y reintentar.
        QLocalServer.removeServer(SERVER_NAME)
        server = QLocalServer(self)
        server.newConnection.connect(self._handle_connection)
        if not server.listen(SERVER_NAME):
            # No podemos garantizar instancia única; continuar sin ella
            # (mejor app duplicada que app que no arranca).
            server.deleteLater()
            self._server = None
            return
        self._server = server

    def set_on_show(self, callback: Callable[[], None] | None) -> None:
        """Registra (o sustituye) el callback de "mostrar ventana"."""
        self._on_show = callback

    def _handle_connection(self) -> None:
        if self._server is None:
            return
        socket = self._server.nextPendingConnection()
        if socket is None:
            return
        socket.deleteLater()
        if self._on_show is not None:
            try:
                self._on_show()
            except Exception as exc:  # noqa: BLE001 - callback ajeno: nunca romper el bucle del servidor
                _logger.debug("callback on_show falló: %s", type(exc).__name__)

    def release(self) -> None:
        """Libera el servidor (también ocurre al destruir el objeto)."""
        if self._server is not None:
            try:
                self._server.close()
            except RuntimeError:
                pass  # C++ ya destruido: nada que liberar
            self._server = None
