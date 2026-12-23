import logging

from core.utils import friendly_error_message
from typing import List, Optional
from pathlib import Path
from PySide6.QtCore import QObject, Signal, QThread, QRunnable, QThreadPool

from domain.models import DownloadItem
from core.state_machine import DownloadState
from core.queue_manager import QueueManager
from core.scheduler import Scheduler
from storage.session_store import SessionStore
from services.cookie_service import cookie_service
from services.metadata_service import MetadataService
from core.config import MAX_CONCURRENT_DOWNLOADS, resolve_download_dir

logger = logging.getLogger(__name__)

class ValidationSignals(QObject):
    log = Signal(str)
    item_validated = Signal(int, str, str, str) # index, title, status_code, detail
    item_progress = Signal(int, str)
    batch_ready = Signal(list) # list of items
    batch_finished = Signal()

class BatchValidationWorker(QRunnable):
    def __init__(self, urls: List[str], output_dir: Path, start_index: int = 0,
                 audio_format: str = "mp3", use_cookies: bool = True):
        super().__init__()
        self.urls = urls
        self.use_cookies = use_cookies
        self.audio_format = audio_format
        # Los índices que emite son globales (los de la UI), no relativos a
        # esta tanda: así quien escucha no necesita traducirlos.
        self.start_index = start_index
        self.output_dir = output_dir
        self.signals = ValidationSignals()
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _extract(self, url: str, index: int) -> dict:
        """Si YouTube pide una pausa mientras se valida, se espera y se vuelve a pedir:
        si no, cada tema de la playlist quedaba como fallido para siempre."""
        from core.config import RATE_LIMIT_PAUSES  # noqa: PLC0415
        from core.utils import is_rate_limited  # noqa: PLC0415
        for pause in (*RATE_LIMIT_PAUSES, None):
            try:
                return MetadataService.extract_metadata(url)
            except Exception as exc:  # noqa: BLE001
                if pause is None or not is_rate_limited(str(exc)):
                    raise
                self.signals.log.emit(f"YouTube pidió una pausa: espero {pause} s y sigo")
                for left in range(pause, 0, -1):
                    if self._cancelled:
                        raise
                    self.signals.item_progress.emit(index, f"En pausa: YouTube pidió esperar ({left} s)")
                    self._sleep(1)
        raise RuntimeError("unreachable")

    @staticmethod
    def _sleep(seconds: float):
        import time  # noqa: PLC0415
        time.sleep(seconds)

    def run(self):
        valid_items = []
        total = len(self.urls)

        # Initialize cookie session once for the batch. Con las cookies apagadas en
        # Ajustes no se toca ningún navegador, tampoco para validar.
        if self.urls and self.use_cookies:
            cookie_service.initialize_session(self.urls[0])

        for index, url in enumerate(self.urls, start=self.start_index):
            if self._cancelled:
                break

            self.signals.item_progress.emit(index, "Validando...")
            try:
                metadata = self._extract(url, index)

                # Check for duplicates or invalid using the unified path builder
                from core.utils import build_final_audio_path
                title = metadata.get("title", "Desconocido")
                final_mp3 = build_final_audio_path(self.output_dir, title, self.audio_format)

                if final_mp3.exists():
                    self.signals.item_validated.emit(index, title, "duplicado", "Ya existe en la carpeta.")
                    continue

                if metadata.get("is_playlist"):
                    self.signals.item_validated.emit(index, title, "playlist", "Las playlists todavía no están soportadas.")
                    continue

                resolved_url = metadata.get("url") or url
                item = DownloadItem(
                    id=url,
                    url=resolved_url,
                    title=title,
                    output_dir=self.output_dir,
                    uploader=metadata.get("uploader"),
                    thumbnail_url=metadata.get("thumbnail_url"),
                    year=metadata.get("year"),
                    duration=metadata.get("duration", 0),
                    final_mp3_path=final_mp3
                )
                valid_items.append(item)
                self.signals.item_validated.emit(index, title, "valido", "Listo para descargar.")

            except Exception as e:
                self.signals.item_validated.emit(index, "—", "error", str(e))

        self.signals.batch_ready.emit(valid_items)
        self.signals.batch_finished.emit()

class DownloadManager(QObject):
    """
    Facade for the UI to interact with the download system.
    Maintains the same signal contract as the old DownloadController.
    """
    log            = Signal(str)
    item_validated = Signal(int, str, str, str)
    item_progress  = Signal(int, str)
    item_finished  = Signal(int, str, str) # index, final_status, final_name
    batch_progress = Signal(int, int)
    # YouTube pidió una pausa: segundos que faltan (0 cuando retoma)
    paused = Signal(int)
    batch_finished = Signal()
    batch_error    = Signal(str)

    def __init__(self):
        super().__init__()
        self.queue_manager = QueueManager()
        self.scheduler = Scheduler(self.queue_manager)
        self.session_store = SessionStore()

        self.scheduler.signals.item_updated.connect(self._on_item_updated)
        self.scheduler.signals.batch_finished.connect(self._on_scheduler_batch_finished)
        self.scheduler.signals.paused.connect(self.paused.emit)

        self._url_to_index = {} # Map URLs to UI indices
        self._total_batch = 0
        self._completed_in_batch = 0

        self.thread_pool = QThreadPool()

        # Try to recover session
        self._recover_session()

    def _recover_session(self):
        items = self.session_store.load_session()
        if items:
            self.log.emit(f"Recuperando la sesión anterior: {len(items)} descargas.")
            for item in items:
                # Add to queue but don't emit index-based signals yet since UI doesn't know about them
                self.queue_manager.add_item(item)
            # Starting scheduler to process recovered queue
            self.scheduler.start()

    def start(
        self,
        urls: List[str],
        output_dir: Optional[Path] = None,
        use_browser_auth: bool = True,
        audio_quality: str = "320",
        max_workers: Optional[int] = None,
        write_id3_tags: bool = True,
        audio_format: str = "mp3",
    ):
        """Called by UI to enqueue new downloads."""
        # resolve_download_dir() creates the folder and falls back if it's not
        # writable, so a download never fails just because it's missing.
        output_dir = resolve_download_dir(output_dir)
        self.scheduler.configure(audio_quality, use_browser_auth, audio_format)

        # We need to map new URLs to new UI indices
        start_index = len(self._url_to_index)
        for i, url in enumerate(urls):
            self._url_to_index[url] = start_index + i

        self._total_batch += len(urls)
        self.scheduler.set_batch_size(self._total_batch)

        worker = BatchValidationWorker(urls, output_dir, start_index, audio_format,
                                       use_cookies=use_browser_auth)
        worker.signals.log.connect(self.log.emit)
        # Métodos de este QObject, no lambdas: así las señales del hilo del
        # worker llegan encoladas al hilo principal, donde vive el contador.
        worker.signals.item_validated.connect(self._on_item_validated)
        worker.signals.item_progress.connect(self.item_progress.emit)
        worker.signals.batch_ready.connect(self._on_batch_validated)

        self.thread_pool.start(worker)

    def _on_item_validated(self, index: int, title: str, status: str, detail: str):
        """Un enlace terminó de validarse.

        Si no se va a descargar (no disponible, duplicado, playlist) eso ya es
        su resultado final en la tanda: se informa como terminado y cuenta en
        el progreso. Antes la tarjeta se pintaba de rojo pero no contaba como
        fallida y el progreso nunca llegaba al total.
        """
        self.item_validated.emit(index, title, status, detail)
        if status in ("error", "invalido", "playlist"):
            self.item_finished.emit(index, "error", friendly_error_message(detail))
            self._count_terminal()
        elif status == "duplicado":
            self.item_finished.emit(index, "duplicado", detail)
            self._count_terminal()

    def _count_terminal(self):
        self._completed_in_batch += 1
        self.batch_progress.emit(self._completed_in_batch, self._total_batch)

    def _on_batch_validated(self, items: List[DownloadItem]):
        for item in items:
            self.queue_manager.add_item(item)

        self._save_session()

        if items:
            self.log.emit(f"{len(items)} pistas en cola")
            self.scheduler.start()
        else:
            # Ninguno quedó para descargar (todos fallaron o ya estaban): la
            # tanda termina acá. Antes se quedaba esperando para siempre.
            self.log.emit("No hay enlaces válidos para procesar")
            self._on_scheduler_batch_finished()

    def _on_item_updated(self, item_id: str):
        item = self.queue_manager.get_item(item_id)
        if not item:
            return

        index = self._url_to_index.get(item_id, -1)
        if index == -1:
            return

        # Emit progress
        if item.progress_text:
            self.item_progress.emit(index, item.progress_text)

        # Emit finished
        if item.state.is_terminal:
            status = "ok" if item.state == DownloadState.COMPLETED else ("cancelado" if item.state == DownloadState.CANCELLED else "error")
            name = item.final_mp3_path.name if item.final_mp3_path else (item.error_message or item.title)
            self.item_finished.emit(index, status, name)

            self._completed_in_batch += 1
            self.batch_progress.emit(self._completed_in_batch, self._total_batch)

            self._save_session()

    def _reset_batch_counters(self):
        """La pantalla numera cada tanda desde cero. Sin esto, la segunda de una
        sesión emitía índices que no eran de sus tarjetas: quedaban congeladas y el
        resumen daba cero descargas."""
        self._url_to_index = {}
        self._total_batch = 0
        self._completed_in_batch = 0

    def _on_scheduler_batch_finished(self):
        # Once all tasks in queue are terminal
        self.log.emit("Cola terminada")
        self._reset_batch_counters()
        self.batch_finished.emit()
        self.session_store.clear_session()
        cookie_service.cleanup_session()

    def cancel(self):
        self.log.emit("Cancelación solicitada, vaciando la cola")
        self.scheduler.stop()
        for item in self.queue_manager.get_all_items():
            if not item.state.is_terminal:
                self.queue_manager.update_item_state(item.id, DownloadState.CANCELLED, "Cancelado")
                self._on_item_updated(item.id)

        self._reset_batch_counters()
        self.session_store.clear_session()
        cookie_service.cleanup_session()

    def _save_session(self):
        # Save session periodically on state changes
        items = self.queue_manager.get_all_items()
        self.session_store.save_session(items)
