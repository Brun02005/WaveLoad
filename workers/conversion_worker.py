"""
workers/conversion_worker.py
============================
Convierte pistas de fondo, de a una, con cancelación.
"""

import logging
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

logger = logging.getLogger(__name__)


class ConversionSignals(QObject):
    progress = Signal(int, int, object)   # hechas, total, ConversionResult
    finished = Signal(list)


class ConversionWorker(QRunnable):
    def __init__(self, service, tracks: list, format_key: str, replace: bool):
        super().__init__()
        self.service = service
        self.tracks = tracks
        self.format_key = format_key
        self.replace = replace
        self.cancel_event = threading.Event()
        self.signals = ConversionSignals()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        results: list = []
        total = len(self.tracks)

        def on_done(result):
            results.append(result)
            self._emit(self.signals.progress, len(results), total, result)

        try:
            self.service.convert_many(self.tracks, self.format_key, self.replace,
                                      on_done=on_done, cancelled=self.cancel_event)
        except Exception:
            logger.exception("Falló la conversión en lote")
        self._emit(self.signals.finished, results)

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass
