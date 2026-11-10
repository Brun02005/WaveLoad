"""
infrastructure/audio_output.py
==============================
Lleva al dispositivo de audio lo que genera ``MixEngine``, desde un hilo propio: si la
interfaz se traba un momento, la música sigue.

Usa QAudioSink, que ya viene con Qt, así que no suma dependencias al instalador.
"""

import logging

import numpy as np
from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

from services.mix_engine import HOP

logger = logging.getLogger(__name__)

_BUFFER_FRAMES = HOP * 6    # unos 140 ms: margen contra cortes sin sentirse retrasado
_TICK_MS = 5
_IDLE_TICKS_TO_RELEASE = 400  # 2 s en silencio y se suelta el dispositivo


class _Pump(QObject):
    failed = Signal(str)

    def __init__(self, engine, volume: float):
        super().__init__()
        self.engine = engine
        self.volume = volume
        self.underruns = 0
        self._sink = None
        self._io = None
        self._timer = None
        self._idle = 0
        self._as_int16 = False

    def _format(self, device):
        """Float si se puede; si la placa no lo acepta, 16 bits."""
        for sample_format, as_int16 in ((QAudioFormat.Float, False), (QAudioFormat.Int16, True)):
            fmt = QAudioFormat()
            fmt.setSampleRate(self.engine.sample_rate)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(sample_format)
            if device.isFormatSupported(fmt):
                self._as_int16 = as_int16
                return fmt
        return None

    def _bytes(self, block) -> bytes:
        if self._as_int16:
            return (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
        return block.tobytes()

    @property
    def _bytes_per_frame(self) -> int:
        return 4 if self._as_int16 else 8

    @Slot()
    def begin(self):
        self._idle = 0
        if self._sink is not None:
            return
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            self.failed.emit("No hay ninguna salida de audio disponible.")
            return
        fmt = self._format(device)
        if fmt is None:
            self.failed.emit("La salida de audio no acepta el formato de la consola.")
            return
        self._sink = QAudioSink(device, fmt)
        self._sink.setBufferSize(_BUFFER_FRAMES * self._bytes_per_frame)
        self._sink.setVolume(self.volume)
        self._io = self._sink.start()
        if self._io is None:
            self.failed.emit("No se pudo abrir la salida de audio.")
            self._sink = None
            return
        if self._timer is None:
            self._timer = QTimer(self)
            self._timer.setInterval(_TICK_MS)
            self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        if self._sink is None:
            return
        chunk = HOP * self._bytes_per_frame
        wrote = False
        try:
            while self._sink.bytesFree() >= chunk:
                self._io.write(self._bytes(self.engine.render(HOP)))
                wrote = True
        except Exception:  # noqa: BLE001 — sin esto un error mata el hilo en silencio
            logger.exception("Falló el audio de la consola")
            self.failed.emit("Se cortó la salida de audio.")
            self.release()
            return
        if wrote and self._sink.state().name == "IdleState":
            self.underruns += 1
        self._idle = 0 if self.engine.is_active() else self._idle + 1
        if self._idle >= _IDLE_TICKS_TO_RELEASE:
            self.release()

    @Slot()
    def release(self):
        if self._timer is not None:
            self._timer.stop()
        if self._sink is not None:
            self._sink.stop()
            self._sink.deleteLater()
        self._sink = None
        self._io = None


class AudioOutput(QObject):
    failed = Signal(str)
    _begin = Signal()
    _release = Signal()

    def __init__(self, engine, volume: float = 1.0, parent=None):
        super().__init__(parent)
        self._thread = QThread()
        self._thread.setObjectName("waveload-consola-audio")
        self.pump = _Pump(engine, volume)
        self.pump.moveToThread(self._thread)
        self._begin.connect(self.pump.begin)
        self._release.connect(self.pump.release)
        self.pump.failed.connect(self.failed)

    def ensure_running(self):
        # El hilo arranca recién la primera vez que algo suena.
        if not self._thread.isRunning():
            self._thread.start(QThread.TimeCriticalPriority)
        self._begin.emit()

    def shutdown(self):
        """Hay que llamarlo antes de salir: un QThread vivo al cerrar tira la app."""
        if self._thread.isRunning():
            self._release.emit()
            self._thread.quit()
            self._thread.wait(2000)
