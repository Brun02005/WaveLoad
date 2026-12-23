"""La pantalla Tracklists, sin red: el servicio, Shazam y YouTube son falsos."""

import os

import pytest
from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication

from services.recommendation_service import Recommendation, YOUTUBE
from services.tracklist_service import (
    FROM_DESCRIPTION, Tracklist, TracklistEntry, find_in_library, library_index,
)
from ui.workspaces.tracklist_workspace import TracklistWorkspace

OWNED = {"id": "1", "title": "Glue (Original Mix)", "artist": "Bicep", "path": "C:/m/glue.mp3",
         "source_url": ""}
ENTRIES = [
    TracklistEntry(1, "Bicep", "Glue", 0),
    TracklistEntry(2, "Caribou", "Sun", 300, "CITY SLANG"),
    TracklistEntry(3, "ID", "ID", 600),
]


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


class FakeService:
    def __init__(self, tracklist):
        self.tracklist = tracklist
        self.urls = []

    def analyze(self, url, progress=None, force=False):
        self.urls.append(url)
        progress and progress("Leyendo el enlace…")
        return self.tracklist

    def from_text(self, text, title="", url=""):
        from services.tracklist_service import TracklistService
        return TracklistService(None, None).from_text(text, title, url)


def _tracklist(**fields):
    base = dict(url="https://youtu.be/set", title="Un set", uploader="Canal", duration=3600,
                source=FROM_DESCRIPTION, entries=list(ENTRIES), listenable=True)
    return Tracklist(**(base | fields))


def _found(entry):
    return Recommendation(f"https://youtube.com/watch?v={entry.title}", entry.name, entry.artist, YOUTUBE, 300)


@pytest.fixture
def make(qapp):
    def build(tracklist=None, find=_found, library=(OWNED,)):
        ws = TracklistWorkspace(lambda: list(library), service=FakeService(tracklist or _tracklist()),
                                find=find)
        ws.queued = []
        ws.download_requested.connect(ws.queued.extend)
        return ws
    return build


def _wait(qapp, ws=None):
    QThreadPool.globalInstance().waitForDone(3000)
    if ws is not None:
        ws._lookup_pool.waitForDone(3000)
    for _ in range(5):
        qapp.processEvents()


class TestLibraryMatching:
    def test_a_track_is_found_even_if_the_library_title_says_more(self):
        index = library_index([OWNED])
        assert find_in_library(ENTRIES[0], index) is OWNED
        assert find_in_library(ENTRIES[1], index) is None

    def test_unidentified_tracks_never_match(self):
        index = library_index([{"title": "ID", "artist": "ID"}])
        assert find_in_library(ENTRIES[2], index) is None


class TestTheScreen:
    def test_it_starts_empty(self, make):
        ws = make()
        assert ws.stack.currentWidget() is ws.page_empty

    def test_a_link_shows_the_tracks_and_what_you_already_have(self, make, qapp):
        ws = make()
        ws.url_input.setText("youtu.be/set")
        ws.analyze()
        _wait(qapp, ws)
        assert ws.stack.currentWidget() is ws.page_results
        assert ws.service.urls == ["https://youtu.be/set"]
        states = [r.state for r in ws.row_widgets()]
        assert states == ["owned", "available", "unknown"]
        assert "3 temas" in ws.set_detail.full_text() and "la descripción" in ws.set_detail.full_text()
        assert ws.download_all_btn.text() == "Descargar los que faltan (1)"

    def test_downloading_looks_it_up_on_youtube_and_queues_it(self, make, qapp):
        ws = make()
        ws._show(_tracklist())
        row = ws.row_widgets()[1]
        row.download_clicked.emit()
        _wait(qapp, ws)
        assert ws.queued == [("https://youtube.com/watch?v=Sun", "Caribou - Sun")]
        assert row.state == "queued"
        assert ws.download_all_btn.text() == "No falta ninguno"

    def test_download_all_skips_owned_and_unidentified(self, make, qapp):
        ws = make(library=())
        ws._show(_tracklist())
        ws.download_missing()
        _wait(qapp, ws)
        assert sorted(title for _url, title in ws.queued) == ["Bicep - Glue", "Caribou - Sun"]

    def test_a_track_not_found_online_says_so(self, make, qapp):
        ws = make(find=lambda entry: None)
        ws._show(_tracklist())
        ws.row_widgets()[1].download_clicked.emit()
        _wait(qapp, ws)
        assert ws.row_widgets()[1].state == "missing"
        assert ws.queued == []

    def test_a_finished_download_marks_the_row(self, make, qapp):
        ws = make(library=())
        ws._show(_tracklist())
        ws.row_widgets()[1].download_clicked.emit()
        _wait(qapp, ws)
        ws.on_track_added({"title": "Sun", "artist": "Caribou", "source_url": "https://youtube.com/watch?v=Sun"})
        assert ws.row_widgets()[1].state == "owned"

    def test_what_did_not_arrive_can_be_asked_again(self, make, qapp):
        ws = make(library=())
        ws._show(_tracklist())
        ws.row_widgets()[1].download_clicked.emit()
        _wait(qapp, ws)
        ws.on_downloads_settled()
        assert ws.row_widgets()[1].state == "available"

    def test_a_set_without_tracklist_offers_matches_and_listening(self, make):
        ws = make()
        ws._show(_tracklist(entries=[], source="", note="El set no trae tracklist.",
                            candidates=[("Otro set", "https://www.1001tracklists.com/tracklist/x.html")]))
        assert ws.row_widgets() == []
        assert ws.candidates_box.isVisibleTo(ws)
        assert not ws.copy_btn.isEnabled()
        assert ws.listen_btn.isVisibleTo(ws)
        assert ws.note_label.text() == "El set no trae tracklist."

    def test_pasting_text_shows_it(self, make, monkeypatch):
        ws = make()
        from ui.workspaces import tracklist_workspace as module

        class Accepting(module.PasteDialog):
            def exec(self):
                self.text.setPlainText("01. Bicep - Glue\n02. Caribou - Sun")
                return module.QDialog.Accepted

        monkeypatch.setattr(module, "PasteDialog", Accepting)
        ws.paste_tracklist()
        assert [r.entry.title for r in ws.row_widgets()] == ["Glue", "Sun"]
        assert "el texto que pegaste" in ws.set_detail.full_text()

    def test_copying(self, make, qapp):
        ws = make()
        ws._show(_tracklist())
        ws.copy_tracklist()
        assert QApplication.clipboard().text().startswith("01. [0:00] Bicep - Glue")


class TestListening:
    def test_tracks_appear_while_listening_and_stay_at_the_end(self, make, qapp):
        heard = [TracklistEntry(1, "Bicep", "Glue", 30), TracklistEntry(2, "Caribou", "Sun", 330)]

        class FakeRecognition:
            def identify(self, url, duration, on_progress=None, cancelled=lambda: False):
                on_progress(1, 2, heard[:1])
                on_progress(2, 2, heard)
                return heard

        ws = make()
        ws.recognition = FakeRecognition()
        ws._show(_tracklist(entries=[], source=""))
        ws.listen()
        _wait(qapp, ws)
        assert [r.entry.title for r in ws.row_widgets()] == ["Glue", "Sun"]
        assert "escuchando el audio" in ws.set_detail.full_text()
        assert not ws.listen_bar.isVisibleTo(ws)
