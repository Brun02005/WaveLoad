"""
services/conversion_service.py
==============================
Convierte pistas de la librería a otro formato: AIFF para los CDJ, FLAC para ahorrar
espacio sin perder, WAV para lo que sólo lee WAV, o MP3 para el pendrive.

Convertir no mejora el audio. Pasar un MP3 a WAV ocupa cinco veces más y suena igual;
por eso cada conversión dice antes si gana, si pierde o si sólo cambia el envase.

Dos modos: **reemplazar** (la pista apunta al archivo nuevo, el viejo va a la Papelera
y se conservan análisis, etiquetas, crates y cues) o **copia aparte** (queda el archivo
nuevo al lado, sin tocar la librería). Igual que al volver a descargar, nada se borra
antes de que el archivo nuevo esté listo.
"""

import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from core.audio_formats import OutputFormat, ffmpeg_output_args, get_output_format
from domain.track import audio_type_for
from services.library_service import audio_path

logger = logging.getLogger(__name__)

LOSSLESS_SUFFIXES = {".wav", ".aiff", ".aif", ".flac", ".alac"}
# Bytes por segundo de audio, para avisar cuánto va a ocupar.
_BYTES_PER_SECOND = {"wav": 176_400, "aiff": 176_400, "flac": 105_000, "mp3": 40_000}

SAME = "same"          # ya está en ese formato
LOSES = "loses"        # de sin pérdida a MP3, o de MP3 a MP3
NO_GAIN = "no_gain"    # de MP3 a un formato sin pérdida: ocupa más y suena igual
LOSSLESS = "lossless"  # entre formatos sin pérdida: mismo audio, otro envase


@dataclass(frozen=True)
class ConversionPlan:
    track_id: str
    title: str
    source: Optional[Path]
    target_format: OutputFormat
    verdict: str
    estimated_bytes: int = 0


@dataclass(frozen=True)
class ConversionResult:
    track_id: str
    title: str
    new_path: Optional[str] = None
    error: str = ""


def verdict_for(source: Path, target: OutputFormat) -> str:
    suffix = source.suffix.lower()
    if suffix == f".{target.extension}" or (suffix == ".aif" and target.key == "aiff"):
        return SAME
    if not target.lossless:
        return LOSES
    return LOSSLESS if suffix in LOSSLESS_SUFFIXES else NO_GAIN


def plan_conversion(tracks: Iterable, format_key: str) -> list:
    target = get_output_format(format_key)
    plans = []
    for track in tracks:
        source = audio_path(track)
        verdict = verdict_for(source, target) if source else SAME
        seconds = getattr(track, "duration", 0) or 0
        plans.append(ConversionPlan(str(track.id), track.title or "", source, target, verdict,
                                    int(seconds * _BYTES_PER_SECOND.get(target.key, 0))))
    return plans


def explain(plans: list) -> str:
    """Lo que el usuario tiene que saber antes de convertir."""
    useful = [p for p in plans if p.verdict != SAME and p.source is not None]
    if not useful:
        return "Ya están en ese formato: no hay nada para convertir."
    target = useful[0].target_format.label
    parts = []
    no_gain = sum(1 for p in useful if p.verdict == NO_GAIN)
    loses = sum(1 for p in useful if p.verdict == LOSES)
    lossless = sum(1 for p in useful if p.verdict == LOSSLESS)
    if no_gain:
        parts.append(f"{no_gain} vienen de MP3 u otro formato con pérdida: en {target} van a sonar "
                     "igual y ocupar más. Sirve si un equipo sólo lee ese formato.")
    if loses:
        parts.append(f"{loses} van a perder algo de calidad al pasar a {target}.")
    if lossless:
        parts.append(f"{lossless} cambian de envase sin perder nada.")
    megabytes = sum(p.estimated_bytes for p in useful) / 1_000_000
    if megabytes:
        parts.append(f"Va a ocupar unos {megabytes:,.0f} MB.".replace(",", "."))
    return " ".join(parts)


def _free_name(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"No hay un nombre libre para {path.name}")


def ffmpeg_convert(source: Path, dest: Path, target: OutputFormat, bitrate: str = "320") -> None:
    from core.config import ffmpeg_executable  # noqa: PLC0415
    cmd = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
           "-vn", "-map_metadata", "0", *ffmpeg_output_args(target, bitrate), str(dest)]
    result = subprocess.run(cmd, capture_output=True, timeout=600,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip()[-300:] or "FFmpeg falló.")


class ConversionService:
    def __init__(self, repository, trash: Callable, convert: Callable = ffmpeg_convert):
        self.repository = repository
        self._trash = trash
        self._convert = convert

    def convert(self, track, format_key: str, replace: bool, bitrate: str = "320") -> ConversionResult:
        track_id, title = str(track.id), track.title or ""
        target = get_output_format(format_key)
        source = audio_path(track)
        if source is None or not source.exists():
            return ConversionResult(track_id, title, error="No se encuentra el archivo.")
        if verdict_for(source, target) == SAME:
            return ConversionResult(track_id, title, error=f"Ya está en {target.label}.")

        final = source.with_suffix(f".{target.extension}")
        if replace and (final.exists() or self.repository.exists_by_path(str(final))):
            return ConversionResult(track_id, title, error=f"Ya existe {final.name}.")
        if not replace:
            final = _free_name(final)
        temporary = source.with_name(f"{source.stem}.wl-nuevo.{target.extension}")
        try:
            self._convert(source, temporary, target, bitrate)
            if replace:
                # Si el viejo no se puede mover (abierto en otro programa), queda todo igual.
                self._trash(source)
                os.replace(temporary, final)
                self.repository.update_audio_path(track_id, str(final), audio_type_for(final))
            else:
                os.replace(temporary, final)
            return ConversionResult(track_id, title, str(final))
        except Exception as exc:  # noqa: BLE001 — una pista que falla no frena al resto
            logger.warning("No se pudo convertir %s: %s", title, exc)
            return ConversionResult(track_id, title, error=str(exc)[:200])
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def convert_many(self, tracks, format_key: str, replace: bool, on_done=None, cancelled=None) -> list:
        results = []
        for track in tracks:
            if cancelled is not None and cancelled.is_set():
                break
            result = self.convert(track, format_key, replace)
            results.append(result)
            if on_done is not None:
                on_done(result)
        return results
