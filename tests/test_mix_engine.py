"""El motor de la consola, medido sobre señales sintéticas: no hay oído en los tests,
pero si los golpes caen juntos, se ve en la señal."""

import numpy as np
import pytest

from services.beatgrid_service import BeatGrid, estimate_grid
from services.mix_engine import (
    Deck, HOP, MODE_CUT, MODE_RAMP, MixEngine, SAMPLE_RATE, fold_factor,
)
from services.stream_analysis_service import SAMPLE_RATE as STREAM_RATE, StreamAnalysisService
from services.transition_advisor import advise, semitones_for, shifted_camelot

SR = SAMPLE_RATE


def _clicks(bpm, seconds=60.0, first=0.1, freq=70.0, offbeat=True):
    """Un bombo en cada beat y un hi-hat a contratiempo, como un tema de verdad."""
    n = int(seconds * SR)
    t = np.arange(int(0.12 * SR)) / SR
    kick = np.sin(2 * np.pi * freq * t) * np.exp(-t * 30)
    hat = np.random.default_rng(1).normal(0, 0.25, int(0.03 * SR)) * np.exp(-np.arange(int(0.03 * SR)) / 300)
    y = np.zeros(n, dtype=np.float32)
    period = 60.0 / bpm
    beat = first
    while beat < seconds - 0.2:
        i = int(beat * SR)
        y[i:i + kick.size] += kick.astype(np.float32)[:n - i]
        if offbeat:
            j = int((beat + period / 2) * SR)
            if j + hat.size < n:
                y[j:j + hat.size] += hat.astype(np.float32)
        beat += period
    return y


def _stereo(y):
    return np.stack((y, y), axis=1).astype(np.float32)


def _deck_source(bpm, seconds=60.0, first=0.1):
    return _stereo(_clicks(bpm, seconds, first)), BeatGrid(bpm, first, 9.0)


def _engine(bpm_a=128.0, bpm_b=128.0, seconds=90.0, first_a=0.1, first_b=0.1):
    engine = MixEngine()
    engine.decks[0].load(*_deck_source(bpm_a, seconds, first_a))
    engine.decks[1].load(*_deck_source(bpm_b, seconds, first_b))
    return engine


def _peak_freq(block, sr=SR):
    spectrum = np.abs(np.fft.rfft(block * np.hanning(block.size)))
    return np.argmax(spectrum) * sr / block.size


def _run(engine, seconds):
    frames = int(seconds * SR)
    return np.concatenate([engine.render(HOP) for _ in range(frames // HOP)])


def _advance_until(engine, condition, limit_seconds=300):
    for _ in range(int(limit_seconds * SR / HOP)):
        if condition():
            return True
        engine.render(HOP)
    return False


class TestBeatGrid:
    @pytest.mark.parametrize("bpm, first", [(128.0, 0.1), (174.0, 0.25), (93.5, 0.05), (140.37, 0.2)])
    def test_it_finds_tempo_and_where_the_kick_falls(self, bpm, first):
        y = _clicks(bpm, 60.0, first)
        grid = estimate_grid(y, SR, bpm_hint=round(bpm, 1))
        assert abs(grid.bpm - bpm) < 0.02
        # Módulo un beat, y en milisegundos.
        diff = ((grid.first_beat - first + grid.period / 2) % grid.period) - grid.period / 2
        assert abs(diff) < 0.006
        assert grid.is_reliable

    def test_the_offbeat_hat_does_not_become_the_beat(self):
        grid = estimate_grid(_clicks(128.0, 60.0, 0.1), SR, bpm_hint=128.0)
        diff = ((grid.first_beat - 0.1 + grid.period / 2) % grid.period) - grid.period / 2
        assert abs(diff) < grid.period / 8

    def test_without_a_pulse_it_says_so(self):
        noise = np.random.default_rng(3).normal(0, 0.1, SR * 30).astype(np.float32)
        assert not estimate_grid(noise, SR, bpm_hint=120.0).is_reliable

    def test_it_snaps_to_the_nearest_beat(self):
        grid = BeatGrid(120.0, 0.25)
        assert grid.snap(1.3) == pytest.approx(1.25)
        assert grid.snap(0.0) == pytest.approx(0.25)


class TestTempoAndPitch:
    def _tone(self, freq=440.0, seconds=20.0):
        t = np.arange(int(seconds * SR)) / SR
        return _stereo((0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32))

    def _played(self, rate, keylock):
        engine = MixEngine()
        deck = engine.decks[0]
        deck.load(self._tone(), None)
        deck.position, deck.rate, deck.keylock, deck.playing = 0.0, rate, keylock, True
        return engine, _run(engine, 5.0)[int(SR):, 0]

    def test_with_keylock_tempo_changes_and_pitch_does_not(self):
        engine, audio = self._played(1.12, True)
        assert _peak_freq(audio) == pytest.approx(440.0, abs=3.0)
        assert engine.decks[0].position / SR == pytest.approx(1.12 * 5.0, abs=0.05)

    def test_without_keylock_the_pitch_rises_like_a_record(self):
        _, audio = self._played(1.12, False)
        assert _peak_freq(audio) == pytest.approx(440.0 * 1.12, abs=3.0)

    def test_at_native_tempo_keylock_does_not_touch_the_audio(self):
        source = self._tone()
        engine = MixEngine()
        deck = engine.decks[0]
        deck.load(source, None)
        deck.trim, deck.position, deck.playing = 1.0, 0.0, True
        out = _run(engine, 2.0)
        ganancia = 0.8
        desde = int(SR * 0.2)
        assert np.max(np.abs(out[desde:SR, 0] - source[desde:SR, 0] * ganancia)) < 1e-3

    def test_slowing_down_works_too(self):
        engine, audio = self._played(0.88, True)
        assert _peak_freq(audio) == pytest.approx(440.0, abs=3.0)
        assert engine.decks[0].position / SR == pytest.approx(0.88 * 5.0, abs=0.05)

    def test_it_does_not_drift_over_a_long_play(self):
        """Lo que se corre para empalmar no se acumula: si no, dos decks se separan."""
        engine = MixEngine()
        deck = engine.decks[0]
        deck.load(*_deck_source(128.0, 200.0))
        deck.position, deck.rate, deck.playing = 0.0, 1.07, True
        _run(engine, 120.0)
        assert deck.position / SR == pytest.approx(1.07 * 120.0, abs=0.03)


class TestMixing:
    def test_equal_power_in_the_middle(self):
        engine = _engine()
        for deck in engine.decks:
            deck.playing = True
        engine.crossfader = 0.5
        _run(engine, 0.2)
        assert engine.decks[0]._gain == pytest.approx(0.7071, abs=0.01)
        assert engine.decks[1]._gain == pytest.approx(0.7071, abs=0.01)

    def test_the_fader_cuts_the_other_deck(self):
        engine = _engine()
        engine.decks[1].playing = True
        engine.crossfader = 0.0
        audio = _run(engine, 1.0)
        assert np.max(np.abs(audio[int(SR * 0.2):])) < 1e-4

    def test_it_never_goes_over_full_scale(self):
        engine = _engine()
        for deck in engine.decks:
            deck.trim, deck.playing = 2.0, True
        engine.crossfader = 0.5
        assert np.max(np.abs(_run(engine, 3.0))) <= 1.0

    def test_cutting_the_bass_removes_the_kick_and_leaves_the_rest(self):
        t = np.arange(SR * 10) / SR
        lows = _stereo((0.3 * np.sin(2 * np.pi * 60 * t)).astype(np.float32))
        highs = _stereo((0.3 * np.sin(2 * np.pi * 2000 * t)).astype(np.float32))

        def nivel(source, bass_on):
            engine = MixEngine()
            deck = engine.decks[0]
            deck.load(source, None)
            deck.position, deck.bass_on, deck.playing = 0.0, bass_on, True
            audio = _run(engine, 2.0)[SR:]
            return np.sqrt(np.mean(audio ** 2))

        assert nivel(lows, False) < nivel(lows, True) * 0.15
        assert nivel(highs, False) == pytest.approx(nivel(highs, True), rel=0.05)

    def test_a_seek_does_not_click_more_than_the_music(self):
        engine = _engine()
        deck = engine.decks[0]
        deck.playing = True
        _run(engine, 0.5)
        deck.seek(deck.position + SR * 7.3)
        audio = _run(engine, 0.5)
        assert np.max(np.abs(audio)) <= 1.0


class TestSync:
    def test_sync_matches_tempo_and_lines_up_the_beats(self):
        engine = _engine(128.0, 133.0, first_b=0.37)
        a, b = engine.decks
        a.playing = b.playing = True
        a.seek(SR * 5.0)
        b.seek(SR * 11.3)
        assert engine.sync(follower=1)
        assert b.effective_bpm == pytest.approx(128.0)
        _run(engine, 30.0)
        reading = engine.phase()
        assert abs(reading.offset_ms) < 2.0
        assert abs(reading.tempo_gap) < 1e-6

    def test_out_of_sync_decks_show_up_on_the_meter(self):
        engine = _engine(128.0, 128.0)
        a, b = engine.decks
        a.playing = b.playing = True
        a.seek(SR * 10.0)
        b.seek(SR * 10.0 + SR * 0.05)
        assert engine.phase().offset_ms == pytest.approx(50.0, abs=2.0)

    def test_a_different_tempo_drifts(self):
        engine = _engine(128.0, 131.0)
        a, b = engine.decks
        a.playing = b.playing = True
        assert engine.phase().tempo_gap == pytest.approx(3.0 / 128.0, abs=1e-3)

    def test_the_meter_only_reads_when_both_are_playing(self):
        engine = _engine()
        engine.decks[0].playing = True
        assert engine.phase() is None

    def test_changing_tempo_while_synced_moves_both(self):
        engine = _engine(128.0, 133.0)
        engine.decks[0].playing = engine.decks[1].playing = True
        engine.sync(1)
        engine.set_tempo(0, 140.0)
        assert engine.decks[0].effective_bpm == pytest.approx(140.0)
        assert engine.decks[1].effective_bpm == pytest.approx(140.0)

    def test_half_time_tracks_lock_at_double(self):
        engine = _engine(150.0, 75.0)
        a, b = engine.decks
        a.playing = b.playing = True
        a.seek(SR * 10.0)
        b.seek(SR * 21.0)
        engine.sync(1)
        assert b.fold == 2.0 and b.rate == pytest.approx(1.0)
        _run(engine, 15.0)
        assert abs(engine.phase().offset_ms) < 3.0

    def test_a_nudge_moves_the_phase_but_is_not_a_tempo_difference(self):
        engine = _engine(128.0, 128.0)
        a, b = engine.decks
        a.playing = b.playing = True
        a.seek(SR * 10.0)
        b.seek(SR * 10.0)
        b.nudge = 0.04
        _run(engine, 1.0)
        reading = engine.phase()
        assert reading.tempo_gap == pytest.approx(0.0)
        assert reading.offset_ms == pytest.approx(40.0, abs=4.0)

    def test_it_needs_both_grids(self):
        engine = _engine()
        engine.decks[1].grid = None
        assert engine.sync(1) is False


def _beats_apart_during(engine, seconds):
    """Lee el medidor y las posiciones durante la transición."""
    lecturas = []
    for _ in range(int(seconds * SR / HOP)):
        engine.render(HOP)
        lectura = engine.phase()
        if lectura and engine.transition:
            lecturas.append(lectura.offset_ms)
    return lecturas


class TestRampTransitions:
    @pytest.mark.parametrize("bpm_a, bpm_b, desc", [
        (128.0, 140.0, "subir"), (140.0, 128.0, "bajar"), (150.0, 155.0, "poco"),
    ])
    def test_beats_stay_together_while_the_tempo_moves(self, bpm_a, bpm_b, desc):
        engine = _engine(bpm_a, bpm_b, seconds=120.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(SR * 20.0)
        assert engine.start_transition(0, beats=64.0, mode=MODE_RAMP)
        assert _advance_until(engine, lambda: engine.transition is not None, 10)

        assert b.playing
        assert engine.master_bpm == pytest.approx(bpm_a, rel=1e-2)
        lecturas = _beats_apart_during(engine, 20.0)
        assert lecturas and max(abs(x) for x in lecturas) < 5.0

    def test_the_tempo_arrives_at_the_incoming_track_and_it_is_left_alone(self):
        engine = _engine(128.0, 140.0, seconds=120.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(SR * 10.0)
        engine.start_transition(0, beats=32.0)
        _advance_until(engine, lambda: engine.transition is not None, 10)
        _advance_until(engine, lambda: engine.transition is None, 60)

        assert not a.playing and b.playing
        assert b.rate == pytest.approx(1.0) and b.effective_bpm == pytest.approx(140.0)
        assert engine.crossfader == 1.0
        assert a.bass_on and b.bass_on

    def test_it_takes_about_as_long_as_it_says(self):
        engine = _engine(120.0, 120.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(SR * 10.0)
        engine.start_transition(0, beats=32.0)
        _advance_until(engine, lambda: engine.transition is not None, 10)
        before = engine.frames_rendered
        _advance_until(engine, lambda: engine.transition is None, 60)
        assert (engine.frames_rendered - before) / SR == pytest.approx(32 * 0.5, abs=0.1)

    def test_the_bass_is_swapped_halfway(self):
        engine = _engine(128.0, 132.0, seconds=120.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(SR * 10.0)
        engine.start_transition(0, beats=32.0)
        _advance_until(engine, lambda: engine.transition is not None, 10)
        engine.render(HOP)
        assert a.bass_on and not b.bass_on
        _advance_until(engine, lambda: engine.transition_progress() >= 0.55, 30)
        assert not a.bass_on and b.bass_on

    def test_the_crossfader_goes_the_right_way(self):
        engine = _engine(128.0, 132.0, seconds=120.0)
        a, b = engine.decks
        b.playing = True
        b.seek(SR * 3.0)
        a.seek(SR * 10.0)
        engine.crossfader = 1.0
        engine.start_transition(1, beats=16.0)
        _advance_until(engine, lambda: engine.transition is not None, 10)
        _advance_until(engine, lambda: engine.transition is None, 30)
        assert engine.crossfader == 0.0 and a.playing and not b.playing

    def test_it_enters_on_a_beat_of_four(self):
        engine = _engine(128.0, 128.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(b.grid.time_of(8) * SR)
        engine.start_transition(0, beats=16.0, quantize=4.0)
        left = engine.armed_beats_left()
        assert 0 < left <= 4.0
        _advance_until(engine, lambda: engine.transition is not None, 10)
        assert a.beat_position() / 4.0 == pytest.approx(round(a.beat_position() / 4.0), abs=0.05)
        assert abs(engine.phase().offset_ms) < 3.0

    def test_it_can_be_cancelled_before_entering(self):
        engine = _engine()
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        engine.start_transition(0, beats=16.0)
        engine.cancel_transition()
        _run(engine, 5.0)
        assert not b.playing and engine.transition is None

    def test_it_needs_the_outgoing_track_to_be_playing(self):
        engine = _engine()
        assert engine.start_transition(0, beats=16.0) is False

    def test_a_half_time_track_ramps_in_phase(self):
        engine = _engine(150.0, 80.0, seconds=120.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(SR * 10.0)
        engine.start_transition(0, beats=64.0)
        _advance_until(engine, lambda: engine.transition is not None, 10)
        assert b.fold == 2.0 and b.rate == pytest.approx(150.0 / 160.0, rel=1e-2)
        lecturas = _beats_apart_during(engine, 15.0)
        assert max(abs(x) for x in lecturas) < 5.0
        _advance_until(engine, lambda: engine.transition is None, 60)
        assert b.rate == pytest.approx(1.0) and b.effective_bpm == pytest.approx(80.0)

    def _kicks_per_beat(self, synced):
        """Cuenta golpes en el audio que sale, sin mirar el medidor."""
        engine = MixEngine()
        for deck, first in zip(engine.decks, (0.1, 0.33)):
            source = _stereo(_clicks(128.0, 60.0, first, offbeat=False))
            deck.load(source, BeatGrid(128.0, first, 9.0))
            deck.trim = 1.0
            deck.playing = True
        engine.decks[0].seek(SR * 5.03)
        engine.decks[1].seek(SR * 12.9)
        engine.crossfader = 0.5
        if synced:
            engine.sync(1)
        audio = np.abs(_run(engine, 8.0)[:, 0])
        umbral = np.max(audio) * 0.15
        arriba = np.flatnonzero((audio[1:] > umbral) & (audio[:-1] <= umbral))
        golpes = arriba[np.insert(np.diff(arriba) > SR * 0.03, 0, True)]
        return golpes.size / (8.0 * 128.0 / 60.0)

    def test_the_kicks_really_land_together_in_the_audio(self):
        """No confía en el medidor: mide el audio que sale."""
        assert self._kicks_per_beat(synced=True) == pytest.approx(1.0, abs=0.15)

    def test_without_sync_they_step_on_each_other(self):
        """El control: la misma medida da el doble cuando zapatean."""
        assert self._kicks_per_beat(synced=False) == pytest.approx(2.0, abs=0.2)


class TestCutTransitions:
    def test_it_does_not_touch_either_tempo(self):
        engine = _engine(128.0, 170.0, seconds=120.0)
        a, b = engine.decks
        a.playing = True
        a.seek(SR * 3.0)
        b.seek(SR * 10.0)
        engine.start_transition(0, beats=4.0, mode=MODE_CUT)
        assert engine.mix_direction() == (0, 1)
        _advance_until(engine, lambda: engine.transition is not None, 10)
        assert engine.mix_direction() == (0, 1)
        assert a.rate == pytest.approx(1.0) and b.rate == pytest.approx(1.0)
        _advance_until(engine, lambda: engine.transition is None, 30)
        assert not a.playing and b.playing and b.effective_bpm == pytest.approx(170.0)


class TestFold:
    @pytest.mark.parametrize("bpm, target, esperado", [
        (75, 150, 2.0), (150, 75, 0.5), (128, 132, 1.0), (174, 87, 0.5), (140, 100, 1.0),
    ])
    def test_it_picks_the_closest(self, bpm, target, esperado):
        assert fold_factor(bpm, target) == esperado


class TestAdvice:
    @pytest.mark.parametrize("a, b, direccion, modo, compases", [
        (128, 130, "up", MODE_RAMP, 8),
        (130, 128, "down", MODE_RAMP, 8),
        (128, 136, "up", MODE_RAMP, 16),
        (140, 128, "down", MODE_RAMP, 32),
        (128, 128, "same", MODE_RAMP, 8),
        (128, 160, "up", MODE_CUT, 1),
    ])
    def test_the_recommendation_follows_the_jump(self, a, b, direccion, modo, compases):
        consejo = advise(a, b, "8A", "8A")
        assert (consejo.direction, consejo.mode, consejo.bars) == (direccion, modo, compases)

    def test_half_time_is_not_treated_as_a_huge_jump(self):
        consejo = advise(150, 76, "8A", "8A")
        assert consejo.uses_half_time and consejo.mode == MODE_RAMP
        assert "doble" in consejo.tempo_text

    def test_it_says_which_way(self):
        assert advise(128, 140, None, None).tempo_text.startswith("Subís de 128.0 a 140.0")
        assert advise(140, 128, None, None).tempo_text.startswith("Bajás de 140.0 a 128.0")

    def test_keys_that_clash_are_flagged(self):
        assert advise(128, 128, "8A", "3B").key_clash
        assert not advise(128, 128, "8A", "9A").key_clash

    def test_an_unknown_key_is_not_a_clash(self):
        assert not advise(128, 128, "—", "8A").key_clash

    @pytest.mark.parametrize("code, semis, esperado", [
        ("8A", 1, "3A"), ("8A", -1, "1A"), ("8B", 0, "8B"), ("12A", 1, "7A"), ("—", 1, None), (None, 1, None),
    ])
    def test_the_key_of_a_sped_up_track(self, code, semis, esperado):
        assert shifted_camelot(code, semis) == esperado

    def test_six_percent_is_about_a_semitone(self):
        assert semitones_for(1.0595) == pytest.approx(1.0, abs=0.01)


class TestStreamAnalysis:
    def _service(self, audio, pedidos=None):
        def decode(stream, start, duration):
            if pedidos is not None:
                pedidos.append((stream, start))
            return audio(start)
        return StreamAnalysisService(resolve=lambda url: f"stream:{url}", decode=decode)

    def test_it_reads_a_piece_of_the_body_of_the_track(self):
        pedidos = []
        y = _clicks(128.0, 45.0)[:: SR // STREAM_RATE]
        resultado = self._service(lambda s: y, pedidos).analyze("https://x/1")
        assert pedidos == [("stream:https://x/1", 30.0)]
        assert resultado.bpm == pytest.approx(128.0, abs=1.5)
        assert resultado.key_camelot

    def test_a_short_track_is_read_from_the_start(self):
        pedidos = []
        y = _clicks(128.0, 40.0)[:: SR // STREAM_RATE]
        service = self._service(lambda s: y if s == 0.0 else y[:STREAM_RATE], pedidos)
        service.analyze("https://x/1")
        assert [p[1] for p in pedidos] == [30.0, 0.0]

    def test_a_very_short_one_is_an_error(self):
        y = np.zeros(STREAM_RATE, dtype=np.float32)
        with pytest.raises(ValueError):
            self._service(lambda s: y).analyze("https://x/1")

    def test_the_same_track_is_not_analyzed_twice(self):
        pedidos = []
        y = _clicks(128.0, 45.0)[:: SR // STREAM_RATE]
        service = self._service(lambda s: y, pedidos)
        service.analyze("https://x/1")
        service.analyze("https://x/1")
        assert len(pedidos) == 1 and service.cached("https://x/1")

    def test_a_failure_is_not_remembered(self):
        def decode(stream, start, duration):
            raise RuntimeError("sin red")
        service = StreamAnalysisService(resolve=lambda u: u, decode=decode)
        with pytest.raises(RuntimeError):
            service.analyze("https://x/1")
        assert service.cached("https://x/1") is None
