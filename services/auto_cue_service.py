"""
services/auto_cue_service.py
============================
Lee la estructura de un tema y propone dónde van los cues, con los criterios que usa
un DJ: dónde se puede empezar a mezclarlo, dónde pega, dónde afloja y dónde sacarlo.

Se apoya en los graves de cada compás, porque en música de club eso marca las partes:
cuando el bombo y el bajo se van es un quiebre, y cuando vuelven es un drop. También
sirve para saber dónde empieza el compás: las partes cambian justo ahí.

Es una lectura de la energía, no entiende la música. Por eso se pueden mover o borrar,
y nunca pisan lo que marcó el usuario.
"""

from dataclasses import dataclass, replace
from typing import Optional

import numpy as np

from domain.cues import (
    HOT, LABEL_BEFORE_DROP, LABEL_BREAKDOWN, LABEL_DROP, LABEL_ENTRY, LABEL_EXIT, LABEL_SECOND_DROP,
    MEMORY, SLOT_BREAKDOWN, SLOT_DROP, SLOT_ENTRY, SLOT_EXIT, SLOT_SECOND_DROP,
)
from services.beatgrid_service import BeatGrid

BEATS_PER_BAR = 4
_LOWPASS_HZ = 160.0
# Un compás "tiene graves" si llega a esta parte de los compases fuertes del tema.
_HIGH_LEVEL = 0.45
_SILENCE_LEVEL = 0.02     # unos -34 dB: una intro de sólo platillos ya cuenta como música
# Una parte dura al menos esto: un fill de dos compases no es un quiebre.
MIN_SECTION_BARS = 4
# Para llamarla quiebre o drop tiene que durar más: 4 compases es una pausa o un fill.
_MIN_LANDMARK_BARS = 8
_BARS_BEFORE_DROP = 16
_OUTRO_REGION = 0.65      # una salida propia del tema empieza después de esta parte
_MIN_OUTRO_BARS = 8
_MAX_EXIT_BARS = 32
_MIN_BARS_TO_ANALYZE = 16


@dataclass(frozen=True)
class CueSuggestion:
    kind: str
    position: float
    label: str
    slot: Optional[int] = None


@dataclass(frozen=True)
class Section:
    start_bar: int
    end_bar: int
    high: bool


@dataclass(frozen=True)
class TrackStructure:
    grid: BeatGrid                 # con el beat 0 en el primer tiempo de un compás
    sections: tuple = ()
    suggestions: tuple = ()


def _beat_levels(signal: np.ndarray, sample_rate: int, times: np.ndarray) -> np.ndarray:
    """Energía entre cada par de instantes, en una pasada."""
    squares = np.concatenate(([0.0], np.cumsum(np.square(signal, dtype=np.float64))))
    edges = np.clip((times * sample_rate).astype(np.int64), 0, signal.size)
    spans = np.maximum(np.diff(edges), 1)
    return np.sqrt((squares[edges[1:]] - squares[edges[:-1]]) / spans)


def _bar_phase(levels: np.ndarray) -> int:
    """En qué beat (0 a 3) empieza el compás: donde más cambia la energía de una parte
    a la siguiente. Si el tema es parejo todo el tiempo, no hay de dónde saberlo."""
    best, best_score = 0, 0.0
    for phase in range(BEATS_PER_BAR):
        score = 0.0
        for beat in range(phase + BEATS_PER_BAR, levels.size - BEATS_PER_BAR, BEATS_PER_BAR):
            before = levels[beat - BEATS_PER_BAR:beat].mean()
            after = levels[beat:beat + BEATS_PER_BAR].mean()
            score += (after - before) ** 2
        if score > best_score:
            best, best_score = phase, score
    return best


def _sections(bars: np.ndarray) -> list:
    """Parte el tema en tramos con y sin graves, sin los que duran muy poco."""
    reference = float(np.percentile(bars, 90))
    if reference <= 0:
        return []
    states = list(bars >= reference * _HIGH_LEVEL)
    # Lo más corto se absorbe primero, y se repite hasta que no queda nada que absorber.
    while True:
        runs = []
        start = 0
        for i in range(1, len(states) + 1):
            if i == len(states) or states[i] != states[start]:
                runs.append((start, i))
                start = i
        short = [r for r in runs if r[1] - r[0] < MIN_SECTION_BARS]
        if not short or len(runs) == 1:
            return [Section(a, b, bool(states[a])) for a, b in runs]
        a, b = min(short, key=lambda r: r[1] - r[0])
        states[a:b] = [not states[a]] * (b - a)


def analyze_structure(mono: np.ndarray, sample_rate: int, grid: BeatGrid) -> TrackStructure:
    from scipy.signal import butter, sosfilt  # noqa: PLC0415 — tarda en cargar

    duration = mono.size / sample_rate
    period = grid.period
    first = int(np.ceil(grid.beat_at(0.0)))
    last = int(np.floor(grid.beat_at(duration)))
    if last - first < _MIN_BARS_TO_ANALYZE * BEATS_PER_BAR:
        return TrackStructure(grid)

    lows = sosfilt(butter(4, _LOWPASS_HZ, btype="low", fs=sample_rate, output="sos"), mono)
    beat_times = grid.time_of(np.arange(first, last + 1))
    low_levels = _beat_levels(lows, sample_rate, beat_times)
    full_levels = _beat_levels(mono, sample_rate, beat_times)

    phase = _bar_phase(low_levels)
    # El primer tiempo de compás que cae dentro del tema pasa a ser el beat 0.
    downbeat = beat_times[phase]
    if downbeat >= BEATS_PER_BAR * period:
        downbeat = downbeat % (BEATS_PER_BAR * period)
    aligned = replace(grid, first_beat=float(downbeat))

    count = (low_levels.size - phase) // BEATS_PER_BAR
    if count < _MIN_BARS_TO_ANALYZE:
        return TrackStructure(aligned)
    trimmed = phase + count * BEATS_PER_BAR
    bars_low = low_levels[phase:trimmed].reshape(count, BEATS_PER_BAR).mean(axis=1)
    bars_full = full_levels[phase:trimmed].reshape(count, BEATS_PER_BAR).mean(axis=1)
    sections = _sections(bars_low)
    if not sections:
        return TrackStructure(aligned)

    bar_start = beat_times[phase]

    def at(bar: int) -> float:
        return float(bar_start + bar * BEATS_PER_BAR * period)

    # Entrada: el primer compás que suena, sin el silencio del principio.
    audible = np.flatnonzero(bars_full >= float(np.percentile(bars_full, 90)) * _SILENCE_LEVEL)
    entry_bar = int(audible[0]) if audible.size else 0

    def long_enough(section) -> bool:
        return section.end_bar - section.start_bar >= _MIN_LANDMARK_BARS

    # La primera parte fuerte de verdad, sin contar algún golpe suelto de la intro.
    first_high = next((s for s in sections if s.high and long_enough(s)), None)

    # Drops: esa parte, y cada una que vuelve después de un quiebre de verdad.
    drops = []
    if first_high is not None and first_high.start_bar > entry_bar:
        drops.append(first_high)
    for i, section in enumerate(sections):
        if (i > 0 and section.high and long_enough(section) and section not in drops
                and first_high is not None and section.start_bar > first_high.start_bar
                and not sections[i - 1].high and long_enough(sections[i - 1])):
            drops.append(section)

    # Salida: la parte final sin graves, si el tema la tiene y le da el largo; si no,
    # unos compases antes del final, para tener tiempo de meter el próximo.
    tail = sections[-1]
    if (not tail.high and tail.start_bar >= count * _OUTRO_REGION
            and tail.end_bar - tail.start_bar >= _MIN_OUTRO_BARS):
        exit_bar = tail.start_bar
    else:
        # Un cuarto del tema, de a 8 compases: en un edit corto, 32 sería casi la mitad.
        exit_bars = max(8, min(_MAX_EXIT_BARS, count // 4 // 8 * 8))
        exit_bar = max(count - exit_bars, entry_bar + 1)

    breakdowns = [s for i, s in enumerate(sections)
                  if not s.high and i > 0 and long_enough(s) and s.start_bar < exit_bar
                  and first_high is not None and s.start_bar > first_high.start_bar]
    drops = [s for s in drops if s.start_bar < exit_bar]

    found = []

    def add(kind, bar, label, slot=None):
        found.append(CueSuggestion(kind, at(bar), label, slot))

    add(HOT, entry_bar, LABEL_ENTRY, SLOT_ENTRY)
    add(MEMORY, entry_bar, LABEL_ENTRY)
    if drops:
        add(HOT, drops[0].start_bar, LABEL_DROP, SLOT_DROP)
        warning = drops[0].start_bar - _BARS_BEFORE_DROP
        if warning > entry_bar:
            add(MEMORY, warning, LABEL_BEFORE_DROP)
        add(MEMORY, drops[0].start_bar, LABEL_DROP)
    if breakdowns:
        add(HOT, breakdowns[0].start_bar, LABEL_BREAKDOWN, SLOT_BREAKDOWN)
        add(MEMORY, breakdowns[0].start_bar, LABEL_BREAKDOWN)
    if len(drops) > 1:
        add(HOT, drops[1].start_bar, LABEL_SECOND_DROP, SLOT_SECOND_DROP)
        add(MEMORY, drops[1].start_bar, LABEL_SECOND_DROP)
    add(HOT, exit_bar, LABEL_EXIT, SLOT_EXIT)
    add(MEMORY, exit_bar, LABEL_EXIT)
    return TrackStructure(aligned, tuple(sections), tuple(found))
