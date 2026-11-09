"""
workers/stream_analysis_worker.py
=================================
Analiza un tema en línea fuera del hilo de la interfaz.
"""

import logging

from PySide6.QtCore import QObject, QRunnable, Signal

logger = logging.getLogger(__name__)


class StreamAnalysisSignals(QObject):
    # url, AnalysisResult o None si no se pudo
    finished = Signal(str, object)


class StreamAnalysisWorker(QRunnable):
    def __init__(self, service, url: str):
        super().__init__()
        self.service = service
        self.url = url
        self.signals = StreamAnalysisSignals()

    def run(self):
        try:
            result = self.service.analyze(self.url)
        except Exception as exc:  # noqa: BLE001 — la fila se queda sin datos, nada más
            logger.info("No se pudo analizar %s: %s", self.url, exc)
            result = None
        try:
            self.signals.finished.emit(self.url, result)
        except RuntimeError:
            pass  # la app se cerró durante el análisis
