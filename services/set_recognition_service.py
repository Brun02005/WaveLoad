"""
services/set_recognition_service.py
===================================
El último recurso del analizador de tracklists: escuchar el set. Se toma un pedazo
corto del audio cada tanto y se lo identifica con Shazam, como haría alguien con el
teléfono en la pista.

Qué esperar:

* Shazam reconoce temas publicados. Los IDs, edits caseros y mashups no aparecen.
* Un pedazo que cae en una transición puede dar el tema que entra o el que sale, o
  nada. Por eso se muestrea seguido y se juntan los resultados iguales seguidos.
* Usa el servicio de Shazam a través de ``shazamio``, que no es una API oficial:
  puede dejar de andar o limitar si se le pide mucho. Si no está instalado, la
  pantalla lo dice y el resto del analizador funciona igual.

Sin Qt: el reconocimiento, el audio y el corte se inyectan.
"""

import io
import logging
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from services.tracklist_service import TracklistEntry

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
SAMPLE_SECONDS = 12.0
# Un tema de un set dura de 3 a 6 minutos: con un pedazo por minuto no se pierde ninguno.
STEP_SECONDS = 60
# Salteando el primer medio minuto, que suele ser aplausos o silencio.
FIRST_SAMPLE = 30
# Pocos a la vez: es audio que se baja, y Shazam limita si se le pide mucho.
PARALLEL = 3
# Un set sin duración conocida se escucha hasta acá.
MAX_SECONDS = 6 * 3600


def is_available() -> bool:
    try:
        import shazamio  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


@dataclass(frozen=True)
class Heard:
    """Lo que dio un pedazo."""
    offset: int
    artist: str = ""
    title: str = ""

    @property
    def found(self) -> bool:
        return bool(self.title)

    @property
    def key(self) -> tuple:
        return (self.artist.casefold().strip(), self.title.casefold().strip())


def offsets(duration: Optional[int], step: int = STEP_SECONDS) -> list:
    end = min(int(duration), MAX_SECONDS) if duration else MAX_SECONDS
    last = max(FIRST_SAMPLE, end - int(SAMPLE_SECONDS))
    return list(range(FIRST_SAMPLE, last + 1, step)) or [0]


def merge(heard: list) -> list:
    """Los pedazos en orden, unidos en temas: el mismo tema seguido cuenta una vez, y
    un tema que vuelve más tarde (después de otro) cuenta de nuevo."""
    entries, last_key = [], None
    for item in sorted(heard, key=lambda h: h.offset):
        if not item.found:
            continue
        if item.key == last_key:
            continue
        if any((e.artist.casefold(), e.title.casefold()) == item.key for e in entries[-3:]):
            # Volvió el de hace un momento (el pedazo cayó en una mezcla larga).
            last_key = item.key
            continue
        last_key = item.key
        entries.append(TracklistEntry(len(entries) + 1, item.artist, item.title, item.offset))
    return entries


def to_wav(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(pcm)
    return buffer.getvalue()


# ------------------------------------------------------------------------------
# Acceso real
# ------------------------------------------------------------------------------

def _resolve(url: str) -> str:
    from services.stream_resolver_service import StreamResolverService  # noqa: PLC0415
    return StreamResolverService.resolve_audio_url(url)


def _decode(stream_url: str, start: float, duration: float):
    from infrastructure.audio_decoder import decode_pcm  # noqa: PLC0415
    return decode_pcm(stream_url, SAMPLE_RATE, channels=1, start=start, duration=duration, timeout=60.0)


def _shazam(wav: bytes) -> tuple:
    """(artista, tema), o ("", "") si no lo reconoció."""
    import asyncio  # noqa: PLC0415

    from shazamio import Shazam  # noqa: PLC0415

    answer = asyncio.run(Shazam().recognize(wav))
    track = (answer or {}).get("track") or {}
    return (track.get("subtitle") or "").strip(), (track.get("title") or "").strip()


# ------------------------------------------------------------------------------
# El servicio
# ------------------------------------------------------------------------------

class SetRecognitionService:
    def __init__(self, resolve: Callable = _resolve, decode: Callable = _decode,
                 recognize: Callable = _shazam, parallel: int = PARALLEL):
        self._resolve = resolve
        self._decode = decode
        self._recognize = recognize
        self._parallel = parallel

    def identify(self, url: str, duration: Optional[int],
                 on_progress: Optional[Callable[[int, int, list], None]] = None,
                 cancelled: Callable[[], bool] = lambda: False) -> list:
        """Bloquea. Va avisando (hechos, total, temas hasta ahora) para mostrar el
        avance y los temas a medida que aparecen. Si se cancela, devuelve lo que haya."""
        stream = self._resolve(url)
        points = offsets(duration)
        heard: list = []
        lock = threading.Lock()
        done = 0
        # Sin duración no se sabe dónde termina: el primer pedazo sin audio marca el
        # final, y lo que viene después ya no se pide (lo de antes, sí).
        end = [None]

        def past_the_end(offset: int) -> bool:
            return end[0] is not None and offset > end[0]

        def mark_end(offset: int):
            if duration is None:
                with lock:
                    end[0] = offset if end[0] is None else min(end[0], offset)

        def listen(offset: int) -> Heard:
            if cancelled() or past_the_end(offset):
                return Heard(offset)
            try:
                samples = self._decode(stream, float(offset), SAMPLE_SECONDS)
            except Exception as exc:  # noqa: BLE001 — un pedazo que falla no frena al resto
                logger.info("No se pudo leer el audio en %s s: %s", offset, exc)
                mark_end(offset)
                return Heard(offset)
            if samples.size < SAMPLE_RATE * 3:
                mark_end(offset)
                return Heard(offset)
            try:
                artist, title = self._recognize(to_wav(samples))
            except Exception as exc:  # noqa: BLE001
                logger.info("Shazam no respondió en %s s: %s", offset, exc)
                return Heard(offset)
            return Heard(offset, artist, title)

        with ThreadPoolExecutor(max_workers=self._parallel) as pool:
            for item in pool.map(listen, points):
                with lock:
                    heard.append(item)
                    done += 1
                    if on_progress:
                        on_progress(done, len(points), merge(heard))
                if cancelled() or past_the_end(item.offset):
                    pool.shutdown(wait=False, cancel_futures=True)
                    break
        return merge(heard)
