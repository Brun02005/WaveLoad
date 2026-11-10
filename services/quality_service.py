"""
services/quality_service.py
===========================
Estima la calidad real de un archivo de audio midiendo hasta dónde llegan sus
agudos, sin creerle al número del archivo.

Un MP3 "de 320 kbps" recomprimido desde un audio de 128 sigue cortando en 16 kHz:
lo perdido no vuelve. El corte del espectro es lo que delata eso, y es lo que se
escucha en un equipo de club.

Es una estimación: mide el ancho de banda, no otros artefactos de compresión. Un
tema con pocos agudos por producción (lo-fi, un vinilo viejo) también da bajo, y
eso sigue siendo cierto de lo que va a sonar.
"""

import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Una frecuencia "tiene contenido" si su energía media está a menos de esto del
# pico del espectro.
_CUTOFF_DB = -60.0
_FFT_SIZE = 4096
# Dos tramos, y gana el que llega más alto: una parte sin platillos no alcanza
# para condenar a un tema entero.
_SEGMENTS = ((30.0, 30.0), (90.0, 30.0))


def load_audio(path, sr: Optional[int] = None, offset: float = 0.0,
               duration: Optional[float] = None):
    """Decodifica a mono. Devuelve ``(muestras, sample_rate)``.

    librosa sólo lee lo que soporta libsndfile (MP3, WAV, FLAC, AIFF, OGG). Para
    el resto (M4A, los que la app permite importar) se decodifica con FFmpeg, que
    ya está en el proyecto.
    """
    import librosa  # noqa: PLC0415
    import soundfile  # noqa: PLC0415

    try:
        return librosa.load(str(path), sr=sr, mono=True, offset=offset, duration=duration)
    except soundfile.LibsndfileError:
        logger.debug("libsndfile no lee %s; se decodifica con FFmpeg", Path(path).name)

    from core.config import ffmpeg_executable  # noqa: PLC0415

    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        cmd = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y"]
        if offset:
            cmd += ["-ss", str(offset)]
        if duration:
            cmd += ["-t", str(duration)]
        cmd += ["-i", str(path), "-vn", "-ac", "1"]
        if sr:
            cmd += ["-ar", str(sr)]
        cmd.append(wav)
        subprocess.run(
            cmd, check=True, capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return librosa.load(wav, sr=None, mono=True)
    finally:
        try:
            os.remove(wav)
        except OSError:
            pass


def spectral_cutoff(samples, sample_rate: int) -> Optional[float]:
    """La frecuencia más alta (Hz) con contenido, o None si no hay qué medir."""
    import numpy as np  # noqa: PLC0415

    if samples is None or len(samples) < _FFT_SIZE:
        return None
    window = np.hanning(_FFT_SIZE)
    frames = np.lib.stride_tricks.sliding_window_view(samples, _FFT_SIZE)[::_FFT_SIZE // 2]
    power = (np.abs(np.fft.rfft(frames * window, axis=1)) ** 2).mean(axis=0)
    peak = power.max()
    if peak <= 1e-10:  # silencio
        return None
    db = 10 * np.log10(power / peak + 1e-15)
    above = np.where(db > _CUTOFF_DB)[0]
    if above.size == 0:
        return None
    return float(np.fft.rfftfreq(_FFT_SIZE, 1 / sample_rate)[above.max()])


def measure_file(path) -> Optional[float]:
    """El corte de agudos de un archivo en Hz, o None si no se pudo medir."""
    mejor = None
    for offset, duration in _SEGMENTS:
        samples, sample_rate = load_audio(path, offset=offset, duration=duration)
        cutoff = spectral_cutoff(samples, sample_rate)
        if cutoff is not None and (mejor is None or cutoff > mejor):
            mejor = cutoff
    if mejor is None:
        # Tema corto: los tramos cayeron después del final.
        samples, sample_rate = load_audio(path, duration=60.0)
        mejor = spectral_cutoff(samples, sample_rate)
    return mejor
