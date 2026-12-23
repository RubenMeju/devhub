"""Instancia única multiplataforma mediante QLocalServer/QLocalSocket.

Sin archivos de bloqueo permanentes: si la app muere, el socket local se
libera con el proceso (y se limpia un socket huérfano con
``QLocalServer.removeServer``). La segunda instancia envía ``"show"`` a
la primera y termina limpiamente.

Protocolo por líneas (UTF-8): ``show`` pide mostrar la ventana;
``play:<ruta>`` (una por línea, rutas sin saltos de línea) pide además
reproducir ese fichero en la instancia viva — es el canal de «Abrir
con DevHub» desde el gestor de archivos cuando la app ya corre.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_logger = logging.getLogger(__name__)

SERVER_NAME = "devhub-single-instance"

# Topes del protocolo por línea: una ruta legítima cabe en _MAX_LINE
# (PATH_MAX habitual es 4096 bytes); _MAX_BUFFER acota lo que un
# proceso local puede acumular sin mandar nunca un salto de línea.
_MAX_LINE_CHARS = 16384
_MAX_BUFFER_CHARS = 1024 * 1024


class SingleInstanceBusy(Exception):
    """Hay otra instancia en ejecución (ya se le pidió mostrarse)."""


class SingleInstance(QObject):
    """Escucha principal o sale si ya existe otra instancia."""

    def __init__(
        self,
        on_show_requested: Callable[[], None] | None = None,
        *,
        on_open_requested: Callable[[str], None] | None = None,
        open_paths: list[str] | None = None,
        parent: Any = None,
    ):
        super().__init__(parent)
        self._server: QLocalServer | None = None
        self._on_show = on_show_requested
        self._on_open = on_open_requested
        self._buffers: dict[int, str] = {}

        # ¿Hay servidor activo? Intentar conectar.
        probe = QLocalSocket()
        probe.connectToServer(SERVER_NAME)
        # 500 ms se quedaba corto en Windows bajo carga (named pipe):
        # el probe expiraba antes de vaciar el buffer y el
        # disconnectFromServer descartaba las rutas encoladas. Con
        # servidor ausente el connect falla al instante, así que el
        # timeout largo no penaliza el arranque normal.
        if probe.waitForConnected(2000):
            try:
                lines = ["show"]
                for path in open_paths or []:
                    # Una ruta por línea: las que traigan saltos no se
                    # pueden codificar en este protocolo mínimo.
                    if path and "\n" not in path and "\r" not in path:
                        lines.append(f"play:{path}")
                probe.write(("\n".join(lines) + "\n").encode("utf-8", "replace"))
                probe.flush()
                if not probe.waitForBytesWritten(2000):
                    # Segundo intento antes de cortar: desconectar con
                    # datos en vuelo los perdería en silencio.
                    probe.waitForBytesWritten(2000)
                # ACK del servidor (protocolo): en Windows, si el
                # cliente cierra el named pipe antes de que el servidor
                # acepte la conexión, los datos en vuelo se pierden.
                # Esperar el "ok" garantiza que leyó y despachó las
                # líneas antes de cortar; un servidor sin ACK agota el
                # plazo y se corta igual (best-effort). La espera
                # bombea processEvents en trozos: un waitForReadyRead
                # único bloquea sin entregar la señal newConnection
                # del servidor cuando ambos viven en el mismo hilo
                # (tests; en la app real son procesos distintos).
                ack_deadline = time.monotonic() + 2.0
                while time.monotonic() < ack_deadline:
                    if probe.waitForReadyRead(50):
                        try:
                            probe.readAll()
                        except (RuntimeError, AttributeError):
                            pass
                        break
                    QCoreApplication.processEvents()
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

    def set_on_open(self, callback: Callable[[str], None] | None) -> None:
        """Registra (o sustituye) el callback de "abrir/reproducir ruta"."""
        self._on_open = callback

    def _handle_connection(self) -> None:
        if self._server is None:
            return
        socket = self._server.nextPendingConnection()
        if socket is None:
            return
        # Leer las directivas (show/play:<ruta>) a medida que llegan; el
        # socket vive hasta desconectarse. Métodos enlazados (nunca
        # lambdas que capturen el socket: al destruirse con conexiones
        # vivas, PySide6 puede segfault) y sender() para identificarlo.
        # La lectura inmediata cubre al llamante manual (tests) y datos
        # ya encolados.
        socket.readyRead.connect(
            self._on_socket_ready, Qt.ConnectionType.UniqueConnection
        )
        socket.disconnected.connect(
            self._on_socket_disconnected, Qt.ConnectionType.UniqueConnection
        )
        self._read_socket(socket)

    def _on_socket_ready(self) -> None:
        socket = self.sender()
        if socket is not None:
            self._read_socket(socket)

    def _on_socket_disconnected(self) -> None:
        socket = self.sender()
        if socket is not None:
            self._socket_disconnected(socket)

    def _read_socket(self, socket: Any, *, final: bool = False) -> None:
        key = id(socket)
        try:
            data = bytes(socket.readAll()).decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - socket ajeno caído: ignorar
            _logger.debug("lectura de instancia única falló: %s", type(exc).__name__)
            self._buffers.pop(key, None)
            return
        text = self._buffers.get(key, "") + data
        if len(text) > _MAX_BUFFER_CHARS:
            # Emisor local abusivo/roto: cortar la conexión y olvidar
            # su buffer en vez de acumular sin límite.
            _logger.debug("instancia única: buffer excedido, conexión cortada")
            self._buffers.pop(key, None)
            try:
                socket.disconnectFromServer()
            except (RuntimeError, AttributeError):
                pass
            return
        lines = text.split("\n")
        if final:
            self._buffers.pop(key, None)
        else:
            # Último fragmento sin terminar: esperar al resto.
            self._buffers[key] = lines.pop() if lines else ""
        dispatched = 0
        for raw in lines:
            line = raw.strip()
            if line:
                self._dispatch_line(line)
                dispatched += 1
        # ACK al emisor cuando se despachó alguna línea completa:
        # confirma que llegaron antes de que cierre el socket
        # (crítico en Windows, donde cerrar el named pipe antes de
        # aceptar puede descartar los datos). Best-effort: si el
        # emisor ya cortó, la escritura se descarta sin ruido.
        if dispatched:
            try:
                socket.write(b"ok\n")
                socket.flush()
            except (RuntimeError, AttributeError, OSError):
                pass

    def _socket_disconnected(self, socket: Any) -> None:
        self._read_socket(socket, final=True)
        self._buffers.pop(id(socket), None)
        try:
            socket.deleteLater()
        except (RuntimeError, AttributeError):
            pass

    def _dispatch_line(self, line: str) -> None:
        if len(line) > _MAX_LINE_CHARS:
            _logger.debug("instancia única: línea excedida, descartada")
            return
        try:
            if line == "show":
                if self._on_show is not None:
                    self._on_show()
            elif line.startswith("play:"):
                path = line[len("play:"):]
                if path and self._on_open is not None:
                    self._on_open(path)
                elif path and self._on_show is not None:
                    # Sin callback de apertura: al menos mostrarse.
                    self._on_show()
        except Exception as exc:  # noqa: BLE001 - callback ajeno: nunca romper el bucle del servidor
            _logger.debug("callback de instancia única falló: %s", type(exc).__name__)

    def release(self) -> None:
        """Libera el servidor (también ocurre al destruir el objeto)."""
        self._buffers.clear()
        if self._server is not None:
            try:
                self._server.close()
            except RuntimeError:
                pass  # C++ ya destruido: nada que liberar
            self._server = None
