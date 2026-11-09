"""
services/stream_analysis_service.py
===================================
BPM, tono y energía de un tema en línea sin bajarlo entero: se lee un pedazo del
stream, del cuerpo del tema, y se analiza con el mismo motor que la librería.

Los resultados quedan en memoria durante la sesión. Volver a una canción ya vista
no le pega de nuevo a la red.
"""

import logging
import threading
from typing import Callable, Optional

from services.analysis_service import AnalysisResult, AnalysisService

logger = logging.getLogger(__name__)

SAMPLE_RATE = 22050
# Salteando la intro, que suele no tener bombo ni el tono del tema.
WINDOW_START = 30.0
WINDOW_SECONDS = 45.0
# Con menos que esto, el BPM y el tono no son confiables.
MIN_SECONDS = 15.0


def _resolve(url: str) -> str:
    from services.stream_resolver_service import StreamResolverService  # noqa: PLC0415
    return StreamResolverService.resolve_audio_url(url)


def _decode(stream_url: str, start: float, duration: float):
    from infrastructure.audio_decoder import decode_pcm  # noqa: PLC0415
    return decode_pcm(stream_url, SAMPLE_RATE, channels=1, start=start, duration=duration, timeout=60.0)


class StreamAnalysisService:
    def __init__(self, resolve: Callable = _resolve, decode: Callable = _decode):
        self._resolve = resolve
        self._decode = decode
        self._cache: dict = {}
        self._lock = threading.Lock()

    def cached(self, url: str) -> Optional[AnalysisResult]:
        with self._lock:
            return self._cache.get(url)

    def analyze(self, url: str) -> AnalysisResult:
        """Bloquea. Lanza si no se pudo; un fallo no queda recordado."""
        known = self.cached(url)
        if known is not None:
            return known

        stream = self._resolve(url)
        samples = self._decode(stream, WINDOW_START, WINDOW_SECONDS)
        if samples.size < MIN_SECONDS * SAMPLE_RATE:
            # Un tema corto: el pedazo cayó sobre el final.
            samples = self._decode(stream, 0.0, WINDOW_SECONDS)
        if samples.size < MIN_SECONDS * SAMPLE_RATE:
            raise ValueError("El tema es demasiado corto para analizarlo.")

        result = AnalysisService.analyze_samples(samples, SAMPLE_RATE)
        with self._lock:
            self._cache[url] = result
        return result
