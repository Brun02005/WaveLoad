"""
workers/track_prep_worker.py
============================
Corre ``TrackPrepService`` fuera del hilo de la interfaz, con cancelación.
"""

import logging
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

logger = logging.getLogger(__name__)


class TrackPrepSignals(QObject):
    progress = Signal(int, int, object)   # hechos, total, PrepResult
    finished = Signal(list)


class TrackPrepWorker(QRunnable):
    def __init__(self, service, tracks: list, cues: bool = True, bpm: bool = True):
        super().__init__()
        self.service = service
        self.tracks = tracks
        self.cues = cues
        self.bpm = bpm
        self.cancel_event = threading.Event()
        self.signals = TrackPrepSignals()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        results: list = []
        total = len(self.tracks)

        def on_done(result):
            results.append(result)
            self._emit(self.signals.progress, len(results), total, result)

        try:
            self.service.prepare_many(self.tracks, self.cues, self.bpm, on_done=on_done,
                                      cancelled=self.cancel_event)
        except Exception:
            logger.exception("Falló la preparación en lote")
        self._emit(self.signals.finished, results)

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # la app se cerró mientras preparaba
