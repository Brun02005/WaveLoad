"""
workers/redownload_worker.py
============================
Corre ``RedownloadService`` fuera del hilo de la interfaz y le da las piezas
reales: yt-dlp, FFmpeg, el medidor de calidad y la Papelera.
"""

import logging
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Signal

from core.utils import build_output_template
from domain.models import DownloadItem
from infrastructure.recycle_bin import send_to_recycle_bin
from services.cookie_service import cookie_service
from services.download_service import DownloadService
from services.metadata_service import MetadataService
from services.quality_service import measure_file
from services.redownload_service import RedownloadService
from workers.postprocess_worker import PostProcessWorker

logger = logging.getLogger(__name__)

COOKIE_OWNER = "redownload"


def _resolve(url: str) -> str:
    # Pasa por los metadatos para que un enlace de Spotify se traduzca al audio
    # que corresponde, y para enterarse acá si el video ya no existe.
    return MetadataService.extract_metadata(url).get("url") or url


def _download(url: str, folder: str, use_cookies: bool) -> str:
    bajado = {}

    def hook(d):
        if d.get("status") == "finished":
            bajado["path"] = d.get("filename")

    DownloadService.download(url, build_output_template(Path(folder), "audio"), "320", hook,
                             use_cookies=use_cookies)
    if not bajado.get("path"):
        raise RuntimeError("El archivo descargado no se encontró.")
    return bajado["path"]


def _convert(source, dest, title: str, artist: str, audio_format: str, bitrate: str) -> None:
    item = DownloadItem(id="", url="", title=title, output_dir=Path(dest).parent, uploader=artist)
    PostProcessWorker(item, str(source), bitrate=bitrate, audio_format=audio_format)._convert_to_mp3(Path(dest))


class RedownloadSignals(QObject):
    progress = Signal(int, int, object)  # hechas, total, RedownloadOutcome
    finished = Signal(list)              # todos los RedownloadOutcome
    waiting = Signal(int)                # YouTube pidió una pausa: segundos que faltan


class RedownloadWorker(QRunnable):
    def __init__(self, repository, tracks: list, audio_format: str, bitrate: str, use_cookies: bool):
        super().__init__()
        self.tracks = tracks
        self.audio_format = audio_format
        self.bitrate = bitrate
        self.use_cookies = use_cookies
        self.cancel_event = threading.Event()
        self.signals = RedownloadSignals()
        self.service = RedownloadService(
            repository,
            resolve=_resolve,
            download=lambda url, folder: _download(url, folder, use_cookies),
            convert=_convert,
            measure=measure_file,
            trash=send_to_recycle_bin,
        )

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        resultados: list = []
        total = len(self.tracks)
        try:
            if self.use_cookies and self.tracks:
                cookie_service.initialize_session(self.tracks[0].source_url, owner=COOKIE_OWNER)

            def on_done(resultado):
                resultados.append(resultado)
                self.signals.progress.emit(len(resultados), total, resultado)

            self.service.redownload_many(self.tracks, self.audio_format, self.bitrate,
                                         on_done=on_done, cancelled=self.cancel_event,
                                         on_wait=self.signals.waiting.emit)
        except Exception:
            logger.exception("Falló la tanda de volver a descargar")
        finally:
            if self.use_cookies:
                cookie_service.cleanup_session(owner=COOKIE_OWNER)
            self.signals.finished.emit(resultados)
