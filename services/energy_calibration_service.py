"""
services/energy_calibration_service.py
======================================
La energía de cada tema, de 1 a 10, comparada con el resto de la librería.

Antes era sólo el volumen, y los masters de hoy son todos fuertes: casi todo daba 8, 9
o 10, y ninguna curva de energía podía funcionar. Ahora se combinan tres medidas que
distinguen un tema de pista de uno tranquilo aunque suenen igual de fuerte:

* el **volumen** (RMS en dB),
* la **densidad de golpes** (ataques por segundo),
* el **brillo** (cuánto de la señal está por encima de 2,5 kHz).

Y se pasa a una escala por percentiles de la propia librería: el tema del percentil 80
vale 8. Con pocos temas medidos no hay con qué comparar, y se usa la escala fija.
"""

import logging
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

WEIGHTS = (0.5, 0.3, 0.2)       # volumen, golpes, brillo
MIN_TRACKS = 10


def _robust_z(values: np.ndarray) -> np.ndarray:
    """Desvío respecto de la mediana, en rangos intercuartiles: un tema raro no corre
    la escala de todos los demás."""
    median = np.median(values)
    spread = np.subtract(*np.percentile(values, [75, 25]))
    return (values - median) / (spread if spread > 1e-9 else 1.0)


def calibrate(features: dict) -> dict:
    """``{track_id: (rms_db, ataques_por_segundo, brillo)}`` a ``{track_id: 1..10}``.
    Vacío si no alcanzan los temas para comparar."""
    ids = [i for i, f in features.items() if f is not None and all(v is not None for v in f)]
    if len(ids) < MIN_TRACKS:
        return {}
    matrix = np.array([features[i] for i in ids], dtype=np.float64)
    score = sum(w * _robust_z(matrix[:, col]) for col, w in enumerate(WEIGHTS))
    # Percentil de cada uno: el más bajo 0, el más alto 1, empates repartidos.
    order = np.argsort(np.argsort(score, kind="stable"), kind="stable")
    percentile = order / max(len(ids) - 1, 1)
    levels = np.clip(np.rint(1 + 9 * percentile), 1, 10).astype(int)
    return {track_id: int(level) for track_id, level in zip(ids, levels)}


def measure_features(y: np.ndarray, sr: int) -> Optional[tuple]:
    """Las tres medidas de un tramo de audio mono."""
    import librosa  # noqa: PLC0415
    from scipy.signal import butter, sosfilt  # noqa: PLC0415

    if y.size < sr * 5:
        return None
    rms = float(np.sqrt(np.mean(np.square(y, dtype=np.float64))))
    if rms < 1e-5:
        return None
    rms_db = 20.0 * np.log10(rms)
    onsets = librosa.onset.onset_detect(y=y, sr=sr, units="time")
    onset_rate = float(len(onsets)) / (y.size / sr)
    highs = sosfilt(butter(4, 2500, btype="high", fs=sr, output="sos"), y)
    brightness = float(np.sqrt(np.mean(np.square(highs, dtype=np.float64))) / rms)
    return (rms_db, onset_rate, brightness)


class EnergyCalibrator:
    """Recalcula la energía de toda la librería con lo que ya está medido: no hace falta
    volver a analizar nada para recalibrar."""

    def __init__(self, db, tagging_service=None):
        self.db = db
        self.tagging = tagging_service

    def recalibrate(self) -> list:
        """Devuelve los ids cuya energía cambió."""
        with self.db.get_connection() as conn:
            rows = conn.execute(
                "SELECT track_id, bpm, musical_key, energy_level, spectral_cutoff_hz,"
                " energy_rms_db, energy_onset_rate, energy_brightness FROM track_analysis"
            ).fetchall()
            features = {r[0]: (r[5], r[6], r[7]) for r in rows if r[5] is not None}
            levels = calibrate(features)
            changed = []
            for track_id, bpm, key, energy, cutoff, *_ in rows:
                level = levels.get(track_id)
                if level is None or (energy is not None and int(round(energy)) == level):
                    continue
                conn.execute("UPDATE track_analysis SET energy_level = ? WHERE track_id = ?",
                             (level, track_id))
                if self.tagging is not None:
                    self.tagging.sync_derived(track_id, bpm, key, level, conn=conn,
                                              spectral_cutoff=cutoff)
                changed.append(track_id)
        if changed:
            logger.info("Energía recalibrada en %d pistas", len(changed))
        return changed
