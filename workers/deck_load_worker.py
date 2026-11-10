"""
workers/deck_load_worker.py
===========================
Prepara un tema para la consola fuera del hilo de la interfaz: lo decodifica entero a
memoria, le calcula la grilla de beats y la forma de onda.
"""

import logging

from PySide6.QtCore import QObject, QRunnable, Signal

from core.utils import friendly_error_message
from services.deck_loader import load_deck_track

logger = logging.getLogger(__name__)


class DeckLoadSignals(QObject):
    loaded = Signal(int, int, object)   # deck, turno, LoadedTrack
    failed = Signal(int, int, str)      # deck, turno, motivo


class DeckLoadWorker(QRunnable):
    def __init__(self, deck: int, token: int, row: dict):
        super().__init__()
        self.deck = deck
        self.token = token
        self.row = row
        self.signals = DeckLoadSignals()

    def run(self):
        try:
            loaded = load_deck_track(self.row)
        except Exception as exc:  # noqa: BLE001 — se muestra en el deck
            logger.warning("No se pudo cargar en la consola: %s", exc)
            self._emit(self.signals.failed, self.deck, self.token, friendly_error_message(str(exc)))
            return
        self._emit(self.signals.loaded, self.deck, self.token, loaded)

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # la app se cerró durante la carga
