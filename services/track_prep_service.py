"""
services/track_prep_service.py
==============================
Deja temas listos para mezclar sin abrirlos en la Consola: afina el BPM con la grilla
de beats de todo el tema y marca los cues automáticos. Pensado para preparar un set
entero, o la librería, de una vez.

Respeta lo del usuario igual que en la Consola: los cues que marcó a mano no se tocan.
"""

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from services.auto_cue_service import analyze_structure
from services.beatgrid_service import estimate_grid, precise_bpm
from services.cue_service import TrackCues
from services.library_service import audio_path

logger = logging.getLogger(__name__)

# A esta frecuencia alcanza para la grilla y la estructura, y se decodifica el doble de rápido.
SAMPLE_RATE = 22050
# Un BPM guardado que difiere menos que esto ya está bien: no se reescribe.
_BPM_TOLERANCE = 0.05


@dataclass(frozen=True)
class PrepResult:
    track_id: str
    title: str
    bpm_before: Optional[float] = None
    bpm_after: Optional[float] = None
    cues_added: int = 0
    cues_kept: int = 0
    error: str = ""

    @property
    def bpm_changed(self) -> bool:
        return self.bpm_after is not None and self.bpm_before != self.bpm_after


def _decode(path) -> "object":
    from infrastructure.audio_decoder import decode_pcm  # noqa: PLC0415
    return decode_pcm(path, SAMPLE_RATE, channels=1, duration=20 * 60, timeout=300.0)


class TrackPrepService:
    def __init__(self, track_repository, cue_repository, tagging_service=None,
                 decode: Callable = _decode):
        self.tracks = track_repository
        self.cues = cue_repository
        self.tagging = tagging_service
        self._decode = decode

    def prepare(self, track, cues: bool = True, bpm: bool = True) -> PrepResult:
        track_id, title = str(track.id), track.title or ""
        path = audio_path(track)
        if path is None or not path.exists():
            return PrepResult(track_id, title, track.bpm, error="No se encuentra el archivo.")
        try:
            mono = self._decode(str(path))
        except Exception as exc:  # noqa: BLE001 — un tema que falla no frena al resto
            return PrepResult(track_id, title, track.bpm, error=f"No se pudo leer el audio: {exc}")

        grid = estimate_grid(mono, SAMPLE_RATE, bpm_hint=track.bpm)
        if not grid.is_reliable:
            return PrepResult(track_id, title, track.bpm,
                              error="No tiene un pulso claro: hay que marcarlo a mano.")

        new_bpm = track.bpm
        if bpm:
            measured = precise_bpm(grid.bpm)
            if track.bpm is None or abs(measured - track.bpm) >= _BPM_TOLERANCE:
                new_bpm = measured
                self.tracks.save_bpm(track.id, measured)
                if self.tagging is not None:
                    self.tagging.sync_derived(track_id, measured, track.key_camelot, track.energy,
                                              spectral_cutoff=track.spectral_cutoff)

        added = kept = 0
        if cues:
            structure = analyze_structure(mono, SAMPLE_RATE, grid)
            added, kept = TrackCues(track_id, self.cues).apply_suggestions(structure.suggestions)
        return PrepResult(track_id, title, track.bpm, new_bpm, added, kept)

    def prepare_many(self, tracks: Iterable, cues: bool = True, bpm: bool = True,
                     on_done: Optional[Callable] = None,
                     cancelled: Optional[threading.Event] = None) -> list:
        """De a uno: cada tema ocupa la CPU un par de segundos y esto corre de fondo."""
        results = []
        for track in tracks:
            if cancelled is not None and cancelled.is_set():
                break
            try:
                result = self.prepare(track, cues, bpm)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Falló la preparación de %s", track.title)
                result = PrepResult(str(track.id), track.title or "", track.bpm, error=str(exc))
            results.append(result)
            if on_done is not None:
                on_done(result)
        return results
