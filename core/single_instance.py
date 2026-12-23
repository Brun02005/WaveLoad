"""
core/single_instance.py
=======================
WaveLoad abierto una sola vez por carpeta de datos.

Dos ventanas sobre la misma librería se pisan: una vuelve a descargar un archivo
y la otra lo sigue mostrando como perdido, las dos escriben la misma base. Al
abrir WaveLoad otra vez, la copia nueva le pide a la que ya está que se muestre
y se cierra.

El candado es un archivo con el PID adentro (QLockFile): si la copia anterior se
colgó o la mataron, el candado queda viejo y se toma igual. El aviso de
"mostrate" va por un canal local (QLocalServer), con el nombre derivado de la
carpeta de datos: una copia de prueba con otra carpeta no choca con la real.
"""

from __future__ import annotations

import getpass
import hashlib
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

logger = logging.getLogger(__name__)

LOCK_FILE_NAME = "waveload.lock"
_SHOW = b"show"
_TIMEOUT_MS = 1000


def channel_name(data_dir: Path) -> str:
    """Nombre del canal local: uno por usuario y carpeta de datos."""
    key = f"{getpass.getuser()}|{str(Path(data_dir).resolve()).lower()}"
    return "WaveLoad-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


class SingleInstance(QObject):
    """Toma el candado o avisa a la copia que ya lo tiene."""

    # Otra copia pidió que esta se muestre
    activation_requested = Signal()

    def __init__(self, data_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._name = channel_name(data_dir)
        self._lock = QLockFile(str(Path(data_dir) / LOCK_FILE_NAME))
        # Viejo sólo si el proceso que lo tomó ya no existe, nunca por tiempo:
        # una sesión larga de mezcla no puede perder el candado.
        self._lock.setStaleLockTime(0)
        self._server: QLocalServer | None = None
        self._sockets: list[QLocalSocket] = []

    def acquire(self) -> bool:
        """True si esta es la única copia. Si ya hay otra, le pide que se muestre
        y devuelve False."""
        if not self._lock.tryLock(100):
            self._notify_running()
            return False
        server = QLocalServer(self)
        # Un canal que quedó de una copia que se cerró mal impide escuchar.
        QLocalServer.removeServer(self._name)
        if not server.listen(self._name):
            # Sin canal la app anda igual: sólo no se puede traer al frente.
            logger.warning("No se pudo abrir el canal de instancia única: %s",
                           server.errorString())
        else:
            server.newConnection.connect(self._on_new_connection)
            self._server = server
        return True

    def release(self) -> None:
        # Las conexiones se cortan antes de cerrar el canal: en Windows una
        # lectura pendiente sobre un canal ya destruido tira abajo el proceso.
        for socket in self._sockets:
            socket.abort()
        self._sockets.clear()
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()

    def _notify_running(self) -> None:
        _allow_other_to_take_focus()
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(_TIMEOUT_MS):
            logger.info("WaveLoad ya está abierto pero no respondió al aviso.")
            return
        socket.write(_SHOW)
        socket.flush()
        socket.waitForBytesWritten(_TIMEOUT_MS)
        socket.disconnectFromServer()

    def _on_new_connection(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            self._sockets.append(socket)
            socket.readyRead.connect(lambda s=socket: self._on_ready_read(s))
            socket.disconnected.connect(lambda s=socket: self._forget(s))
            # El aviso pudo llegar antes de conectar la señal.
            if socket.bytesAvailable():
                self._on_ready_read(socket)

    def _forget(self, socket: QLocalSocket) -> None:
        if socket in self._sockets:
            self._sockets.remove(socket)
            socket.deleteLater()

    def _on_ready_read(self, socket: QLocalSocket) -> None:
        if bytes(socket.readAll()).strip() == _SHOW:
            self.activation_requested.emit()


def _allow_other_to_take_focus() -> None:
    """Windows no deja que un proceso de fondo se ponga adelante: la copia nueva,
    que es la que el usuario acaba de abrir, le cede ese permiso a la que ya está."""
    if sys.platform != "win32":
        return
    try:
        import ctypes  # noqa: PLC0415
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except Exception:  # noqa: BLE001
        pass


def bring_to_front(window) -> None:
    """Muestra la ventana aunque esté minimizada o detrás de otras."""
    if window.isMinimized():
        window.showNormal()
    window.show()
    window.raise_()
    window.activateWindow()
