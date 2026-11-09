"""
services/deck_loader.py
=======================
Lo que un tema necesita para entrar a la consola: el audio en memoria, dónde caen sus
beats, su tono y la forma de onda. Sirve igual para un archivo o para un tema en línea
que todavía no se descargó.
"""

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from services.auto_cue_service import analyze_structure
from services.beatgrid_service import BeatGrid, estimate_grid
from services.mix_engine import SAMPLE_RATE

# Un set entero en un deck ocuparía gigas de memoria.
MAX_SECONDS = 20 * 60
WAVEFORM_RATE = 200        # puntos por segundo
_ANALYSIS_RATE = 22050
_BODY_START = 30.0
_BODY_SECONDS = 60.0


@dataclass(frozen=True)
class Waveform:
    rate: float            # puntos por segundo reales, con decimales
    full: np.ndarray       # 0..1, todo el espectro
    lows: np.ndarray       # 0..1, sólo graves: ahí se ven los bombos


@dataclass(frozen=True)
class LoadedTrack:
    row: dict
    samples: np.ndarray
    grid: BeatGrid
    key: Optional[str]
    waveform: Waveform
    suggestions: tuple = ()    # dónde irían los cues automáticos


def _known_float(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _known_text(value) -> Optional[str]:
    return value if value and value != "—" else None


def build_waveform(mono: np.ndarray, sample_rate: int = SAMPLE_RATE) -> Waveform:
    from scipy.signal import butter, sosfilt  # noqa: PLC0415 — tarda en cargar
    step = sample_rate // WAVEFORM_RATE
    usable = mono.size - mono.size % step
    if usable == 0:
        empty = np.zeros(1, dtype=np.float32)
        return Waveform(WAVEFORM_RATE, empty, empty)
    lows = sosfilt(butter(2, 160, btype="low", fs=sample_rate, output="sos"), mono[:usable])
    full_env = np.abs(mono[:usable]).reshape(-1, step).max(axis=1)
    low_env = np.abs(lows).reshape(-1, step).max(axis=1)
    scale = max(float(full_env.max()), 1e-6)
    # 44100 no se divide justo por 200: redondeado, el dibujo se iría corriendo respecto
    # del audio, 68 ms a los 30 segundos y cada vez más.
    return Waveform(sample_rate / step, (full_env / scale).astype(np.float32),
                    (low_env / scale).astype(np.float32))


def _decode(source: str, duration: float) -> np.ndarray:
    from infrastructure.audio_decoder import decode_pcm  # noqa: PLC0415
    return decode_pcm(source, SAMPLE_RATE, channels=2, duration=duration, timeout=300.0)


def _resolve(url: str) -> str:
    from services.stream_resolver_service import StreamResolverService  # noqa: PLC0415
    return StreamResolverService.resolve_audio_url(url)


def _analyze(mono: np.ndarray, sample_rate: int):
    from services.analysis_service import AnalysisService  # noqa: PLC0415
    return AnalysisService.analyze_samples(mono, sample_rate)


def load_deck_track(row: dict, decode: Callable = _decode, resolve: Callable = _resolve,
                    analyze: Callable = _analyze) -> LoadedTrack:
    """``row`` trae ``path``, o ``stream_url`` si es un tema en línea. Bloquea."""
    path = row.get("path") if not row.get("missing") else None
    source = path or resolve(row["stream_url"]) if (path or row.get("stream_url")) else None
    if not source:
        raise ValueError("Este tema no tiene un archivo para cargar.")

    samples = decode(str(source), MAX_SECONDS)
    mono = samples.mean(axis=1)
    bpm = _known_float(row.get("bpm"))
    key = _known_text(row.get("key"))
    if bpm is None or key is None:
        start = int(_BODY_START * SAMPLE_RATE) if mono.size > (_BODY_START + 20) * SAMPLE_RATE else 0
        step = SAMPLE_RATE // _ANALYSIS_RATE
        body = mono[start:start + int(_BODY_SECONDS * SAMPLE_RATE)]
        usable = body.size - body.size % step
        reduced = body[:usable].reshape(-1, step).mean(axis=1)
        result = analyze(reduced, SAMPLE_RATE // step)
        bpm = bpm or result.bpm
        key = key or result.key_camelot
    grid = estimate_grid(mono, SAMPLE_RATE, bpm_hint=bpm)
    suggestions = ()
    if grid.is_reliable:
        # También dice dónde empieza el compás: con eso las transiciones entran en el "uno".
        structure = analyze_structure(mono, SAMPLE_RATE, grid)
        grid, suggestions = structure.grid, structure.suggestions
    return LoadedTrack(row, samples, grid, key, build_waveform(mono), suggestions)
