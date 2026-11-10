"""Empatar a mano, cues automáticos y la guía."""

import os

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from domain.cues import (
    AUTO, HOT, LABEL_BEFORE_DROP, LABEL_BREAKDOWN, LABEL_DROP, LABEL_ENTRY, LABEL_EXIT, LABEL_PURPOSE,
    LABEL_SECOND_DROP, MANUAL, MEMORY, SLOT_DROP, SLOT_ENTRY, SLOT_EXIT,
)
from infrastructure.database import DatabaseManager
from services.auto_cue_service import CueSuggestion, analyze_structure
from services.beatgrid_service import BeatGrid
from services.cue_service import TrackCues
from services.deck_loader import LoadedTrack, build_waveform
from services.mix_engine import HOP, MixEngine, SAMPLE_RATE as SR
from services.transition_advisor import PHASE_OK_MS, describe_phase
from storage.cue_repository import SqliteCueRepository
from ui.dialogs.console_guide_dialog import (
    AUTO_GUIDE, ConsoleGuideDialog, HOT_GUIDE, MATCHING, MEMORY_GUIDE, PAGES,
)
from ui.widgets.deck_wave import PIXELS_PER_SECOND, WHEEL_STEP_SECONDS
from ui.workspaces.console_workspace import ConsoleWorkspace, FINE_BPM_STEP

BPM = 120.0
PERIOD = 60.0 / BPM
ROW = {"id": "a", "title": "Uno", "artist": "X", "key": "8A", "bpm": "120", "path": "C:/a.mp3"}


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _song(parts, bpm=BPM, sr=SR, pickup_beats=0):
    """``parts`` son (compases, con graves). Con graves lleva bombo en cada beat; sin
    ellos, sólo un sonido agudo: como un quiebre de verdad."""
    period = 60.0 / bpm
    total_beats = sum(bars for bars, _ in parts) * 4 + pickup_beats
    y = np.zeros(int(total_beats * period * sr) + sr, dtype=np.float32)
    t = np.arange(int(0.15 * sr)) / sr
    kick = (0.8 * np.sin(2 * np.pi * 60 * t) * np.exp(-t * 18)).astype(np.float32)
    hat = (0.08 * np.sin(2 * np.pi * 5000 * t) * np.exp(-t * 40)).astype(np.float32)
    beat = pickup_beats
    for bars, high in parts:
        for _ in range(bars * 4):
            i = int(beat * period * sr)
            sound = kick if high else hat
            y[i:i + sound.size] += sound
            beat += 1
    return y


def _labels(structure, kind):
    return [s.label for s in structure.suggestions if s.kind == kind]


def _bar(structure, label, kind=HOT):
    position = next(s.position for s in structure.suggestions if s.label == label and s.kind == kind)
    return structure.grid.beat_at(position) / 4


class TestStructure:
    GRID = BeatGrid(BPM, 0.0, 9.0)

    def test_a_classic_track(self):
        y = _song([(16, False), (32, True), (16, False), (32, True), (16, False)])
        st = analyze_structure(y, SR, self.GRID)
        assert _labels(st, HOT) == [LABEL_ENTRY, LABEL_DROP, LABEL_BREAKDOWN, LABEL_SECOND_DROP, LABEL_EXIT]
        assert _bar(st, LABEL_DROP) == pytest.approx(16, abs=0.01)
        assert _bar(st, LABEL_BREAKDOWN) == pytest.approx(48, abs=0.01)
        assert _bar(st, LABEL_SECOND_DROP) == pytest.approx(64, abs=0.01)
        assert _bar(st, LABEL_EXIT) == pytest.approx(96, abs=0.01)

    def test_memories_mark_the_way_in_order(self):
        y = _song([(32, False), (32, True), (16, False), (32, True), (16, False)])
        st = analyze_structure(y, SR, self.GRID)
        memories = sorted((s for s in st.suggestions if s.kind == MEMORY), key=lambda s: s.position)
        assert [m.label for m in memories] == [
            LABEL_ENTRY, LABEL_BEFORE_DROP, LABEL_DROP, LABEL_BREAKDOWN, LABEL_SECOND_DROP, LABEL_EXIT,
        ]
        assert _bar(st, LABEL_BEFORE_DROP, MEMORY) == pytest.approx(16, abs=0.01)

    def test_every_track_uses_the_same_buttons(self):
        y = _song([(16, False), (32, True), (16, False), (32, True), (16, False)])
        slots = {s.label: s.slot for s in analyze_structure(y, SR, self.GRID).suggestions if s.kind == HOT}
        assert slots[LABEL_ENTRY] == SLOT_ENTRY and slots[LABEL_DROP] == SLOT_DROP
        assert slots[LABEL_EXIT] == SLOT_EXIT

    def test_it_finds_where_the_bar_starts(self):
        """El tema arranca con dos golpes sueltos: el primer tiempo no es el primer beat."""
        y = _song([(16, False), (32, True), (16, False), (32, True)], pickup_beats=2)
        st = analyze_structure(y, SR, self.GRID)
        drop = next(s.position for s in st.suggestions if s.label == LABEL_DROP)
        assert drop == pytest.approx((2 + 16 * 4) * PERIOD, abs=0.01)
        assert st.grid.beat_at(drop) % 4 == pytest.approx(0.0, abs=1e-6)

    def test_a_short_pause_is_not_a_breakdown(self):
        y = _song([(16, False), (32, True), (4, False), (32, True), (16, False)])
        st = analyze_structure(y, SR, self.GRID)
        assert LABEL_BREAKDOWN not in _labels(st, HOT) and LABEL_SECOND_DROP not in _labels(st, HOT)

    def test_a_fill_in_the_intro_is_not_the_drop(self):
        y = _song([(4, False), (4, True), (4, False), (48, True), (16, False)])
        st = analyze_structure(y, SR, self.GRID)
        assert _bar(st, LABEL_DROP) == pytest.approx(12, abs=0.01)

    def test_a_track_without_parts_only_gets_entry_and_exit(self):
        st = analyze_structure(_song([(64, True)]), SR, self.GRID)
        assert _labels(st, HOT) == [LABEL_ENTRY, LABEL_EXIT]

    def test_the_exit_of_a_short_edit_is_not_at_the_middle(self):
        st = analyze_structure(_song([(40, True)]), SR, self.GRID)
        assert _bar(st, LABEL_EXIT) >= 28

    def test_silence_at_the_start_is_skipped(self):
        y = np.concatenate((np.zeros(4 * 4 * int(PERIOD * SR), dtype=np.float32),
                            _song([(16, False), (32, True), (16, False)])))
        st = analyze_structure(y, SR, self.GRID)
        assert _bar(st, LABEL_ENTRY) == pytest.approx(4, abs=0.01)

    def test_a_very_short_track_gets_nothing(self):
        assert analyze_structure(_song([(8, True)]), SR, self.GRID).suggestions == ()

    def test_every_cue_falls_inside_the_track_and_on_a_bar(self):
        y = _song([(16, False), (32, True), (16, False), (32, True), (16, False)])
        st = analyze_structure(y, SR, self.GRID)
        for s in st.suggestions:
            assert 0 <= s.position < y.size / SR
            assert st.grid.beat_at(s.position) % 4 == pytest.approx(0.0, abs=1e-6)


class TestApplyingAutomaticCues:
    SUGGESTIONS = (
        CueSuggestion(HOT, 10.0, LABEL_ENTRY, SLOT_ENTRY),
        CueSuggestion(MEMORY, 10.0, LABEL_ENTRY),
        CueSuggestion(HOT, 50.0, LABEL_DROP, SLOT_DROP),
        CueSuggestion(MEMORY, 50.0, LABEL_DROP),
    )

    def test_they_are_marked_as_automatic_with_their_name(self):
        cues = TrackCues()
        assert cues.apply_suggestions(self.SUGGESTIONS) == (4, 0)
        assert cues.hot(SLOT_DROP).label == LABEL_DROP and cues.hot(SLOT_DROP).origin == AUTO
        assert cues.has_automatic()

    def test_your_hot_cue_stays(self):
        cues = TrackCues()
        cues.set_hot(SLOT_DROP, 77.0)
        assert cues.apply_suggestions(self.SUGGESTIONS) == (3, 1)
        assert cues.hot(SLOT_DROP).position == 77.0 and cues.hot(SLOT_DROP).origin == MANUAL

    def test_your_memory_stays(self):
        cues = TrackCues()
        cues.add_memory(50.0)
        assert cues.apply_suggestions(self.SUGGESTIONS) == (3, 1)
        assert next(c for c in cues.memories() if c.position == 50.0).origin == MANUAL

    def test_removing_takes_only_the_automatic(self):
        cues = TrackCues()
        cues.set_hot(5, 5.0)
        cues.apply_suggestions(self.SUGGESTIONS)
        cues.clear_automatic()
        assert [c.slot for c in cues.all()] == [5] and not cues.has_automatic()

    def test_applying_twice_does_not_pile_up(self):
        cues = TrackCues()
        cues.apply_suggestions(self.SUGGESTIONS)
        cues.apply_suggestions(self.SUGGESTIONS)
        assert len(cues.all()) == 4

    def test_they_are_saved_with_name_and_origin(self, tmp_path):
        db = DatabaseManager(tmp_path / "library.db")
        with db.get_connection() as conn:
            conn.execute("INSERT INTO tracks (id, title, created_at, updated_at) VALUES ('t','T','x','x')")
        repo = SqliteCueRepository(db=db)
        TrackCues("t", repo).apply_suggestions(self.SUGGESTIONS)
        reopened = TrackCues("t", repo)
        assert reopened.hot(SLOT_DROP).label == LABEL_DROP and reopened.has_automatic()
        reopened.clear_automatic()
        assert repo.for_track("t") == []

    def test_an_older_table_gets_the_new_columns(self, tmp_path):
        import sqlite3
        path = tmp_path / "library.db"
        DatabaseManager(path)
        conn = sqlite3.connect(path)
        conn.execute("DROP TABLE track_cues")
        conn.execute(
            "CREATE TABLE track_cues (id INTEGER PRIMARY KEY AUTOINCREMENT, track_id TEXT NOT NULL,"
            " kind TEXT NOT NULL, slot INTEGER, position REAL NOT NULL, created_at TEXT NOT NULL,"
            " UNIQUE (track_id, kind, slot))"
        )
        conn.execute("INSERT INTO track_cues (track_id, kind, slot, position, created_at)"
                     " VALUES ('t', 'hot', 0, 3.0, 'x')")
        conn.commit()
        conn.close()
        cue = SqliteCueRepository(db=DatabaseManager(path)).for_track("t")[0]
        assert cue.position == 3.0 and cue.label == "" and cue.origin == MANUAL


def _clicks(bpm=BPM, seconds=60.0):
    y = np.zeros(int(seconds * SR), dtype=np.float32)
    t = np.arange(int(0.05 * SR)) / SR
    kick = (0.5 * np.sin(2 * np.pi * 80 * t) * np.exp(-t * 40)).astype(np.float32)
    for beat in range(int(seconds * bpm / 60) - 1):
        i = int(beat * 60.0 / bpm * SR)
        y[i:i + kick.size] += kick
    return np.stack((y, y), axis=1)


def _engine():
    engine = MixEngine()
    engine.decks[0].load(_clicks(), BeatGrid(BPM, 0.0, 9.0))
    engine.decks[1].load(_clicks(), BeatGrid(BPM, 0.0, 9.0))
    return engine


def _run(engine, seconds):
    for _ in range(int(seconds * SR / HOP)):
        engine.render(HOP)


class TestShifting:
    def test_stopped_it_moves_and_stays_as_the_entry_point(self):
        engine = _engine()
        engine.decks[0].seek(SR * 10.0)
        engine.shift(0, SR * 0.5)
        assert engine.decks[0].position == 10.5 * SR and engine.decks[0].cue == 10.5 * SR

    def test_playing_it_corrects_the_phase_exactly(self):
        engine = _engine()
        a, b = engine.decks
        a.seek(SR * 10.0)
        b.seek(SR * 10.0 - SR * 0.040)
        a.playing = b.playing = True
        _run(engine, 0.5)
        assert engine.phase().offset_ms == pytest.approx(-40.0, abs=1.0)
        engine.shift(1, SR * 0.040)
        _run(engine, 1.0)
        assert abs(engine.phase().offset_ms) < 1.0
        assert b.bend == 0.0

    def test_it_does_not_change_the_tempo_afterwards(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        engine.shift(0, SR * 0.1)
        _run(engine, 2.0)
        before = deck.position
        _run(engine, 1.0)
        assert deck.position - before == pytest.approx(SR, abs=HOP * 1.1)
        assert deck.rate == 1.0

    def test_backwards_too(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        engine.shift(0, -SR * 0.1)
        _run(engine, 1.0)
        assert deck.position == pytest.approx(SR * 10.9, abs=HOP * 1.1)

    def test_it_never_cuts_while_moving_a_little(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        _run(engine, 0.2)
        engine.shift(0, SR * 0.05)
        assert deck.bend != 0.0  # se corre de a poco, no salta

    def test_a_big_move_jumps(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        engine.shift(0, SR * 2.0)
        assert deck.position == 12.0 * SR and deck.bend == 0.0

    def test_with_nothing_loaded_nothing_happens(self):
        engine = MixEngine()
        engine.shift(0, SR)
        assert engine.decks[0].position == 0.0

    def test_playing_together_starts_them_on_the_same_portion(self):
        engine = _engine()
        a, b = engine.decks
        a.seek(SR * 10.0)
        b.seek(SR * 20.0)
        engine.play_together(True)
        assert a.playing and b.playing
        _run(engine, 3.0)
        assert engine.phase().offset_ms == pytest.approx(0.0, abs=0.5)
        engine.play_together(False)
        assert not engine.is_active()

    def test_stopping_together_cancels_an_armed_mix(self):
        engine = _engine()
        engine.decks[0].playing = True
        engine.decks[0].seek(SR * 10.0)
        engine.start_transition(0, beats=16.0)
        engine.play_together(False)
        assert engine.armed_beats_left() is None and not engine.is_active()


class TestPhaseWords:
    def _r(self, offset=0.0, gap=0.0, bpm=128.0):
        return type("R", (), {"offset_ms": offset, "tempo_gap": gap, "bpm": bpm})()

    def test_it_says_how_much_faster_in_bpm(self):
        estado, texto = describe_phase(self._r(gap=0.01))
        assert estado == "clash" and "1.28 BPM" in texto and "más rápido" in texto

    def test_and_slower(self):
        assert "más lento" in describe_phase(self._r(gap=-0.01))[1]

    def test_almost_the_same_tempo_is_a_warning(self):
        estado, texto = describe_phase(self._r(gap=0.001))
        assert estado == "warn" and "Casi igual" in texto

    def test_same_tempo_looks_at_the_phase(self):
        assert describe_phase(self._r(offset=PHASE_OK_MS - 1))[0] == "ok"


@pytest.fixture
def console(qapp):
    pantalla = ConsoleWorkspace(lambda: [ROW])
    pantalla.resize(1400, 860)
    pantalla.show()
    pantalla.activate()
    QApplication.processEvents()
    yield pantalla
    pantalla._timer.stop()
    pantalla.close()


def _loaded(suggestions=(), reliable=True):
    samples = _clicks()
    grid = BeatGrid(BPM, 0.0, 9.0 if reliable else 1.0)
    return LoadedTrack(ROW, samples, grid, "8A", build_waveform(samples.mean(axis=1)), suggestions)


def _load(console, index=0, suggestions=(), reliable=True):
    console._on_loaded(index, console._tokens[index], _loaded(suggestions, reliable))


def _mouse(widget, kind, x, button=Qt.LeftButton, buttons=Qt.LeftButton):
    pos = QPointF(x, 20)
    QApplication.sendEvent(widget, QMouseEvent(kind, pos, QPointF(widget.mapToGlobal(pos.toPoint())),
                                               button, buttons, Qt.NoModifier))


class TestWhatIsDrawnMatchesTheAudio:
    def test_the_waveform_does_not_drift_along_the_track(self):
        """Un golpe a los 2 minutos tiene que dibujarse a los 2 minutos."""
        y = np.zeros(SR * 180, dtype=np.float32)
        hit = 120.0
        y[int(hit * SR):int(hit * SR) + 400] = 0.9
        waveform = build_waveform(y)
        where = np.argmax(waveform.full > 0.5) / waveform.rate
        assert where == pytest.approx(hit, abs=0.006)

    def test_the_rate_is_the_exact_one(self):
        assert build_waveform(np.zeros(SR, dtype=np.float32)).rate == pytest.approx(SR / 220)

    def test_the_mark_does_not_cut_the_click_of_the_kick(self):
        """Bombo con clic: el agudo suena 15 ms antes de que suban los graves."""
        from services.beatgrid_service import estimate_grid
        period = 60.0 / 128.0
        y = np.zeros(SR * 60, dtype=np.float32)
        click = (0.5 * np.random.default_rng(2).normal(0, 1, int(0.006 * SR))).astype(np.float32)
        t = np.arange(int(0.12 * SR)) / SR
        body = (0.9 * np.sin(2 * np.pi * 55 * t) * np.exp(-t * 20)).astype(np.float32)
        for beat in range(int(58 / period)):
            i = int((0.2 + beat * period) * SR)
            y[i:i + click.size] += click
            j = i + int(0.015 * SR)
            y[j:j + body.size] += body
        grid = estimate_grid(y, SR, bpm_hint=128.0)
        error = ((grid.first_beat - 0.2 + period / 2) % period) - period / 2
        assert abs(error) < 0.008


class TestWaveByHand:
    def test_dragging_right_goes_back_in_the_track(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        _mouse(wave, QEvent.MouseButtonPress, 300)
        _mouse(wave, QEvent.MouseMove, 300 + PIXELS_PER_SECOND, Qt.NoButton)
        _mouse(wave, QEvent.MouseButtonRelease, 300 + PIXELS_PER_SECOND, Qt.LeftButton, Qt.NoButton)
        assert deck.seconds() == pytest.approx(9.0, abs=0.01)

    def test_dragging_left_goes_forward(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        _mouse(wave, QEvent.MouseButtonPress, 500)
        _mouse(wave, QEvent.MouseMove, 500 - PIXELS_PER_SECOND // 2, Qt.NoButton)
        _mouse(wave, QEvent.MouseButtonRelease, 500 - PIXELS_PER_SECOND // 2, Qt.LeftButton, Qt.NoButton)
        assert deck.seconds() == pytest.approx(10.5, abs=0.01)

    def test_a_click_brings_that_point_to_the_line(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        center = wave.width() // 2
        # 1,2 s adelante cae lejos de un golpe (0,1 s de distancia, más que el imán)
        x = center + 1.2 * PIXELS_PER_SECOND
        _mouse(wave, QEvent.MouseButtonPress, x)
        _mouse(wave, QEvent.MouseButtonRelease, x, Qt.LeftButton, Qt.NoButton)
        assert deck.seconds() == pytest.approx(11.2, abs=0.01)

    def test_a_click_near_a_kick_lands_on_it(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        x = wave.width() // 2 + 1.03 * PIXELS_PER_SECOND
        _mouse(wave, QEvent.MouseButtonPress, x)
        _mouse(wave, QEvent.MouseButtonRelease, x, Qt.LeftButton, Qt.NoButton)
        assert deck.seconds() == pytest.approx(11.0, abs=0.001)

    def test_with_an_unclear_pulse_the_click_is_exact(self, console):
        _load(console, reliable=False)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        x = wave.width() // 2 + 1.03 * PIXELS_PER_SECOND
        _mouse(wave, QEvent.MouseButtonPress, x)
        _mouse(wave, QEvent.MouseButtonRelease, x, Qt.LeftButton, Qt.NoButton)
        assert deck.seconds() == pytest.approx(11.03, abs=0.01)

    def test_the_wheel_is_the_fine_adjustment(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        pos = QPointF(50, 20)
        event = QWheelEvent(pos, QPointF(wave.mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(wave, event)
        assert deck.seconds() == pytest.approx(10.0 + WHEEL_STEP_SECONDS, abs=1e-4)

    def test_an_empty_wave_does_not_react(self, console):
        wave = console.wave_a
        _mouse(wave, QEvent.MouseButtonPress, 100)
        _mouse(wave, QEvent.MouseButtonRelease, 100, Qt.LeftButton, Qt.NoButton)
        assert console.engine.decks[0].position == 0.0

    def test_faster_tempo_shows_more_of_the_track(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        deck.rate = 1.1
        x = wave.width() // 2 + PIXELS_PER_SECOND
        assert wave.seconds_at(x) == pytest.approx(11.1, abs=0.01)


class TestFluidWhilePlaying:
    def test_a_click_while_playing_does_not_jump(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        x = wave.width() // 2 + 1.2 * PIXELS_PER_SECOND
        _mouse(wave, QEvent.MouseButtonPress, x)
        _mouse(wave, QEvent.MouseButtonRelease, x, Qt.LeftButton, Qt.NoButton)
        assert deck.seconds() == pytest.approx(10.0) and deck.bend == 0.0

    def test_the_wave_stays_under_the_hand_while_the_audio_catches_up(self, console):
        _load(console)
        wave, deck = console.wave_a, console.engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        _mouse(wave, QEvent.MouseButtonPress, 300)
        _mouse(wave, QEvent.MouseMove, 300 - 20, Qt.NoButton)   # 100 ms hacia adelante
        _mouse(wave, QEvent.MouseButtonRelease, 300 - 20, Qt.LeftButton, Qt.NoButton)
        assert deck.target_seconds() == pytest.approx(10.1, abs=0.001)
        assert wave.seconds_at(wave.width() // 2) == pytest.approx(10.1, abs=0.001)

    def test_the_audio_catches_up_fast_and_does_not_keep_going(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        engine.shift(0, SR * 0.1)
        _run(engine, 0.15)
        assert deck.bend == 0.0
        before = deck.position
        _run(engine, 1.0)
        assert deck.position - before == pytest.approx(SR, abs=HOP * 1.1)

    def test_backwards_it_catches_up_as_fast(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        engine.shift(0, -SR * 0.1)
        _run(engine, 0.15)
        assert deck.bend == 0.0

    def test_a_fast_long_drag_jumps_instead_of_lagging_behind(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.seek(SR * 10.0)
        deck.playing = True
        for _ in range(30):
            engine.shift(0, SR * 0.01)
        assert deck.target_seconds() == pytest.approx(10.3, abs=0.001)
        assert abs(deck.bend) < SR * 0.25

    def test_ctrl_wheel_zooms_both_waves(self, console):
        _load(console)
        pos = QPointF(50, 20)
        event = QWheelEvent(pos, QPointF(console.wave_a.mapToGlobal(pos.toPoint())), QPoint(0, 0),
                            QPoint(0, 120), Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False)
        before = console.engine.decks[0].position
        QApplication.sendEvent(console.wave_a, event)
        assert console.wave_a.zoom == console.wave_b.zoom == 1.5
        assert console.engine.decks[0].position == before

    def test_zoom_has_limits(self, console):
        for _ in range(20):
            console.change_zoom(1)
        assert console.wave_a.zoom == 4.0
        for _ in range(20):
            console.change_zoom(-1)
        assert console.wave_a.zoom == 0.5


class TestFineTempo:
    def test_the_buttons_move_a_twentieth_of_a_bpm(self, console):
        _load(console)
        deck = console.engine.decks[0]
        console.panel_a.btn_tempo_up.click()
        assert deck.effective_bpm == pytest.approx(BPM + FINE_BPM_STEP)
        console.panel_a.btn_tempo_down.click()
        console.panel_a.btn_tempo_down.click()
        assert deck.effective_bpm == pytest.approx(BPM - FINE_BPM_STEP)

    def test_they_stay_after_the_screen_refreshes(self, console):
        _load(console)
        deck = console.engine.decks[0]
        console.panel_a.btn_tempo_up.click()
        console.panel_a.refresh()
        console.panel_a.refresh()
        assert deck.effective_bpm == pytest.approx(BPM + FINE_BPM_STEP)

    def test_the_display_shows_hundredths(self, console):
        _load(console)
        console.panel_a.btn_tempo_up.click()
        assert console.panel_a.bpm.text() == "120.05"

    def test_both_on_one_button(self, console):
        _load(console, 0)
        _load(console, 1)
        console.toggle_both()
        a, b = console.engine.decks
        assert a.playing and b.playing
        console._tick()
        assert console.btn_both.text() == "Parar los dos"
        console.toggle_both()
        assert not a.playing and not b.playing

    def test_with_one_deck_it_plays_that_one(self, console):
        _load(console, 0)
        console.toggle_both()
        assert console.engine.decks[0].playing


class TestOfferingCues:
    SUGGESTIONS = TestApplyingAutomaticCues.SUGGESTIONS

    def test_a_track_without_cues_offers_both_ways(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        tip = console.panel_a.cue_tip
        assert not tip.isHidden()
        assert "href='auto'" in tip.text() and "href='guide'" in tip.text()

    def test_the_button_marks_them(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        panel = console.panel_a
        panel.btn_auto.click()
        assert panel.cues.hot(SLOT_DROP).label == LABEL_DROP
        assert panel.btn_auto.text() == "Quitar automáticos"
        assert "Marqué 4 cues" in panel.cue_tip.text()

    def test_it_says_what_it_left_alone(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        panel = console.panel_a
        panel.cues.set_hot(SLOT_DROP, 33.0)
        panel.btn_auto.click()
        assert panel.cues.hot(SLOT_DROP).position == 33.0
        assert "1 ya estaban ocupados" in panel.cue_tip.text()

    def test_the_same_button_takes_them_away(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        panel = console.panel_a
        panel.btn_auto.click()
        panel.btn_auto.click()
        assert panel.cues.all() == [] and panel.btn_auto.text() == "Cues automáticos"
        assert "no tiene cues" in panel.cue_tip.text()

    def test_stopped_it_goes_to_the_entry(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        console.panel_a.btn_auto.click()
        assert console.engine.decks[0].seconds() == pytest.approx(10.0)

    def test_playing_it_does_not_move(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        deck = console.engine.decks[0]
        deck.seek(SR * 30.0)
        deck.playing = True
        console.panel_a.btn_auto.click()
        assert deck.seconds() == pytest.approx(30.0)

    def test_without_a_structure_it_says_so(self, console):
        _load(console, suggestions=())
        console.panel_a.btn_auto.click()
        assert "No pude leer" in console.panel_a.cue_tip.text()
        assert console.panel_a.cues.all() == []

    def test_marking_by_hand_clears_the_offer(self, console):
        _load(console)
        panel = console.panel_a
        panel._on_pad(0)
        assert panel.cue_tip.isHidden()

    def test_a_named_pad_explains_itself(self, console):
        _load(console, suggestions=self.SUGGESTIONS)
        panel = console.panel_a
        panel.btn_auto.click()
        assert LABEL_PURPOSE[LABEL_DROP] in panel.pads[SLOT_DROP].toolTip()


class TestGuide:
    def test_it_has_the_four_chapters(self):
        assert set(PAGES) == {MATCHING, MEMORY_GUIDE, HOT_GUIDE, AUTO_GUIDE}

    @pytest.mark.parametrize("page", list(PAGES))
    def test_each_chapter_opens(self, qapp, page):
        dialogo = ConsoleGuideDialog(page)
        assert dialogo.menu.currentItem().text() == page
        assert dialogo.stack.currentIndex() == list(PAGES).index(page)

    def test_it_talks_with_the_names_of_the_buttons(self, console):
        textos = " ".join(PAGES.values())
        for boton in (console.btn_both, console.panel_a.btn_memory, console.btn_sync,
                      console.panel_a.btn_memory_previous, console.panel_a.btn_memory_next):
            assert boton.text() in textos

    def test_the_button_opens_it(self, console, monkeypatch):
        abiertas = []
        monkeypatch.setattr(ConsoleGuideDialog, "exec", lambda self: abiertas.append(self.menu.currentItem().text()))
        console.btn_guide.click()
        console.panel_a._on_tip_link("guide")
        console.panel_a._on_tip_link("guide-auto")
        assert abiertas == [MATCHING, HOT_GUIDE, AUTO_GUIDE]
