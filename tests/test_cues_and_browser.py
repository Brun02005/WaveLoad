"""Hot cues y memorias, arrastrar a los decks, y recorrer un set en la Consola."""

import os
import uuid
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from domain.cues import HOT, HOT_SLOTS, MEMORY
from infrastructure.database import DatabaseManager
from services.beatgrid_service import BeatGrid
from services.cue_service import TrackCues
from services.deck_loader import LoadedTrack, build_waveform
from services.export_service import build_rekordbox_xml
from services.mix_engine import MixEngine, SAMPLE_RATE as SR
from storage.cue_repository import SqliteCueRepository
from ui.components.tables import LibraryTableModel
from ui.widgets.console_browser import decode_track_ids, encode_track_ids
from ui.workspaces.console_workspace import ConsoleWorkspace


def _row(n, bpm="128", key="8A"):
    return {"id": f"id{n}", "title": f"Tema {n}", "artist": "X", "key": key, "bpm": bpm,
            "path": f"C:/{n}.mp3", "duration": 60}


ROWS = [_row(i) for i in range(4)]


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(tmp_path / "library.db")


@pytest.fixture
def repo(db):
    return SqliteCueRepository(db=db)


def _track(db):
    track_id = str(uuid.uuid4())
    with db.get_connection() as conn:
        conn.execute("INSERT INTO tracks (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                     (track_id, "Tema", "2026-11-09", "2026-11-09"))
    return track_id


def _loaded(row, bpm=128.0, seconds=60.0):
    t = np.arange(int(seconds * SR)) / SR
    y = (0.3 * np.sin(2 * np.pi * 110 * t)).astype(np.float32)
    samples = np.stack((y, y), axis=1)
    return LoadedTrack(row, samples, BeatGrid(bpm, 0.1, 9.0), row.get("key"), build_waveform(y))


class TestRepository:
    def test_a_hot_cue_survives_reopening(self, db, repo):
        track = _track(db)
        repo.set_hot(track, 2, 12.5)
        cue = SqliteCueRepository(db=db).for_track(track)[0]
        assert (cue.kind, cue.slot, cue.position) == (HOT, 2, 12.5)

    def test_a_hot_cue_replaces_the_one_in_its_slot(self, db, repo):
        track = _track(db)
        repo.set_hot(track, 0, 1.0)
        repo.set_hot(track, 0, 2.0)
        assert [c.position for c in repo.for_track(track)] == [2.0]

    def test_there_can_be_many_memories(self, db, repo):
        track = _track(db)
        for position in (1.0, 2.0, 3.0):
            repo.add_memory(track, position)
        assert [c.kind for c in repo.for_track(track)] == [MEMORY] * 3

    def test_deleting(self, db, repo):
        track = _track(db)
        cue = repo.add_memory(track, 1.0)
        repo.delete(cue.id)
        assert repo.for_track(track) == []

    def test_removing_a_track_takes_its_cues(self, db, repo):
        track = _track(db)
        repo.set_hot(track, 0, 1.0)
        with db.get_connection() as conn:
            conn.execute("DELETE FROM tracks WHERE id = ?", (track,))
        assert repo.for_track(track) == []

    def test_the_migration_can_run_twice(self, db, tmp_path):
        track = _track(db)
        SqliteCueRepository(db=db).add_memory(track, 5.0)
        again = DatabaseManager(tmp_path / "library.db")
        assert SqliteCueRepository(db=again).for_track(track)[0].position == 5.0

    def test_many_tracks_at_once(self, db, repo):
        a, b, c = _track(db), _track(db), _track(db)
        repo.set_hot(a, 0, 1.0)
        repo.add_memory(b, 2.0)
        result = repo.for_tracks([a, b, c])
        assert set(result) == {a, b}


class TestTrackCues:
    def test_loads_what_was_saved(self, db, repo):
        track = _track(db)
        repo.set_hot(track, 1, 3.0)
        cues = TrackCues(track, repo)
        assert cues.persistent and cues.hot(1).position == 3.0 and cues.hot(0) is None

    def test_changes_are_saved(self, db, repo):
        track = _track(db)
        cues = TrackCues(track, repo)
        cues.set_hot(0, 1.0)
        cues.add_memory(2.0)
        assert len(repo.for_track(track)) == 2
        cues.clear_hot(0)
        cues.remove_memory(cues.memories()[0])
        assert repo.for_track(track) == []

    def test_without_a_library_track_they_live_in_memory(self, repo):
        cues = TrackCues(None, repo)
        assert not cues.persistent
        cues.set_hot(0, 1.0)
        cues.add_memory(2.0)
        assert cues.hot(0).position == 1.0 and len(cues.memories()) == 1
        cues.clear_hot(0)
        assert cues.hot(0) is None

    def test_the_same_place_is_not_marked_twice(self):
        cues = TrackCues()
        assert cues.add_memory(10.0) is not None
        assert cues.add_memory(10.01) is None
        assert len(cues.memories()) == 1

    @pytest.mark.parametrize("slot", [-1, HOT_SLOTS])
    def test_slots_are_limited(self, slot):
        with pytest.raises(ValueError):
            TrackCues().set_hot(slot, 1.0)

    def test_walking_memories(self):
        cues = TrackCues()
        for position in (30.0, 10.0, 20.0):
            cues.add_memory(position)
        assert cues.next_memory(10.0).position == 20.0
        assert cues.previous_memory(20.0).position == 10.0
        assert cues.next_memory(30.0) is None and cues.previous_memory(10.0) is None

    def test_entry_and_exit(self):
        cues = TrackCues()
        assert cues.entry_point() is None and cues.exit_point() is None
        cues.add_memory(10.0)
        # Con una sola, marcaste dónde entra, no dónde sale.
        assert cues.entry_point() == 10.0 and cues.exit_point() is None
        cues.add_memory(50.0)
        assert cues.exit_point() == 50.0


class TestJump:
    def _engine(self):
        engine = MixEngine()
        engine.decks[0].load(_loaded(_row(0)).samples, BeatGrid(120.0, 0.0, 9.0))
        engine.decks[1].load(_loaded(_row(1)).samples, BeatGrid(120.0, 0.0, 9.0))
        return engine

    def test_stopped_it_marks_where_it_enters(self):
        engine = self._engine()
        engine.jump(0, 10.0)
        assert engine.decks[0].position == 10.0 * SR and engine.decks[0].cue == 10.0 * SR

    def test_playing_alone_it_goes_right_there(self):
        engine = self._engine()
        deck = engine.decks[0]
        deck.playing = True
        deck.seek(SR * 5.1)
        engine.jump(0, 10.0)
        assert deck.position == 10.0 * SR and deck.cue != 10.0 * SR

    def test_in_sync_it_keeps_the_phase(self):
        engine = self._engine()
        a, b = engine.decks
        a.playing = b.playing = True
        a.seek(SR * 5.1)
        b.seek(SR * 5.1)
        engine.sync(1)
        before = engine.phase().offset_ms
        engine.jump(1, 20.0)
        assert abs(engine.phase().offset_ms - before) < 1.0
        assert 20.0 <= b.seconds() < 20.5


class TestExport:
    def _steps(self):
        return [SimpleNamespace(track=_row(0)), SimpleNamespace(track=_row(1))]

    def test_cues_travel_to_rekordbox(self, db, repo):
        cues = TrackCues()
        cues.set_hot(2, 12.5)
        cues.add_memory(30.0)
        xml = build_rekordbox_xml(self._steps(), "Set", {"id0": cues.all()})
        assert '<POSITION_MARK Name="" Type="0" Start="12.500" Num="2"/>' in xml
        assert '<POSITION_MARK Name="" Type="0" Start="30.000" Num="-1"/>' in xml
        import xml.etree.ElementTree as ET
        tracks = ET.fromstring(xml).find("COLLECTION").findall("TRACK")
        assert len(tracks[0].findall("POSITION_MARK")) == 2
        assert len(tracks[1].findall("POSITION_MARK")) == 0

    def test_without_cues_it_is_as_before(self):
        assert "POSITION_MARK" not in build_rekordbox_xml(self._steps(), "Set")


@pytest.fixture
def console(qapp, db):
    repo = SqliteCueRepository(db=db)
    pantalla = ConsoleWorkspace(lambda: ROWS, cue_repository=None)
    pantalla.pedidos = []
    original = pantalla.load_track

    def registrar(index, row):
        pantalla.pedidos.append((index, row["title"]))
        pantalla._requested[index] = row
        pantalla._tokens[index] += 1

    pantalla.load_track = registrar
    pantalla.real_load_track = original
    pantalla.repo = repo
    pantalla.activate()
    yield pantalla
    pantalla._timer.stop()


def _finish_load(console, index, row, bpm=128.0):
    console._on_loaded(index, console._tokens[index], _loaded(row, bpm))


class _DropEvent:
    def __init__(self, ids):
        self._mime = encode_track_ids(ids)
        self.accepted = False

    def mimeData(self):
        return self._mime

    def acceptProposedAction(self):
        self.accepted = True


class TestDragging:
    def test_the_table_can_start_a_drag(self, qapp):
        model = LibraryTableModel()
        model.set_tracks(ROWS)
        from PySide6.QtCore import Qt
        assert model.flags(model.index(0, 1)) & Qt.ItemIsDragEnabled

    def test_a_real_mouse_drag_on_the_list_carries_that_track(self, console, monkeypatch):
        """Con eventos de Qt: el arrastre del sistema no se puede simular en un test."""
        import ui.widgets.console_browser as browser_module
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        capturado = {}

        class DragFalso:
            def __init__(self, parent):
                pass

            def setMimeData(self, mime):
                capturado["mime"] = mime

            def exec(self, action):
                return action

        monkeypatch.setattr(browser_module, "QDrag", DragFalso)
        console.resize(1400, 860)
        console.show()
        QApplication.processEvents()
        tabla = console.browser.table
        vista = tabla.viewport()
        inicio = QPoint(tabla.columnViewportPosition(1) + 30, tabla.rowViewportPosition(2) + 10)

        def evento(tipo, pos, boton, botones):
            return QMouseEvent(tipo, QPointF(pos), QPointF(vista.mapToGlobal(pos)), boton, botones,
                               Qt.NoModifier)

        QApplication.sendEvent(vista, evento(QEvent.MouseButtonPress, inicio, Qt.LeftButton, Qt.LeftButton))
        QApplication.sendEvent(vista, evento(QEvent.MouseMove, inicio + QPoint(40, 40), Qt.NoButton, Qt.LeftButton))
        QApplication.sendEvent(vista, evento(QEvent.MouseButtonRelease, inicio + QPoint(40, 40), Qt.LeftButton, Qt.NoButton))
        assert decode_track_ids(capturado["mime"]) == ["id2"]

    def test_what_is_dragged_can_be_read_back(self, qapp):
        assert decode_track_ids(encode_track_ids(["a", "b"])) == ["a", "b"]

    def test_other_things_are_ignored(self, qapp):
        from PySide6.QtCore import QMimeData
        mime = QMimeData()
        mime.setText("hola")
        assert decode_track_ids(mime) == []

    def test_dropping_on_a_deck_loads_it(self, console):
        event = _DropEvent(["id2"])
        console.panel_b.dropEvent(event)
        assert event.accepted and console.pedidos == [(1, "Tema 2")]

    def test_dropping_two_loads_both_decks(self, console):
        console.panel_b.dropEvent(_DropEvent(["id1", "id2", "id3"]))
        assert console.pedidos == [(1, "Tema 1"), (0, "Tema 2")]

    def test_dropping_on_the_wave_loads_that_deck(self, console):
        console.wave_a.dropEvent(_DropEvent(["id3"]))
        assert console.pedidos == [(0, "Tema 3")]

    def test_an_unknown_track_does_nothing(self, console):
        console.panel_a.dropEvent(_DropEvent(["no-existe"]))
        assert console.pedidos == []

    def test_double_click_fills_the_empty_deck_first(self, console):
        console.load_on_free_deck(ROWS[0])
        console.load_on_free_deck(ROWS[1])
        assert console.pedidos == [(0, "Tema 0"), (1, "Tema 1")]

    def test_then_it_never_replaces_what_is_playing(self, console):
        _finish_load(console, 0, ROWS[0])
        _finish_load(console, 1, ROWS[1])
        console.engine.decks[0].playing = True
        console.load_on_free_deck(ROWS[2])
        assert console.pedidos == [(1, "Tema 2")]

    def test_the_list_shows_the_library(self, console):
        assert console.browser.table.model().rowCount() == 4


class TestPads:
    def _ready(self, console):
        _finish_load(console, 0, ROWS[0])
        return console.panel_a, console.engine.decks[0]

    def test_pads_start_off_until_loaded(self, console):
        assert not console.panel_a.pads[0].isEnabled()

    def test_an_empty_pad_marks_on_the_nearest_beat(self, console):
        panel, deck = self._ready(console)
        deck.seek(SR * 10.03)
        panel._on_pad(0)
        position = panel.cues.hot(0).position
        beat = deck.grid.beat_at(position)
        assert beat == pytest.approx(round(beat), abs=1e-6) and abs(position - 10.03) < 0.25

    def test_a_full_pad_jumps(self, console):
        panel, deck = self._ready(console)
        panel.cues.set_hot(0, 30.0)
        panel._on_pad(0)
        assert deck.seconds() == pytest.approx(30.0)

    def test_stopped_a_pad_also_sets_where_it_enters(self, console):
        panel, deck = self._ready(console)
        panel.cues.set_hot(0, 30.0)
        panel._on_pad(0)
        assert deck.cue == pytest.approx(30.0 * SR)

    def test_moving_and_clearing(self, console):
        panel, deck = self._ready(console)
        panel.cues.set_hot(0, 30.0)
        deck.seek(SR * 12.0)
        panel._move_pad(0)
        assert abs(panel.cues.hot(0).position - 12.0) < 0.25
        panel._clear_pad(0)
        assert panel.cues.hot(0) is None

    def test_the_waves_get_the_marks(self, console):
        panel, _ = self._ready(console)
        panel.cues.set_hot(0, 30.0)
        panel._refresh_cues()
        assert len(console.wave_a.cues) == 1 and len(panel.overview.cues) == 1

    def test_memory_button_and_walking(self, console):
        panel, deck = self._ready(console)
        deck.seek(SR * 10.0)
        panel._on_add_memory()
        deck.seek(SR * 20.0)
        panel._on_add_memory()
        assert panel.btn_memory_list.text() == "Lista (2)"
        primera, segunda = panel.cues.memories()
        deck.seek(SR * 40.0)
        panel._go_to_memory(-1)
        assert deck.seconds() == pytest.approx(segunda.position)
        panel._go_to_memory(-1)
        assert deck.seconds() == pytest.approx(primera.position)
        panel._go_to_memory(1)
        assert deck.seconds() == pytest.approx(segunda.position)

    def test_a_track_opens_at_its_first_memory(self, console, db):
        track = _track(db)
        console.cue_repository = console.repo
        console.repo.add_memory(track, 25.0)
        _finish_load(console, 0, {**ROWS[0], "id": track})
        assert console.engine.decks[0].seconds() == pytest.approx(25.0)
        assert console.panel_a.cues.persistent

    def test_an_online_track_warns_its_cues_are_not_saved(self, console):
        console.cue_repository = console.repo
        _finish_load(console, 0, {"title": "En línea", "stream_url": "https://x/1"})
        assert "no se guardan" in console.panel_a.warning.text()


class TestSet:
    def test_it_loads_the_first_transition(self, console):
        console.load_set(["id0", "id1", "id2", "id3"])
        assert console.pedidos == [(0, "Tema 0"), (1, "Tema 1")]
        assert console.browser.set_label.text() == "Transición 1 de 3"
        assert console.browser.source.currentText() == "Set del grafo (4)"
        assert console.browser.table.model().rowCount() == 4

    def test_the_order_is_the_one_of_the_set(self, console):
        console.load_set(["id3", "id0"])
        modelo = console.browser.table.model()
        from PySide6.QtCore import Qt
        titulos = [modelo.index(i, 1).data(Qt.DisplayRole) for i in range(2)]
        assert titulos == ["Tema 3", "Tema 0"]

    def test_next_keeps_the_track_that_is_playing(self, console):
        console.load_set(["id0", "id1", "id2"])
        console.pedidos.clear()
        console.go_to_transition(1)
        # El tema 1 ya está en B: sigue ahí, y el próximo va a A.
        assert console.pedidos == [(0, "Tema 2")]
        assert console._preferred_outgoing == 1

    def test_going_to_a_later_one_loads_both(self, console):
        console.load_set(["id0", "id1", "id2", "id3"])
        console.pedidos.clear()
        console.go_to_transition(2)
        assert [titulo for _, titulo in console.pedidos] == ["Tema 2", "Tema 3"]

    def test_it_stops_at_the_ends(self, console):
        console.load_set(["id0", "id1", "id2"])
        console.go_to_transition(99)
        assert console.set_index == 1 and not console.browser.btn_next.isEnabled()
        console.go_to_transition(-5)
        assert console.set_index == 0 and not console.browser.btn_previous.isEnabled()

    def test_a_set_of_one_does_nothing(self, console):
        console.load_set(["id0"])
        assert console.pedidos == []

    def test_the_outgoing_starts_near_its_end(self, console):
        console.load_set(["id0", "id1"])
        _finish_load(console, 0, ROWS[0])
        deck = console.engine.decks[0]
        assert deck.seconds() == pytest.approx(60.0 - 64 * deck.grid.period, abs=deck.grid.period)

    def test_the_advice_follows_the_direction_of_the_set(self, console):
        console.load_set(["id0", "id1", "id2"])
        _finish_load(console, 0, _row(2, "140"), 140.0)
        _finish_load(console, 1, _row(1, "128"), 128.0)
        console._preferred_outgoing = 1
        console._refresh_advice()
        assert "Subís de 128.0 a 140.0" in console.advice.text()
        console._preferred_outgoing = 0
        console._refresh_advice()
        assert "Bajás de 140.0 a 128.0" in console.advice.text()

    def test_mix_goes_from_the_one_the_set_says(self, console):
        _finish_load(console, 0, ROWS[0])
        _finish_load(console, 1, ROWS[1])
        console._preferred_outgoing = 1
        console._on_mix()
        assert console.engine._armed["outgoing"] == 1 and console.engine.crossfader == 1.0
