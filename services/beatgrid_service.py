"""
services/beatgrid_service.py
============================
Dónde cae cada golpe de un tema. Para mezclar no alcanza con el BPM: hace falta la
posición de los beats con precisión de milisegundos.

Se asume tempo constante, que es lo normal en música electrónica. Por eso la grilla
se resume en dos números, el tempo y dónde cae un beat. Los temas que no cumplen
con eso (una banda en vivo) dan una confianza baja, y la consola lo avisa.
"""

from dataclasses import dataclass
from typing import Optional

import numpy as np

ENVELOPE_RATE = 1000       # puntos por segundo de la curva de golpes
_LOWPASS_HZ = 160.0        # el bombo: el hi-hat a contratiempo no debe marcar el beat
_PHASE_RESOLUTION = 0.002  # segundos por casillero
_SMOOTH_SECONDS = 0.012    # más largo que un ciclo de bombo, para no medir su vibración
_ATTACK_LEVEL = 0.35       # dónde empieza el golpe, respecto de su pico
_CLICK_LOOKBACK = 0.04     # el clic del bombo llega antes que sus graves, hasta esto
_CLICK_SMOOTH = 0.003
_SEARCH_SPAN = 0.012       # ±1,2 % alrededor del tempo de partida
_SEARCH_STEPS = 121
_REFINE_STEPS = 41
# Por debajo de esta relación pico/promedio, no hay un pulso claro.
MIN_CONFIDENCE = 2.2


@dataclass(frozen=True)
class BeatGrid:
    bpm: float
    first_beat: float       # segundos del primer beat
    confidence: float = 0.0

    @property
    def period(self) -> float:
        return 60.0 / self.bpm

    @property
    def is_reliable(self) -> bool:
        return self.confidence >= MIN_CONFIDENCE

    def beat_at(self, seconds: float) -> float:
        """Número de beat, con decimales, en ese instante."""
        return (seconds - self.first_beat) / self.period

    def time_of(self, beat: float) -> float:
        return self.first_beat + beat * self.period

    def snap(self, seconds: float) -> float:
        """El beat más cercano a ese instante, dentro del tema."""
        return max(self.first_beat % self.period, self.time_of(round(self.beat_at(seconds))))


def precise_bpm(bpm: float) -> float:
    """El BPM para guardar: la grilla lo mide con milésimas, y casi todo lo que se produce
    en una computadora tiene un tempo entero. 127,999 es 128."""
    nearest = round(bpm)
    return float(nearest) if abs(bpm - nearest) < 0.03 else round(bpm, 2)


def _golpes(mono: np.ndarray, sample_rate: int, lowpass_hz: Optional[float]) -> np.ndarray:
    """Curva de cuánto sube la energía en cada milisegundo."""
    from scipy.signal import butter, sosfiltfilt  # noqa: PLC0415 — tarda en cargar
    y = mono
    if lowpass_hz:
        # Hacia los dos lados: un filtro normal llegaría unos milisegundos tarde.
        y = sosfiltfilt(butter(4, lowpass_hz, btype="low", fs=sample_rate, output="sos"), y)
    step = max(1, int(round(sample_rate / ENVELOPE_RATE)))
    usable = y.size - y.size % step
    envelope = np.abs(y[:usable]).reshape(-1, step).mean(axis=1)
    width = max(1, int(_SMOOTH_SECONDS * sample_rate / step))
    envelope = np.convolve(envelope, np.ones(width) / width, mode="same")
    rise = np.diff(envelope, prepend=envelope[:1])
    return np.maximum(rise, 0.0)


def _phase_histogram(onsets: np.ndarray, rate: float, bpm: float) -> np.ndarray:
    """Suma los golpes según en qué parte del beat cayeron. Si el tempo es el
    correcto, se apilan todos en el mismo lugar."""
    period = rate * 60.0 / bpm
    count = max(8, int(round(60.0 / bpm / _PHASE_RESOLUTION)))
    phases = np.arange(onsets.size) / period % 1.0
    bins = np.minimum((phases * count).astype(int), count - 1)
    return np.bincount(bins, weights=onsets, minlength=count)


def _sharpness(hist: np.ndarray) -> float:
    mean = hist.mean()
    return float(hist.max() / mean) if mean > 0 else 0.0


def _best_tempo(onsets: np.ndarray, rate: float, center: float, span: float, steps: int):
    best_bpm, best_hist, best_score = center, None, -1.0
    for bpm in np.linspace(center * (1 - span), center * (1 + span), steps):
        hist = _phase_histogram(onsets, rate, bpm)
        score = _sharpness(hist)
        if score > best_score:
            best_bpm, best_hist, best_score = float(bpm), hist, score
    return best_bpm, best_hist, best_score


def _attack_offset(mono: np.ndarray, sample_rate: int, bpm: float, phase_seconds: float) -> float:
    """Corrige dónde empieza el golpe promediando todos los beats del tema.

    Con el tempo ya fijo, los bombos se apilan justos y lo que no cae en el beat (la
    voz, un bajo que camina) se cancela. Sobre ese golpe promedio se ve el ataque con
    mucha más claridad que en uno solo. Devuelve la corrección en segundos.
    """
    from scipy.signal import butter, sosfiltfilt  # noqa: PLC0415 — tarda en cargar
    lows = sosfiltfilt(butter(4, _LOWPASS_HZ, btype="low", fs=sample_rate, output="sos"), mono)
    period = 60.0 / bpm
    half = int(period * sample_rate / 2)
    starts = phase_seconds + period * np.arange(int((mono.size / sample_rate - phase_seconds) / period))
    # Con los índices redondeados alcanza: el error es de una fracción de muestra.
    centers = np.round(starts * sample_rate).astype(np.int64)
    centers = centers[(centers >= half) & (centers + half < lows.size)]
    if centers.size < 8:
        return 0.0
    window = np.arange(-half, half)
    # El valor absoluto antes de promediar: un bombo puede venir con la fase invertida
    # respecto de otro, y sumados se cancelarían.
    stacked = np.abs(lows[(centers[:, None] + window[None, :])]).mean(axis=0)
    width = max(1, int(_SMOOTH_SECONDS * sample_rate))
    smooth = np.convolve(stacked, np.ones(width) / width, mode="same")
    quiet = float(np.percentile(smooth, 20))
    peak = int(np.argmax(smooth))
    level = quiet + (float(smooth[peak]) - quiet) * _ATTACK_LEVEL
    before = np.flatnonzero(smooth[:peak] < level)
    attack = int(before[-1]) + 1 if before.size else peak
    # El suavizado adelanta el ataque la mitad de su ancho.
    attack = int(attack + width / 2)

    # Los graves tardan en subir, y el clic del bombo llega antes. Un cue tiene que
    # arrancar ahí: si no, le corta el ataque al primer golpe.
    full = np.abs(mono[(centers[:, None] + window[None, :])]).mean(axis=0)
    click_width = max(1, int(_CLICK_SMOOTH * sample_rate))
    full = np.convolve(full, np.ones(click_width) / click_width, mode="same")
    start = max(0, attack - int(_CLICK_LOOKBACK * sample_rate))
    if start < attack < full.size:
        quiet = float(np.percentile(full, 20))
        level = quiet + (float(full[attack]) - quiet) * _ATTACK_LEVEL
        above = full[start:attack] >= level
        if above.any():
            if not above[0]:
                # La primera vez que sube: entre el clic y el cuerpo puede haber un hueco.
                attack = start + int(np.argmax(above)) + click_width // 2
            elif not above.all():
                # Venía sonando otra cosa: el golpe es lo que sube después de su último bache.
                attack = start + int(np.flatnonzero(~above)[-1]) + 1 + click_width // 2
    return (attack - half) / sample_rate


def estimate_grid(mono: np.ndarray, sample_rate: int, bpm_hint: Optional[float] = None) -> BeatGrid:
    """``bpm_hint`` es el tempo que ya se conoce, si hay. Sin él se lo estima."""
    mono = np.asarray(mono, dtype=np.float32)
    if bpm_hint is None or bpm_hint <= 0:
        from services.analysis_service import AnalysisService  # noqa: PLC0415
        bpm_hint = AnalysisService.estimate_bpm(mono, sample_rate)

    onsets = _golpes(mono, sample_rate, _LOWPASS_HZ)
    # Sin bajos claros (un tema acústico) se usa toda la señal.
    if onsets.sum() <= 0:
        onsets = _golpes(mono, sample_rate, None)
    rate = sample_rate / max(1, int(round(sample_rate / ENVELOPE_RATE)))

    bpm, _, _ = _best_tempo(onsets, rate, bpm_hint, _SEARCH_SPAN, _SEARCH_STEPS)
    step = bpm_hint * 2 * _SEARCH_SPAN / (_SEARCH_STEPS - 1)
    bpm, hist, score = _best_tempo(onsets, rate, bpm, step / bpm, _REFINE_STEPS)

    period = 60.0 / bpm
    peak = int(np.argmax(hist))
    # El centro de masa alrededor del pico da más precisión que el ancho de un bin.
    around = np.array([(peak + d) % hist.size for d in (-1, 0, 1)])
    weights = hist[around]
    offset = peak + float(np.dot(weights, (-1, 0, 1)) / max(weights.sum(), 1e-12))
    first_beat = ((offset + 0.5) / hist.size % 1.0) * period
    first_beat = (first_beat + _attack_offset(mono, sample_rate, bpm, first_beat)) % period
    return BeatGrid(round(bpm, 4), first_beat, round(score, 2))
