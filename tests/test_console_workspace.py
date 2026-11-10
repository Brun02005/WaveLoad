"""La Consola y lo que la alimenta, sin parlantes ni red."""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from services.analysis_service import AnalysisResult
from services.beatgrid_service import BeatGrid
from services.compatibility_service import describe_match
from services.deck_loader import LoadedTrack, build_waveform, load_deck_track
from services.mix_engine import CUT_BEATS, HOP, MODE_CUT, MODE_RAMP, MixEngine, SAMPLE_RATE as SR
from services.recommendation_service import Recommendation, RecommendationService, YOUTUBE
from services.transition_advisor import PHASE_OK_MS, describe_phase
from ui.workspaces.console_workspace import ConsoleWorkspace
from ui.workspaces.discover_workspace import DiscoverWorkspace

ROW_A = {"id": "a", "title": "Uno", "artist": "X", "key": "8A", "bpm": "128", "path": "C:/a.mp3"}
ROW_B = {"id": "b", "title": "Dos", "artist": "Y", "key": "9A", "bpm": "140", "path": "C:/b.mp3"}


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _audio(seconds=60.0):
    t = np.arange(int(seconds * SR)) / SR
    y = (0.3 * np.sin(2 * np.pi * 110 * t)).astype(np.float32)
    return np.stack((y, y), axis=1)


def _loaded(row, bpm, key):
    samples = _audio()
    return LoadedTrack(row, samples, BeatGrid(bpm, 0.1, 9.0), key, build_waveform(samples.mean(axis=1)))


@pytest.fixture
def console(qapp):
    pantalla = ConsoleWorkspace(lambda: [ROW_A, ROW_B])
    pantalla.activate()
    yield pantalla
    pantalla._timer.stop()


def _load_both(console, bpm_a=128.0, bpm_b=140.0):
    console._on_loaded(0, console._tokens[0], _loaded(ROW_A, bpm_a, "8A"))
    console._on_loaded(1, console._tokens[1], _loaded(ROW_B, bpm_b, "9A"))


class TestConsole:
    def test_it_advises_when_both_are_loaded(self, console):
        _load_both(console)
        assert "Subís de 128.0 a 140.0" in console.advice.text()
        assert console.bars_combo.currentData() == 32
        assert console.mode_combo.currentData() == MODE_RAMP

    def test_a_huge_jump_suggests_a_cut(self, console):
        _load_both(console, 128.0, 165.0)
        assert console.mode_combo.currentData() == MODE_CUT

    def test_it_says_when_going_down(self, console):
        _load_both(console, 140.0, 128.0)
        assert "Bajás de 140.0 a 128.0" in console.advice.text()

    def test_controls_stay_off_until_loaded(self, console):
        assert not console.panel_a.btn_play.isEnabled()
        console._on_loaded(0, console._tokens[0], _loaded(ROW_A, 128.0, "8A"))
        assert console.panel_a.btn_play.isEnabled() and not console.panel_b.btn_play.isEnabled()

    def test_a_late_load_of_another_track_is_ignored(self, console):
        viejo = console._tokens[0]
        console._tokens[0] += 1
        console._on_loaded(0, viejo, _loaded(ROW_A, 128.0, "8A"))
        assert not console.engine.decks[0].loaded

    def test_play_toggles(self, console):
        _load_both(console)
        console.toggle_play(0)
        assert console.engine.decks[0].playing
        console.toggle_play(0)
        assert not console.engine.decks[0].playing

    def test_starting_tells_the_other_player_to_be_quiet(self, console):
        _load_both(console)
        avisos = []
        console.playback_started.connect(lambda: avisos.append(1))
        console.toggle_play(0)
        assert avisos == [1]

    def test_the_other_player_silences_it(self, console):
        _load_both(console)
        console.toggle_play(0)
        console.pause_all()
        assert not console.engine.is_active()

    def test_clicking_a_stopped_deck_sets_where_it_enters_on_a_beat(self, console):
        _load_both(console)
        panel, deck = console.panel_b, console.engine.decks[1]
        panel._on_seek(0.5)
        beat = deck.grid.beat_at(deck.position / SR)
        assert beat == pytest.approx(round(beat), abs=1e-3) and deck.cue == deck.position

    def test_mix_starts_the_outgoing_if_nothing_was_playing(self, console):
        _load_both(console)
        console._on_mix()
        assert console.engine.decks[0].playing and console.engine.armed_beats_left() is not None
        assert console.btn_replay.isEnabled()

    def test_a_cut_is_short_whatever_the_length_says(self, console):
        _load_both(console)
        console.bars_combo.setCurrentIndex(console.bars_combo.findData(32))
        console.mode_combo.setCurrentIndex(console.mode_combo.findData(MODE_CUT))
        assert not console.bars_combo.isEnabled()
        console._on_mix()
        assert console.engine._armed["beats"] == CUT_BEATS

    def test_a_ramp_uses_the_chosen_length(self, console):
        _load_both(console)
        console.mode_combo.setCurrentIndex(console.mode_combo.findData(MODE_RAMP))
        console.bars_combo.setCurrentIndex(console.bars_combo.findData(8))
        assert console.bars_combo.isEnabled()
        console._on_mix()
        assert console.engine._armed["beats"] == 32.0

    def test_the_button_says_which_way_is_mixing(self, console):
        _load_both(console)
        console._on_mix()
        console._tick()
        assert console.btn_mix.text() == "Mezclando A a B" and not console.btn_mix.isEnabled()
        assert console.btn_both.text() == "Parar los dos"
        assert not console.btn_cancel.isHidden()

    def test_a_failed_load_keeps_showing_which_track_it_was(self, console):
        console.panel_a.show_loading(ROW_A)
        console._on_load_failed(0, console._tokens[0], "No se pudo")
        assert console.panel_a.title.full_text() == "Uno"
        assert console.panel_a.warning.text() == "No se pudo"

    def test_mix_goes_from_the_one_that_is_playing(self, console):
        _load_both(console)
        console.engine.decks[1].playing = True
        console.engine.crossfader = 1.0
        console._on_mix()
        assert console.engine._armed["outgoing"] == 1

    def test_mix_needs_both_tracks(self, console):
        console._on_loaded(0, console._tokens[0], _loaded(ROW_A, 128.0, "8A"))
        console._on_mix()
        assert "Faltan" in console.mix_state.text()

    def test_sync_button_goes_back_if_it_cannot(self, console):
        console._on_loaded(0, console._tokens[0], _loaded(ROW_A, 128.0, "8A"))
        console.btn_sync.setChecked(True)
        console._on_sync(True)
        assert not console.btn_sync.isChecked()

    def test_the_tick_shows_what_is_happening(self, console):
        _load_both(console, 128.0, 128.0)
        a, b = console.engine.decks
        a.playing = b.playing = True
        a.seek(SR * 5.0)
        b.seek(SR * 5.0 + SR * 0.05)
        console._tick()
        assert "Zapatean" in console.phase_text.text()

    def test_without_keylock_the_chip_shows_the_real_key(self, console):
        _load_both(console)
        panel, deck = console.panel_a, console.engine.decks[0]
        deck.rate = 1.0595
        assert panel.sounding_key() == "8A"
        deck.keylock = False
        assert panel.sounding_key() == "3A"


class TestReplay:
    def _engine(self, loaded_a, loaded_b):
        engine = MixEngine()
        engine.decks[0].load(loaded_a.samples, loaded_a.grid)
        engine.decks[1].load(loaded_b.samples, loaded_b.grid)
        return engine

    def _until(self, engine, condition):
        for _ in range(int(120 * SR / HOP)):
            if condition():
                return
            engine.render(HOP)
        raise AssertionError("no pasó")

    def test_it_repeats_the_same_transition_after_it_ended(self):
        engine = self._engine(_loaded(ROW_A, 128.0, "8A"), _loaded(ROW_B, 134.0, "9A"))
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 10.0)
        b.seek(SR * 5.0)
        engine.start_transition(0, beats=16.0)
        at_beat = engine._armed["at_beat"]
        self._until(engine, lambda: engine.transition is not None)
        entrada_b = b.position
        self._until(engine, lambda: engine.transition is None)
        assert not a.playing

        assert engine.replay(lead_beats=8.0)
        assert a.playing and not b.playing and engine.crossfader == 0.0
        assert a.beat_position() == pytest.approx(at_beat - 8.0, abs=0.01)
        self._until(engine, lambda: engine.transition is not None)
        assert b.position == pytest.approx(entrada_b, abs=SR * 0.03)
        assert engine.master_bpm == pytest.approx(128.0, rel=1e-2)

    def test_there_is_nothing_to_repeat_at_first(self):
        assert MixEngine().replay() is False


class TestPhaseText:
    def _reading(self, offset, gap=0.0):
        return SimpleNamespace(offset_ms=offset, tempo_gap=gap)

    def test_nothing_playing(self):
        assert describe_phase(None)[0] == "idle"

    def test_in_phase(self):
        assert describe_phase(self._reading(PHASE_OK_MS - 1))[0] == "ok"

    def test_almost(self):
        assert describe_phase(self._reading(25.0))[0] == "warn"

    def test_clash_says_which_way(self):
        estado, texto = describe_phase(self._reading(50.0))
        assert estado == "clash" and "adelantado" in texto
        assert "atrasado" in describe_phase(self._reading(-50.0))[1]

    def test_a_tempo_gap_warns_even_if_they_coincide_now(self):
        estado, texto = describe_phase(self._reading(0.0, 0.03))
        assert estado == "clash" and "separar" in texto


class TestLoading:
    def _fakes(self):
        calls = {"resolved": [], "analyzed": 0}

        def decode(source, duration):
            calls["source"] = source
            return _audio(60.0)

        def resolve(url):
            calls["resolved"].append(url)
            return f"stream:{url}"

        def analyze(mono, sample_rate):
            calls["analyzed"] += 1
            return AnalysisResult(128.0, "5A", "Cm", 5)

        return calls, dict(decode=decode, resolve=resolve, analyze=analyze)

    def test_a_library_track_uses_its_file_and_its_data(self):
        calls, fakes = self._fakes()
        loaded = load_deck_track(ROW_A, **fakes)
        assert calls["source"] == "C:/a.mp3" and calls["analyzed"] == 0 and loaded.key == "8A"

    def test_an_online_track_is_resolved_and_analyzed(self):
        calls, fakes = self._fakes()
        loaded = load_deck_track({"title": "En línea", "stream_url": "https://x/1"}, **fakes)
        assert calls["resolved"] == ["https://x/1"] and calls["source"] == "stream:https://x/1"
        assert calls["analyzed"] == 1 and loaded.key == "5A"

    def test_a_missing_file_with_no_link_says_so(self):
        _, fakes = self._fakes()
        with pytest.raises(ValueError):
            load_deck_track({"title": "Perdido", "path": "C:/a.mp3", "missing": True}, **fakes)

    def test_the_waveform_is_normalized_and_shows_lows_apart(self):
        waveform = build_waveform(_audio(2.0).mean(axis=1))
        assert 0.99 <= waveform.full.max() <= 1.0
        assert waveform.lows.max() > 0.5


class TestMatchWithSeed:
    SEED = {"key": "8A", "bpm": "128"}

    def test_a_good_match_says_why(self):
        assert describe_match(self.SEED, "8A", 130.0) == ("Perfecta", True)

    def test_a_key_clash(self):
        assert describe_match(self.SEED, "3B", 128.0) == ("Tono choca", False)

    def test_too_far_in_tempo(self):
        assert describe_match(self.SEED, "8A", 170.0) == ("Mucha diferencia de BPM", False)

    def test_half_time_is_fine(self):
        texto, mezcla = describe_match(self.SEED, "8A", 64.0)
        assert mezcla and "mitad" in texto

    def test_without_data_it_does_not_judge(self):
        assert describe_match({"key": "—"}, "8A", 128.0) == ("", True)


class _FakeStreamAnalysis:
    def __init__(self, known=None):
        self.known = known or {}

    def cached(self, url):
        return self.known.get(url)


class TestDiscoverAnalysis:
    def _ws(self, qapp, monkeypatch, known):
        monkeypatch.setattr(DiscoverWorkspace, "_search", lambda self, source, force=False: None)
        pantalla = DiscoverWorkspace(RecommendationService({}), lambda: [ROW_A, ROW_B],
                                     stream_analysis=_FakeStreamAnalysis(known))
        pantalla.activate()
        return pantalla

    def test_rows_show_bpm_key_and_how_they_fit(self, qapp, monkeypatch):
        rec = Recommendation("https://x/1", "Nueva", "Alguien", YOUTUBE, 200)
        ws = self._ws(qapp, monkeypatch, {"https://x/1": AnalysisResult(130.0, "8A", "Am", 6)})
        ws.set_seed(ROW_A)
        ws._on_results(ws._token, YOUTUBE, [rec], "")
        fila = ws.section_youtube.row_widgets()[0]
        assert "130 BPM" in fila.detail_label.full_text() and "Perfecta" in fila.detail_label.full_text()
        assert fila.chip.text() == "8A" and fila.mixes

    def test_a_clash_is_said(self, qapp, monkeypatch):
        rec = Recommendation("https://x/1", "Nueva", "Alguien", YOUTUBE, 200)
        ws = self._ws(qapp, monkeypatch, {"https://x/1": AnalysisResult(128.0, "3B", "C", 6)})
        ws.set_seed(ROW_A)
        ws._on_results(ws._token, YOUTUBE, [rec], "")
        fila = ws.section_youtube.row_widgets()[0]
        assert "Tono choca" in fila.detail_label.full_text() and not fila.mixes

    def test_a_failed_analysis_leaves_the_row_as_it_was(self, qapp, monkeypatch):
        rec = Recommendation("https://x/1", "Nueva", "Alguien", YOUTUBE, 200)
        ws = self._ws(qapp, monkeypatch, {"https://x/1": AnalysisResult(128.0, "8A", "Am", 6)})
        ws.set_seed(ROW_A)
        ws._on_results(ws._token, YOUTUBE, [rec], "")
        ws._on_stream_analyzed("https://x/1", None)
        fila = ws.section_youtube.row_widgets()[0]
        assert "analizando" not in fila.detail_label.full_text() and fila.chip.isHidden()

    def test_trying_a_mix_passes_what_is_known(self, qapp, monkeypatch):
        rec = Recommendation("https://x/1", "Nueva", "Alguien", YOUTUBE, 200)
        ws = self._ws(qapp, monkeypatch, {"https://x/1": AnalysisResult(130.0, "8A", "Am", 6)})
        ws.set_seed(ROW_A)
        ws._on_results(ws._token, YOUTUBE, [rec], "")
        pedidos = []
        ws.mix_requested.connect(lambda a, b: pedidos.append((a, b)))
        ws.section_youtube.row_widgets()[0].mix_btn.click()
        semilla, otra = pedidos[0]
        assert semilla == ROW_A
        assert otra["stream_url"] == "https://x/1" and otra["bpm"] == 130.0 and otra["key"] == "8A"
