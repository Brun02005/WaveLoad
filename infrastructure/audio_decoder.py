"""
infrastructure/audio_decoder.py
===============================
Decodifica audio a memoria con FFmpeg, desde un archivo o desde una URL de stream.
Devuelve muestras float32 sin pasar por un archivo temporal.
"""

import os
import subprocess
from typing import Optional

import numpy as np

from core.config import ffmpeg_executable


class AudioDecodeError(RuntimeError):
    pass


def decode_pcm(source, sample_rate: int, channels: int = 2, start: float = 0.0,
               duration: Optional[float] = None, timeout: float = 180.0) -> np.ndarray:
    """Devuelve ``(frames,)`` en mono o ``(frames, canales)`` si son más.

    ``start`` va antes de ``-i``: en un stream evita bajar lo que se saltea.
    """
    cmd = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start:
        cmd += ["-ss", str(start)]
    if duration:
        cmd += ["-t", str(duration)]
    cmd += ["-i", str(source), "-vn", "-ac", str(channels), "-ar", str(sample_rate),
            "-f", "f32le", "-"]
    try:
        result = subprocess.run(
            cmd, capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioDecodeError("La descarga del audio tardó demasiado.") from exc
    except OSError as exc:
        raise AudioDecodeError(f"No se pudo ejecutar FFmpeg: {exc}") from exc

    if result.returncode != 0 and not result.stdout:
        raise AudioDecodeError(result.stderr.decode("utf-8", "replace").strip()[-300:] or "FFmpeg falló.")
    samples = np.frombuffer(result.stdout, dtype=np.float32)
    frames = samples.size // channels
    if frames == 0:
        raise AudioDecodeError("El audio está vacío.")
    samples = samples[:frames * channels]
    return samples if channels == 1 else samples.reshape(frames, channels)
