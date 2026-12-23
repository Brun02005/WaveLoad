"""
workers/tracklist_worker.py
===========================
El analizador de tracklists fuera del hilo de la interfaz: leer el set, identificarlo
escuchando y buscar un tema en YouTube.
"""

import logging
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

from core.utils import friendly_error_message

logger = logging.getLogger(__name__)


class TracklistSignals(QObject):
    progress = Signal(int, str)              # token, qué está haciendo
    finished = Signal(int, object, str)      # token, Tracklist o None, error ("" si salió bien)


class TracklistWorker(QRunnable):
    def __init__(self, service, token: int, url: str, force: bool = False):
        super().__init__()
        self.service = service
        self.token = token
        self.url = url
        self.force = force
        self.signals = TracklistSignals()

    def run(self):
        result, error = None, ""
        try:
            result = self.service.analyze(self.url, self._say, self.force)
        except Exception as exc:  # noqa: BLE001 — se muestra en la pantalla
            logger.warning("No se pudo leer el set %s: %s", self.url, exc)
            error = friendly_error_message(str(exc))
        try:
            self.signals.finished.emit(self.token, result, error)
        except RuntimeError:
            pass  # la app se cerró mientras tanto

    def _say(self, text: str):
        try:
            self.signals.progress.emit(self.token, text)
        except RuntimeError:
            pass


class RecognitionSignals(QObject):
    progress = Signal(int, int, int, list)   # token, hechos, total, temas hasta ahora
    finished = Signal(int, list, str)        # token, temas, error


class RecognitionWorker(QRunnable):
    def __init__(self, service, token: int, url: str, duration):
        super().__init__()
        self.service = service
        self.token = token
        self.url = url
        self.duration = duration
        self._cancel = threading.Event()
        self.signals = RecognitionSignals()

    def cancel(self):
        self._cancel.set()

    def run(self):
        entries, error = [], ""
        try:
            entries = self.service.identify(self.url, self.duration, self._progress,
                                            cancelled=self._cancel.is_set)
        except Exception as exc:  # noqa: BLE001
            logger.warning("No se pudo escuchar el set %s: %s", self.url, exc)
            error = friendly_error_message(str(exc))
        try:
            self.signals.finished.emit(self.token, entries, error)
        except RuntimeError:
            pass

    def _progress(self, done: int, total: int, entries: list):
        try:
            self.signals.progress.emit(self.token, done, total, entries)
        except RuntimeError:
            pass


class LookupSignals(QObject):
    finished = Signal(int, object)           # posición del tema, Recommendation o None


class LookupWorker(QRunnable):
    """Busca un tema en YouTube para escucharlo o bajarlo."""

    def __init__(self, find, position: int, entry):
        super().__init__()
        self.find = find
        self.position = position
        self.entry = entry
        self.signals = LookupSignals()

    def run(self):
        try:
            found = self.find(self.entry)
        except Exception as exc:  # noqa: BLE001 — la fila dice que no lo encontró
            logger.info("No se encontró %s: %s", self.entry.search_query, exc)
            found = None
        try:
            self.signals.finished.emit(self.position, found)
        except RuntimeError:
            pass
