"""
services/redownload_service.py
==============================
Vuelve a descargar pistas de la librería para mejorar su calidad, conservando la
pista: mismas etiquetas, crates e historial, sólo cambia el archivo.

Es lo único de la app que reemplaza un archivo del usuario, así que el orden es
deliberado: se baja y se convierte aparte, se mide, y recién si el resultado es
de verdad mejor se manda el viejo a la Papelera. Cualquier fallo antes de ese
punto deja todo como estaba.
"""

import logging
import os
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from core.audio_formats import get_output_format
from domain.track import audio_type_for
from services.library_service import audio_path

logger = logging.getLogger(__name__)

# Mejora mínima para reemplazar un archivo. Por debajo de esto es ruido de la
# medición, y mandar un archivo a la Papelera por eso no tendría sentido.
MIN_GAIN_HZ = 500.0

IMPROVED = "improved"
NO_GAIN = "no_gain"
FAILED = "failed"
CANCELLED = "cancelled"


@dataclass(frozen=True)
class RedownloadOutcome:
    track_id: str
    title: str
    status: str
    message: str = ""
    new_path: Optional[str] = None
    old_cutoff: Optional[float] = None
    new_cutoff: Optional[float] = None


def is_eligible(track) -> bool:
    """Tiene de dónde bajarse: una importada de una carpeta no tiene enlace."""
    return str(getattr(track, "source_url", "") or "").startswith("http")


class RedownloadService:
    def __init__(self, repository, resolve: Callable, download: Callable, convert: Callable,
                 measure: Callable, trash: Callable):
        """
        resolve(url) -> la URL a descargar (lanza si el video ya no está).
        download(url, carpeta) -> ruta del archivo bajado.
        convert(origen, destino, titulo, artista, formato, bitrate) -> None.
        measure(ruta) -> corte de agudos en Hz, o None.
        trash(ruta) -> manda el archivo a la Papelera.
        """
        self.repository = repository
        self._resolve = resolve
        self._download = download
        self._convert = convert
        self._measure = measure
        self._trash = trash

    def redownload(self, track, audio_format: str = "mp3", bitrate: str = "320") -> RedownloadOutcome:
        track_id, title = str(track.id), track.title or ""
        old_cutoff = track.spectral_cutoff
        try:
            return self._replace(track, audio_format, bitrate)
        except Exception as exc:  # noqa: BLE001 — un tema que falla no frena al resto
            logger.warning("No se pudo volver a descargar %r: %s", title, exc)
            from core.utils import friendly_error_message  # noqa: PLC0415
            return RedownloadOutcome(track_id, title, FAILED, friendly_error_message(str(exc)),
                                     old_cutoff=old_cutoff)

    def _replace(self, track, audio_format: str, bitrate: str) -> RedownloadOutcome:
        track_id, title = str(track.id), track.title or ""
        old_path = audio_path(track)
        if old_path is None or not is_eligible(track):
            return RedownloadOutcome(track_id, title, FAILED, "No tiene de dónde descargarse.")

        formato = get_output_format(audio_format)
        final = old_path.with_suffix(f".{formato.extension}")
        # Otra pista ya usa ese archivo (mismo nombre, otro formato): no se pisa.
        if final != old_path and (final.exists() or self.repository.exists_by_path(str(final))):
            return RedownloadOutcome(track_id, title, FAILED, f"Ya existe {final.name}.")

        carpeta_temporal = tempfile.mkdtemp(prefix="waveload_")
        nuevo = old_path.with_name(f"{old_path.stem}.wl-nuevo.{formato.extension}")
        try:
            url = self._resolve(track.source_url)
            bajado = self._download(url, carpeta_temporal)
            final.parent.mkdir(parents=True, exist_ok=True)
            self._convert(bajado, nuevo, title, track.artist or "", formato.key, bitrate)

            new_cutoff = self._measure(nuevo)
            # Se mide también el viejo: el valor guardado puede no estar todavía.
            old_exists = old_path.exists()
            old_cutoff = self._measure(old_path) if old_exists else None
            if old_exists and not self._is_better(new_cutoff, old_cutoff):
                return RedownloadOutcome(
                    track_id, title, NO_GAIN, "La fuente disponible no es mejor que la que tenés.",
                    old_cutoff=old_cutoff, new_cutoff=new_cutoff,
                )

            # Punto de no retorno: si el viejo no se puede mover (está abierto en
            # otro programa), esto lanza y el archivo sigue en su lugar.
            if old_exists:
                self._trash(old_path)
            os.replace(nuevo, final)
            self.repository.update_audio_path(track_id, str(final), audio_type_for(final))
            self.repository.save_quality(track.id, new_cutoff)
            return RedownloadOutcome(track_id, title, IMPROVED, new_path=str(final),
                                     old_cutoff=old_cutoff, new_cutoff=new_cutoff)
        finally:
            shutil.rmtree(carpeta_temporal, ignore_errors=True)
            try:
                nuevo.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _is_better(new_cutoff: Optional[float], old_cutoff: Optional[float]) -> bool:
        if new_cutoff is None:
            return False
        return old_cutoff is None or new_cutoff >= old_cutoff + MIN_GAIN_HZ

    def redownload_many(self, tracks: Iterable, audio_format: str = "mp3", bitrate: str = "320",
                        on_done: Optional[Callable] = None,
                        cancelled: Optional[threading.Event] = None,
                        workers: int = 3) -> list:
        """Procesa varias pistas en paralelo. Cancelar deja terminar las que ya
        están en curso (cortarlas a la mitad podría dejar un archivo a medias) y
        descarta las que no empezaron."""
        tracks = list(tracks)
        resultados: list = []

        def uno(track):
            if cancelled is not None and cancelled.is_set():
                return RedownloadOutcome(str(track.id), track.title or "", CANCELLED)
            return self.redownload(track, audio_format, bitrate)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for futuro in as_completed([pool.submit(uno, t) for t in tracks]):
                resultado = futuro.result()
                resultados.append(resultado)
                if on_done is not None:
                    on_done(resultado)
        return resultados
