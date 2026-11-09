"""
services/transition_advisor.py
==============================
Mira dos temas y dice cómo conviene pasar de uno a otro: cuánto cambia el tempo, si el
tono choca y qué largo de rampa tiene sentido. Orienta; el oído decide.
"""

import math
from dataclasses import dataclass
from typing import Optional

from services.compatibility_service import harmonic_relation
from services.mix_engine import MODE_CUT, MODE_RAMP, fold_factor

# Hasta acá el oído lo toma como un solo golpe. Más, se escuchan dos: zapatean.
PHASE_OK_MS = 15.0
PHASE_WARN_MS = 30.0
# Con esta diferencia de tempo se separan en pocos compases, aunque ahora coincidan.
TEMPO_DRIFT = 0.002
# Por debajo de esto tarda mucho en notarse, pero a mano se puede afinar más.
TEMPO_CLOSE = 0.0004

# Hasta cuánto se banca una rampa según su largo, en proporción del tempo.
_SHORT_RAMP = 0.03
_MEDIUM_RAMP = 0.08
_LONG_RAMP = 0.16


@dataclass(frozen=True)
class TransitionAdvice:
    direction: str         # "up", "down" o "same"
    jump: float            # proporción de cambio de tempo, con signo
    uses_half_time: bool
    mode: str
    bars: int
    tempo_text: str
    key_text: str
    key_clash: bool
    technique: str


def _tempo_text(bpm_a, bpm_b, jump, folded):
    percent = abs(jump) * 100
    if percent < 0.3:
        base = f"Mismo tempo: {bpm_a:.1f} BPM"
    else:
        verbo = "Subís" if jump > 0 else "Bajás"
        base = f"{verbo} de {bpm_a:.1f} a {bpm_b:.1f} BPM ({percent:.1f} %)"
    return f"{base}, a {'doble' if folded == 2.0 else 'mitad de'} tiempo" if folded != 1.0 else base


def describe_phase(reading) -> tuple:
    """(estado, texto) del medidor. Estado: idle, ok, warn o clash."""
    if reading is None:
        return "idle", "Poné a sonar los dos para ver si se pisan"
    offset = abs(reading.offset_ms)
    gap = abs(reading.tempo_gap)
    if gap >= TEMPO_CLOSE:
        bpm = getattr(reading, "bpm", 0.0)
        difference = f"{gap * bpm:.2f} BPM" if bpm else f"{gap * 100:.1f} %"
        faster = "más rápido" if reading.tempo_gap > 0 else "más lento"
        if gap >= TEMPO_DRIFT:
            return "clash", f"B va {difference} {faster}: se van a separar"
        return "warn", f"Casi igual: B va {difference} {faster}"
    if offset <= PHASE_OK_MS:
        return "ok", "En fase: los golpes caen juntos"
    if offset <= PHASE_WARN_MS:
        return "warn", f"Casi: {offset:.0f} ms de diferencia"
    ahead = "B va adelantado" if reading.offset_ms > 0 else "B va atrasado"
    return "clash", f"Zapatean: {offset:.0f} ms, {ahead}"


def shifted_camelot(code: Optional[str], semitones: float) -> Optional[str]:
    """El tono real de un tema tocado sin keylock. Cada semitono son 7 pasos de la
    rueda."""
    if not code or code in ("—", ""):
        return None
    try:
        number, letter = int(str(code)[:-1]), str(code)[-1].upper()
    except ValueError:
        return None
    return f"{(number - 1 + 7 * round(semitones)) % 12 + 1}{letter}"


def semitones_for(rate: float) -> float:
    return 12.0 * math.log2(rate) if rate > 0 else 0.0


def advise(bpm_a: float, bpm_b: float, key_a: Optional[str], key_b: Optional[str]) -> TransitionAdvice:
    fold = fold_factor(bpm_b, bpm_a)
    target = bpm_b * fold
    jump = (target - bpm_a) / bpm_a
    size = abs(jump)
    direction = "same" if size < 0.003 else ("up" if jump > 0 else "down")

    if size <= _SHORT_RAMP:
        mode, bars = MODE_RAMP, 8
        technique = "Salto chico: una rampa de 8 compases casi no se nota."
    elif size <= _MEDIUM_RAMP:
        mode, bars = MODE_RAMP, 16
        technique = "Rampa de 16 compases, con keylock para que no cambie el tono."
    elif size <= _LONG_RAMP:
        mode, bars = MODE_RAMP, 32
        technique = "Salto grande: rampa larga, de 32 compases. Probá si se banca a tu oído."
    else:
        mode, bars = MODE_CUT, 1
        technique = ("Demasiada diferencia para una rampa: se escucharía forzado. Mejor un "
                     "corte limpio en un cambio de frase.")

    relation = harmonic_relation(key_a, key_b)
    if not key_a or not key_b or key_a == "—" or key_b == "—":
        key_text, clash = "Falta el tono de algún tema.", False
    elif relation:
        key_text, clash = f"Tono {key_a} a {key_b}: {relation[0]}.", False
    else:
        key_text, clash = f"Tono {key_a} a {key_b}: chocan. Mantené poco tiempo los dos juntos.", True

    return TransitionAdvice(direction, jump, fold != 1.0, mode, bars,
                            _tempo_text(bpm_a, target, jump, fold), key_text, clash, technique)
