"""La pantalla Descubrir y la cola que le sirve a Descargas, sin red."""

import os
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from services.recommendation_service import (
    Recommendation, RecommendationService, SOUNDCLOUD, YOUTUBE,
)
from ui.workspaces.discover_workspace import DiscoverWorkspace, _duration_text
from ui.workspaces.downloads_workspace import DownloadsWorkspace

SEED = {"id": "s", "title": "Semilla", "artist": "Artista", "key": "8A", "bpm": "126",
        "duration": 180, "path": "C:/m/s.mp3", "source_url": "https://www.youtube.com/watch?v=semilla0001"}
MIX = {"id": "m", "title": "Mezcla", "artist": "Otro", "key": "8A", "bpm": "126",
       "duration": 200, "path": "C:/m/m.mp3", "source_url": ""}


def _rec(n=1, source=YOUTUBE):
    return Recommendation(f"https://x/{n}", f"Nueva {n}", "Alguien", source, 200)


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ws(qapp, monkeypatch):
    monkeypatch.setattr(DiscoverWorkspace, "_search", lambda self, source, force=False: None)
    pantalla = DiscoverWorkspace(RecommendationService({}), lambda: [SEED, MIX])
    pantalla.activate()
    return pantalla


def _rows(ws, source=YOUTUBE):
    return ws.sections[source].row_widgets()


class TestChoosingASong:
    def test_it_starts_empty(self, ws):
        assert ws.stack.currentWidget() is ws.page_empty

    def test_choosing_shows_what_mixes_from_the_library(self, ws):
        ws.set_seed(SEED)
        assert ws.stack.currentWidget() is ws.page_results
        titulos = [r.title_label.full_text() for r in ws.library_section.row_widgets()]
        assert titulos == ["Mezcla"]

    def test_the_picker_finds_by_any_part_of_the_name(self, ws):
        ws.picker.completer().setCompletionPrefix("mezc")
        assert ws.picker.completer().currentCompletion() == "Otro — Mezcla"

    def test_clicking_a_library_match_continues_from_it(self, ws):
        ws.set_seed(SEED)
        ws.library_section.row_widgets()[0].clicked.emit()
        assert ws.seed_row is MIX

    def test_an_unanalyzed_song_says_so(self, ws):
        ws.set_seed({**SEED, "key": "—"})
        assert ws.library_section.row_widgets() == []
        assert "no está analizada" in ws.library_section.caption.text()

    @pytest.mark.parametrize("valor, esperado", [(158, "2:38"), ("158", "2:38"), (61.4, "1:01"),
                                                 (None, ""), ("—", ""), (0, "")])
    def test_durations_read_well_whatever_their_origin(self, valor, esperado):
        assert _duration_text(valor) == esperado


class TestResults:
    def test_rows_appear(self, ws):
        ws.set_seed(SEED)
        ws._on_results(ws._token, YOUTUBE, [_rec(1), _rec(2)], "")
        assert [r.recommendation.url for r in _rows(ws)] == ["https://x/1", "https://x/2"]

    def test_late_results_of_another_song_are_ignored(self, ws):
        ws.set_seed(SEED)
        viejo = ws._token
        ws.set_seed(MIX)
        ws._on_results(viejo, YOUTUBE, [_rec()], "")
        assert _rows(ws) == []

    def test_one_source_failing_leaves_the_other_and_offers_a_retry(self, ws):
        ws.set_seed(SEED)
        ws._on_results(ws._token, YOUTUBE, [], "Sin conexión.")
        ws._on_results(ws._token, SOUNDCLOUD, [_rec(source=SOUNDCLOUD)], "")
        assert "Sin conexión." in ws.section_youtube.caption.text()
        assert not ws.section_youtube.retry_btn.isHidden()
        assert len(_rows(ws, SOUNDCLOUD)) == 1 and ws.section_soundcloud.retry_btn.isHidden()

    def test_what_you_already_have_is_not_offered(self, ws):
        ws.set_seed(SEED)
        propio = Recommendation("https://x/9", "Mezcla", "Otro", YOUTUBE, 200)
        ws._on_results(ws._token, YOUTUBE, [propio], "")
        assert _rows(ws) == []
        assert "No encontré" in ws.section_youtube.caption.text()


class TestDownloadState:
    @pytest.fixture
    def row(self, ws):
        ws.set_seed(SEED)
        ws._on_results(ws._token, YOUTUBE, [_rec()], "")
        return _rows(ws)[0]

    def test_clicking_queues_once(self, ws, row):
        pedidos = []
        ws.download_requested.connect(pedidos.append)
        row.download_btn.click()
        row.download_btn.click()  # ya está deshabilitado
        assert pedidos == [[("https://x/1", "Nueva 1")]]
        assert row.state == "queued"

    def test_a_finished_download_is_marked(self, ws, row):
        row.download_btn.click()
        ws.on_track_added({"source_url": "https://x/1"})
        assert row.state == "owned" and row.download_btn.text() == "En tu librería"
        ws.on_downloads_settled()
        assert row.state == "owned"

    def test_one_that_never_arrived_can_be_asked_for_again(self, ws, row):
        row.download_btn.click()
        ws.on_downloads_settled()
        assert row.state == "available" and row.download_btn.isEnabled()


class TestDownloadsQueue:
    def _fake(self, page):
        empezadas = []
        fake = SimpleNamespace(
            stack=SimpleNamespace(currentIndex=lambda: page),
            _pending_pairs=[], _input_consumed=True, _preview_failures=[("x", "y", "z")],
            _append_log=lambda text: None,
            _begin_batch=lambda pairs, keep_counts=False: empezadas.append(pairs),
        )
        return fake, empezadas

    def test_when_idle_it_starts_right_away(self):
        fake, empezadas = self._fake(page=0)
        DownloadsWorkspace.enqueue(fake, [("u", "t")])
        assert empezadas == [[("u", "t")]]

    def test_it_does_not_count_what_was_pasted_as_consumed(self):
        fake, _ = self._fake(page=0)
        DownloadsWorkspace.enqueue(fake, [("u", "t")])
        assert fake._input_consumed is False and fake._preview_failures == []

    def test_during_a_batch_it_waits(self):
        fake, empezadas = self._fake(page=1)
        DownloadsWorkspace.enqueue(fake, [("u", "t")])
        assert empezadas == [] and fake._pending_pairs == [("u", "t")]
