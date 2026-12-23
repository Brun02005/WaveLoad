"""Identificar un set escuchándolo, sin red ni Shazam: todo se inyecta."""

import io
import wave

import numpy as np

from services.set_recognition_service import (
    FIRST_SAMPLE, SAMPLE_RATE, Heard, SetRecognitionService, merge, offsets, to_wav,
)

# Qué suena en cada minuto del set falso.
PLAYING = {30: ("Bicep", "Glue"), 90: ("Bicep", "Glue"), 150: ("", ""), 210: ("Caribou", "Sun"),
           270: ("Bicep", "Glue"), 330: ("Caribou", "Sun"), 390: ("Four Tet", "Baby")}


def _service(playing=PLAYING, audio_until=None):
    def decode(_stream, start, _duration):
        if audio_until is not None and start >= audio_until:
            return np.zeros(0, dtype=np.float32)
        # El minuto va escrito en la primera muestra, para que el falso Shazam lo lea.
        samples = np.zeros(int(SAMPLE_RATE * 12), dtype=np.float32)
        samples[0] = start / 1000.0
        return samples

    def recognize(wav):
        with wave.open(io.BytesIO(wav)) as data:
            first = np.frombuffer(data.readframes(1), dtype="<i2")[0]
        return playing.get(round(first / 32767 * 1000), ("", ""))

    return SetRecognitionService(lambda url: "stream", decode, recognize, parallel=2)


class TestWhereItListens:
    def test_one_sample_a_minute_from_the_first_half_minute(self):
        assert offsets(300) == [30, 90, 150, 210, 270]

    def test_a_very_short_audio_is_still_heard_once(self):
        assert offsets(20) == [FIRST_SAMPLE]


class TestMerging:
    def test_the_same_track_in_a_row_counts_once_and_gaps_are_skipped(self):
        heard = [Heard(30, "A", "Uno"), Heard(90, "a", "uno"), Heard(150), Heard(210, "B", "Dos")]
        assert [(e.artist, e.title, e.start) for e in merge(heard)] == [("A", "Uno", 30), ("B", "Dos", 210)]

    def test_a_long_blend_does_not_repeat_tracks(self):
        heard = [Heard(30, "A", "Uno"), Heard(90, "B", "Dos"), Heard(150, "A", "Uno"), Heard(210, "B", "Dos")]
        assert [e.title for e in merge(heard)] == ["Uno", "Dos"]

    def test_order_comes_from_the_time_not_from_arrival(self):
        heard = [Heard(210, "B", "Dos"), Heard(30, "A", "Uno")]
        assert [e.position for e in merge(heard)] == [1, 2]
        assert [e.title for e in merge(heard)] == ["Uno", "Dos"]


class TestIdentifying:
    def test_it_builds_the_tracklist_and_reports_progress(self):
        progress = []
        entries = _service().identify("u", 420, lambda d, t, e: progress.append((d, t, len(e))))
        assert [(e.artist, e.title, e.start) for e in entries] == [
            ("Bicep", "Glue", 30), ("Caribou", "Sun", 210), ("Four Tet", "Baby", 390),
        ]
        assert progress[-1][:2] == (7, 7)

    def test_cancelling_keeps_what_was_found(self):
        calls = []
        entries = _service().identify("u", 420, lambda d, t, e: calls.append(d),
                                      cancelled=lambda: len(calls) >= 2)
        assert 1 <= len(entries) <= 2

    def test_without_a_duration_it_stops_when_the_audio_ends(self):
        entries = _service(audio_until=300).identify("u", None)
        assert [e.title for e in entries] == ["Glue", "Sun"]

    def test_a_failing_sample_does_not_stop_the_rest(self):
        def recognize(_wav):
            raise ConnectionError("Shazam caído")
        service = SetRecognitionService(lambda url: "s", lambda *a: np.zeros(SAMPLE_RATE * 12, np.float32),
                                        recognize)
        assert service.identify("u", 200) == []

    def test_the_wav_is_what_shazam_expects(self):
        with wave.open(io.BytesIO(to_wav(np.zeros(SAMPLE_RATE, np.float32)))) as data:
            assert (data.getnchannels(), data.getframerate(), data.getsampwidth()) == (1, SAMPLE_RATE, 2)
