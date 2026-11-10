"""Preparar temas para mezclar de una vez, y los cues mejorados de la Consola."""

import os
import threading
import uuid

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from domain.cues import HOT, LABEL_DROP, LABEL_ENTRY, MANUAL, MEMORY, SLOT_DROP
from domain.track import AssetType, Track, TrackAsset
from infrastructure.database import DatabaseManager
from services.beatgrid_service import BeatGrid, precise_bpm
from services.cue_service import TrackCues
from services.deck_loader import LoadedTrack, build_waveform
from services.auto_cue_service import CueSuggestion
from services.mix_engine import SAMPLE_RATE as SR
from services.track_prep_service import SAMPLE_RATE, TrackPrepService
from storage.cue_repository import SqliteCueRepository
from storage.sqlite_track_repository import SqliteTrackRepository
from ui.workspaces.console_workspace import ConsoleWorkspace


def _song(bpm=128.0, parts=((16, False), (32, True), (16, False), (32, True), (16, False))):
    """Una canción de prueba a 22 050 Hz, con partes con y sin bombo."""
    sr = SAMPLE_RATE
    period = 60.0 / bpm
    total = sum(b for b, _ in parts) * 4
    y = np.zeros(int(total * period * sr) + sr, dtype=np.float32)
    t = np.arange(int(0.15 * sr)) / sr
    kick = (0.8 * np.sin(2 * np.pi * 60 * t) * np.exp(-t * 18)).astype(np.float32)
    hat = (0.08 * np.sin(2 * np.pi * 5000 * t) * np.exp(-t * 40)).astype(np.float32)
    beat = 0
    for bars, high in parts:
        for _ in range(bars * 4):
            i = int(beat * period * sr)
            sound = kick if high else hat
            y[i:i + sound.size] += sound[:y.size - i]
            beat += 1
    return y


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(tmp_path / "library.db")


@pytest.fixture
def repos(db):
    return SqliteTrackRepository(db=db), SqliteCueRepository(db=db)


def _track(repo, tmp_path, bpm=128.4, name="Tema"):
    track_id = uuid.uuid4()
    path = tmp_path / f"{name}.mp3"
    path.write_bytes(b"x")
    repo.save(Track(id=track_id, title=name, assets=[
        TrackAsset(id=uuid.uuid4(), track_id=track_id, asset_type=AssetType.AUDIO_MP3, file_path=path)
    ]))
    repo.save_analysis(track_id, bpm, "8A", 7)
    return repo.get_by_id(track_id)


class TestPreciseBpm:
    @pytest.mark.parametrize("measured, saved", [
        (127.999, 128.0), (130.005, 130.0), (159.996, 160.0), (132.95, 132.95), (124.5, 124.5),
    ])
    def test_round_tempos_stay_round(self, measured, saved):
        assert precise_bpm(measured) == saved


class TestPrepService:
    def _service(self, repos, song=None, tagging=None):
        tracks, cues = repos
        audio = _song() if song is None else song
        return TrackPrepService(tracks, cues, tagging, decode=lambda path: audio)

    def test_it_fixes_a_wrong_bpm_and_marks_cues(self, repos, tmp_path):
        tracks, cues = repos
        track = _track(tracks, tmp_path, bpm=128.4)
        result = self._service(repos).prepare(track)
        assert not result.error
        assert result.bpm_before == 128.4 and result.bpm_after == 128.0 and result.bpm_changed
        assert tracks.get_by_id(track.id).bpm == 128.0
        assert tracks.get_by_id(track.id).key_camelot == "8A"  # el tono no se toca
        saved = TrackCues(str(track.id), cues)
        assert saved.hot(SLOT_DROP).label == LABEL_DROP and result.cues_added > 0

    def test_a_right_bpm_is_left_alone(self, repos, tmp_path):
        tracks, _ = repos
        track = _track(tracks, tmp_path, bpm=128.0)
        assert not self._service(repos).prepare(track).bpm_changed

    def test_your_cues_are_kept(self, repos, tmp_path):
        tracks, cues = repos
        track = _track(tracks, tmp_path)
        TrackCues(str(track.id), cues).set_hot(SLOT_DROP, 1.0)
        result = self._service(repos).prepare(track)
        mine = TrackCues(str(track.id), cues).hot(SLOT_DROP)
        assert mine.position == 1.0 and mine.origin == MANUAL and result.cues_kept >= 1

    def test_derived_tags_follow_the_new_bpm(self, repos, tmp_path):
        tracks, _ = repos
        track = _track(tracks, tmp_path)
        seen = []

        class Tagging:
            def sync_derived(self, track_id, bpm, key, energy, spectral_cutoff=None):
                seen.append((track_id, bpm, key, energy))

        self._service(repos, tagging=Tagging()).prepare(track)
        assert seen == [(str(track.id), 128.0, "8A", 7)]

    def test_without_a_pulse_nothing_is_written(self, repos, tmp_path):
        tracks, cues = repos
        track = _track(tracks, tmp_path)
        noise = np.random.default_rng(1).normal(0, 0.1, SAMPLE_RATE * 60).astype(np.float32)
        result = self._service(repos, song=noise).prepare(track)
        assert "pulso" in result.error
        assert tracks.get_by_id(track.id).bpm == 128.4 and cues.for_track(str(track.id)) == []

    def test_a_missing_file_is_reported(self, repos, tmp_path):
        tracks, _ = repos
        track = _track(tracks, tmp_path)
        (tmp_path / "Tema.mp3").unlink()
        assert "archivo" in self._service(repos).prepare(track).error

    def test_one_failure_does_not_stop_the_rest(self, repos, tmp_path):
        tracks, cues = repos
        a = _track(tracks, tmp_path, name="A")
        b = _track(tracks, tmp_path, name="B")

        def decode(path):
            if path.endswith("A.mp3"):
                raise RuntimeError("roto")
            return _song()

        service = TrackPrepService(tracks, cues, decode=decode)
        results = service.prepare_many([a, b])
        assert [bool(r.error) for r in results] == [True, False]

    def test_cancelling_stops_before_the_next(self, repos, tmp_path):
        tracks, _ = repos
        a, b = _track(tracks, tmp_path, name="A"), _track(tracks, tmp_path, name="B")
        stop = threading.Event()
        results = self._service(repos).prepare_many([a, b], on_done=lambda r: stop.set(), cancelled=stop)
        assert len(results) == 1


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


ROW = {"id": "a", "title": "Uno", "artist": "X", "key": "8A", "bpm": "120", "path": "C:/a.mp3"}
SUGGESTIONS = (CueSuggestion(HOT, 10.0, LABEL_ENTRY, 0), CueSuggestion(MEMORY, 10.0, LABEL_ENTRY),
               CueSuggestion(HOT, 30.0, LABEL_DROP, SLOT_DROP))


def _loaded(suggestions=()):
    y = np.zeros(SR * 60, dtype=np.float32)
    samples = np.stack((y, y), axis=1)
    return LoadedTrack(ROW, samples, BeatGrid(120.0, 0.0, 9.0), "8A", build_waveform(y), suggestions)


@pytest.fixture
def console(qapp):
    pantalla = ConsoleWorkspace(lambda: [ROW])
    pantalla.activate()
    yield pantalla
    pantalla._timer.stop()


class TestPadsTeach:
    def test_a_named_pad_shows_its_name(self, console):
        console._on_loaded(0, console._tokens[0], _loaded(SUGGESTIONS))
        panel = console.panel_a
        panel.apply_auto_cues()
        assert panel.pads[SLOT_DROP].text() == "2\nDrop"
        assert panel.pads[5].text() == "6"


class TestHoldToPreview:
    def _ready(self, console):
        console._on_loaded(0, console._tokens[0], _loaded())
        panel, deck = console.panel_a, console.engine.decks[0]
        panel.cues.set_hot(0, 30.0)
        panel._refresh_cues()
        return panel, deck

    def test_holding_a_pad_plays_from_there_and_releasing_goes_back(self, console):
        panel, deck = self._ready(console)
        panel.pads[0].pressed.emit()
        panel._preview_timer.timeout.emit()   # pasó el tiempo de mantener apretado
        assert deck.playing and deck.seconds() == pytest.approx(30.0)
        deck.seek(SR * 33.0)                   # sonó un rato
        panel.pads[0].released.emit()
        assert not deck.playing and deck.seconds() == pytest.approx(30.0)

    def test_a_quick_click_only_moves_the_entry(self, console):
        panel, deck = self._ready(console)
        panel.pads[0].pressed.emit()
        panel.pads[0].released.emit()
        panel.pads[0].clicked.emit()
        assert not deck.playing and deck.cue == pytest.approx(30.0 * SR)

    def test_while_playing_a_pad_just_jumps(self, console):
        panel, deck = self._ready(console)
        deck.playing = True
        panel.pads[0].pressed.emit()
        assert not panel._preview_timer.isActive()
        panel.pads[0].clicked.emit()
        assert deck.playing and deck.seconds() == pytest.approx(30.0)

    def test_holding_back_previews_from_the_entry(self, console):
        panel, deck = self._ready(console)
        deck.cue = SR * 12.0
        panel.btn_cue.pressed.emit()
        panel._preview_timer.timeout.emit()
        assert deck.playing
        panel.btn_cue.released.emit()
        panel.btn_cue.clicked.emit()
        assert not deck.playing and deck.seconds() == pytest.approx(12.0)


class TestAutoCuesOnLoad:
    def test_with_the_option_on_a_bare_track_gets_marked(self, console):
        console.browser.auto_cues.setChecked(True)
        console._on_loaded(0, console._tokens[0], _loaded(SUGGESTIONS))
        assert console.panel_a.cues.hot(SLOT_DROP).label == LABEL_DROP
        assert console.engine.decks[0].seconds() == pytest.approx(10.0)

    def test_with_the_option_off_it_only_offers(self, console):
        console.browser.auto_cues.setChecked(False)
        console._on_loaded(0, console._tokens[0], _loaded(SUGGESTIONS))
        assert console.panel_a.cues.all() == []


class TestPrepareTheSet:
    def test_the_button_asks_with_the_rows_of_the_set(self, console):
        pedidos = []
        console.browser.prepare_requested.connect(pedidos.append)
        rows = [ROW, {**ROW, "id": "b", "title": "Dos"}]
        console.browser.show_set(rows)
        assert not console.browser.btn_prepare.isHidden()
        console.browser.btn_prepare.click()
        assert [r["id"] for r in pedidos[0]] == ["a", "b"]

    def test_progress_is_shown_and_the_button_waits(self, console):
        console.browser.show_prep_progress(1, 3)
        assert "1 de 3" in console.browser.prep_status.text() and not console.browser.btn_prepare.isEnabled()
        console.browser.show_prep_progress(0, 0)
        assert console.browser.prep_status.text() == "" and console.browser.btn_prepare.isEnabled()
