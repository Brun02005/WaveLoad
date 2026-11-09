"""
workers/recommendation_worker.py
================================
Una búsqueda de recomendaciones en una fuente, fuera del hilo de la interfaz.
"""

import logging

from PySide6.QtCore import QObject, QRunnable, Signal

from core.utils import friendly_error_message

logger = logging.getLogger(__name__)


class RecommendationSignals(QObject):
    # token de la búsqueda, fuente, resultados, mensaje de error ("" si salió bien)
    finished = Signal(int, str, list, str)


class RecommendationWorker(QRunnable):
    def __init__(self, service, token: int, source: str, seed, force: bool = False):
        super().__init__()
        self.service = service
        self.token = token
        self.source = source
        self.seed = seed
        self.force = force
        self.signals = RecommendationSignals()

    def run(self):
        results, error = [], ""
        try:
            results = self.service.search(self.source, self.seed, self.force)
        except Exception as exc:  # noqa: BLE001 — se muestra en su sección, no tira la pantalla
            logger.warning("Falló la búsqueda en %s: %s", self.source, exc)
            error = friendly_error_message(str(exc))
        try:
            self.signals.finished.emit(self.token, self.source, results, error)
        except RuntimeError:
            pass  # la app se cerró durante la búsqueda: ya no hay a quién avisarle
