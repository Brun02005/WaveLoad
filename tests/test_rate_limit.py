"""Cuando YouTube frena la cola ("Sign in to confirm you're not a bot"): esperar y
seguir de a una, en lugar de marcar todo como fallido."""

import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication as QCoreApplication

import core.scheduler as scheduler_module
from core.config import RATE_LIMIT_PAUSES
from core.queue_manager import QueueManager
from core.scheduler import Scheduler
from core.utils import friendly_error_message, is_rate_limited
from domain.models import DownloadItem, DownloadState

BOT = ("\x1b[0;31mERROR:\x1b[0m [youtube] sE0pssKLfwk: Sign in to confirm you’re not a bot. "
       "Use --cookies-from-browser or --cookies for the authentication.")


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QCoreApplication.instance() or QCoreApplication([])


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now


@pytest.fixture
def setup(qapp, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(scheduler_module.time, "time", clock.time)
    queue = QueueManager()
    for i in range(6):
        queue.add_item(DownloadItem(id=f"u{i}", url=f"u{i}", title=f"T{i}", output_dir=Path(".")))
    scheduler = Scheduler(queue)
    started = []
    monkeypatch.setattr(scheduler, "_start_download", lambda item: (
        started.append(item.id), scheduler._active_downloads.add(item.id),
        queue.update_item_state(item.id, DownloadState.DOWNLOADING, ""),
        setattr(item, "last_active_time", clock.now),
        scheduler._mark_dispatch()))
    scheduler._is_running = True
    pauses = []
    scheduler.signals.paused.connect(pauses.append)
    return scheduler, queue, clock, started, pauses


def test_the_bot_check_is_recognized():
    assert is_rate_limited(BOT) and is_rate_limited("HTTP Error 429: Too Many Requests")
    assert not is_rate_limited("This video is unavailable")
    assert "muchas seguidas" in friendly_error_message(BOT)


def test_downloads_start_spaced_out(setup):
    scheduler, _, clock, started, _ = setup
    scheduler._tick()
    assert len(started) == 1          # no todas en el mismo segundo
    clock.now += 2
    scheduler._tick()
    assert len(started) == 2


def test_a_block_pauses_the_whole_queue_and_keeps_the_track(setup):
    scheduler, queue, clock, started, pauses = setup
    scheduler._tick()
    scheduler._on_download_failed("u0", BOT, False)
    item = queue.get_item("u0")
    assert item.state == DownloadState.QUEUED and item.retry_count == 0
    assert pauses[-1] == RATE_LIMIT_PAUSES[0]
    clock.now += 30
    scheduler._tick()
    assert started == ["u0"]           # durante la pausa no arranca nada
    clock.now += RATE_LIMIT_PAUSES[0]
    scheduler._tick()
    assert started == ["u0", "u0"] and scheduler.max_downloads == 1 and pauses[-1] == 0


def test_tracks_failing_during_the_same_pause_do_not_stack_pauses(setup):
    scheduler, queue, clock, started, pauses = setup
    for _ in range(3):
        scheduler._tick()
        clock.now += 2
    for item_id in started:
        scheduler._on_download_failed(item_id, BOT, False)
    assert pauses.count(RATE_LIMIT_PAUSES[0]) == 1 and scheduler._pauses_taken == 1
    assert all(queue.get_item(i).state == DownloadState.QUEUED for i in started)


def test_when_youtube_does_not_let_go_the_track_fails_and_the_queue_does_not_hang(setup):
    scheduler, queue, clock, started, pauses = setup
    for _ in RATE_LIMIT_PAUSES:
        scheduler._tick()
        scheduler._on_download_failed(started[-1], BOT, False)
        clock.now += max(RATE_LIMIT_PAUSES) + 1
    scheduler._tick()
    scheduler._on_download_failed(started[-1], BOT, False)
    assert queue.get_item(started[-1]).state == DownloadState.FAILED


def test_other_errors_fail_as_before(setup):
    scheduler, queue, _, _, pauses = setup
    scheduler._tick()
    scheduler._on_download_failed("u0", "ERROR: This video is unavailable", False)
    assert queue.get_item("u0").state == DownloadState.FAILED and pauses == []


def test_validation_waits_and_retries(qapp, monkeypatch):
    from core.download_manager import BatchValidationWorker
    from services.metadata_service import MetadataService
    calls = []

    def extract(cls, url):
        calls.append(url)
        if len(calls) == 1:
            raise RuntimeError(BOT)
        return {"title": "Tema", "url": url}

    monkeypatch.setattr(MetadataService, "extract_metadata", classmethod(extract))
    monkeypatch.setattr(BatchValidationWorker, "_sleep", staticmethod(lambda s: None))
    worker = BatchValidationWorker(["https://a/1"], Path("."), use_cookies=False)
    ready = []
    worker.signals.batch_ready.connect(ready.append)
    worker.run()
    assert len(calls) == 2 and len(ready[0]) == 1


def test_the_summary_offers_to_retry_the_failed(qapp):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or None
    from ui.widgets.summary_widget import SummaryWidget
    widget = SummaryWidget()
    widget.set_stats(1, 2, 10, failures=[("A", "motivo", "https://a"), ("B", "motivo", "https://b")])
    pedidos = []
    widget.retry_requested.connect(pedidos.append)
    widget.retry_failed_btn.click()
    assert pedidos == [[("https://a", "A"), ("https://b", "B")]]


def test_a_transient_error_really_retries(setup):
    """Antes esto tiraba StateTransitionError y el tema quedaba trabado."""
    scheduler, queue, clock, started, _ = setup
    scheduler._tick()
    scheduler._on_download_failed("u0", "HTTP Error 503: network timeout", True)
    assert queue.get_item("u0").state == DownloadState.RETRYING
    clock.now += 10
    scheduler._tick()
    assert started.count("u0") == 2


def test_a_stalled_download_is_retried(setup):
    scheduler, queue, clock, started, _ = setup
    scheduler._tick()
    clock.now += scheduler.stalled_timeout + 1
    scheduler._check_stalled_workers()
    assert queue.get_item("u0").state == DownloadState.RETRYING


def test_a_big_list_goes_one_at_a_time_with_random_gaps(setup):
    from core.config import CAREFUL_BATCH_SIZE, CAREFUL_SPACING_SECONDS
    scheduler, _, clock, started, _ = setup
    scheduler.set_batch_size(CAREFUL_BATCH_SIZE)
    assert scheduler.careful and scheduler.max_downloads == 1
    scheduler._active_downloads.clear()
    scheduler._last_dispatch = 0.0
    scheduler._next_gap = 0.0
    scheduler._tick()
    assert len(started) == 1
    assert CAREFUL_SPACING_SECONDS[0] <= scheduler._next_gap <= CAREFUL_SPACING_SECONDS[1]
    scheduler._active_downloads.clear()      # terminó la primera
    clock.now += CAREFUL_SPACING_SECONDS[0] - 1
    scheduler._tick()
    assert len(started) == 1                 # todavía no pasó la espera
    clock.now += CAREFUL_SPACING_SECONDS[1]
    scheduler._tick()
    assert len(started) == 2


def test_a_small_list_keeps_the_normal_pace(setup):
    from core.config import MAX_CONCURRENT_DOWNLOADS
    scheduler, _, _, _, _ = setup
    scheduler.set_batch_size(10)
    assert not scheduler.careful and scheduler.max_downloads == MAX_CONCURRENT_DOWNLOADS


def test_the_js_runtime_is_passed_when_there_is_one(monkeypatch):
    import core.ytdlp_runtime as runtime
    runtime.js_runtime.cache_clear()
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "C:/node.exe" if name == "node" else None)
    assert runtime.ytdlp_options(quiet=True) == {"quiet": True, "js_runtimes": {"node": {"path": "C:/node.exe"}}}
    runtime.js_runtime.cache_clear()
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    assert runtime.ytdlp_options(quiet=True) == {"quiet": True}
    runtime.js_runtime.cache_clear()
