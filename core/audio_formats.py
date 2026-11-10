"""
core/audio_formats.py
=====================
Los formatos en que se puede guardar una descarga, y qué se le pide a yt-dlp.

El mejor audio que da YouTube es Opus (corte en ~20 kHz), pero ni Rekordbox ni
los CDJ lo leen; AAC y el audio de los videos cortan en ~16 kHz. Por eso se baja
siempre Opus y se guarda en un formato que el DJ pueda usar: MP3 (pierde muy
poco y lo lee todo) o AIFF / FLAC / WAV, que no agregan ninguna pérdida.
"""

from dataclasses import dataclass
from pathlib import Path

# Qué se baja. Con los clientes por defecto de yt-dlp, "bestaudio" es Opus 251.
YTDLP_AUDIO_FORMAT = "bestaudio/best"

# Sólo como segundo intento. Forzarlos siempre deja un único formato disponible:
# el 18, un video de 360p con audio de ~96 kbps. Así salieron las primeras
# descargas de la app: decían 320 kbps y cortaban en 16 kHz.
YTDLP_FALLBACK_ARGS = {"youtube": {"player_client": ["web", "android", "tv"]}}


@dataclass(frozen=True)
class OutputFormat:
    key: str
    label: str
    extension: str
    codec: str          # códec de FFmpeg
    lossless: bool


MP3 = OutputFormat("mp3", "MP3", "mp3", "libmp3lame", False)
AIFF = OutputFormat("aiff", "AIFF", "aiff", "pcm_s16be", True)
FLAC = OutputFormat("flac", "FLAC", "flac", "flac", True)
WAV = OutputFormat("wav", "WAV", "wav", "pcm_s16le", True)

OUTPUT_FORMATS = {f.key: f for f in (MP3, AIFF, FLAC, WAV)}
DEFAULT_OUTPUT_FORMAT = MP3.key
VALID_BITRATES = ("320", "256", "192", "128")


def get_output_format(key: str | None) -> OutputFormat:
    """El formato pedido, o MP3 si la clave no se conoce (un ajuste viejo)."""
    return OUTPUT_FORMATS.get(key or "", MP3)


def ffmpeg_output_args(output_format: OutputFormat, bitrate: str = "320") -> list[str]:
    """Los argumentos de FFmpeg que eligen códec y calidad de salida."""
    args = ["-c:a", output_format.codec, "-ar", "44100", "-ac", "2"]
    if output_format is MP3:
        calidad = bitrate if bitrate in VALID_BITRATES else "320"
        args += ["-b:a", f"{calidad}k"]
    if output_format is FLAC:
        # Sin esto, de una fuente en punto flotante (Opus) FFmpeg escribe 24 bits
        # y el FLAC termina pesando más que el mismo audio en AIFF.
        args += ["-sample_fmt", "s16"]
    if output_format is AIFF:
        # Sin esto FFmpeg no escribe título ni artista en un AIFF.
        args += ["-write_id3v2", "1"]
    return args


def final_audio_path(output_dir: Path, safe_title: str, output_format: OutputFormat) -> Path:
    return Path(output_dir) / f"{safe_title}.{output_format.extension}"
