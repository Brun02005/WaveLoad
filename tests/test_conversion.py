"""Conversor: avisa lo que gana o pierde, y nunca deja la pista sin archivo."""

import shutil
import subprocess
import uuid

import numpy as np
import pytest
import soundfile as sf

from core.audio_formats import AIFF, FLAC, MP3, WAV
from domain.track import AssetType, Track, TrackAsset
from infrastructure.database import DatabaseManager
from services.conversion_service import (
    LOSES, LOSSLESS, NO_GAIN, SAME, ConversionService, explain, ffmpeg_convert, plan_conversion,
    verdict_for,
)
from storage.sqlite_track_repository import SqliteTrackRepository


@pytest.mark.parametrize("source, target, esperado", [
    ("a.mp3", AIFF, NO_GAIN), ("a.mp3", WAV, NO_GAIN), ("a.wav", FLAC, LOSSLESS),
    ("a.flac", AIFF, LOSSLESS), ("a.aiff", MP3, LOSES), ("a.mp3", MP3, SAME), ("a.aif", AIFF, SAME),
    ("a.m4a", MP3, LOSES),
])
def test_it_knows_what_a_conversion_is_worth(tmp_path, source, target, esperado):
    from pathlib import Path
    assert verdict_for(Path(source), target) == esperado


@pytest.fixture
def repo(tmp_path):
    return SqliteTrackRepository(db=DatabaseManager(tmp_path / "library.db"))


def _track(repo, folder, name="Tema", suffix=".mp3", duration=200):
    track_id = uuid.uuid4()
    path = folder / f"{name}{suffix}"
    path.write_bytes(b"viejo")
    repo.save(Track(id=track_id, title=name, duration=duration, assets=[TrackAsset(
        id=uuid.uuid4(), track_id=track_id, asset_type=AssetType.AUDIO_MP3, file_path=path)]))
    return repo.get_by_id(track_id)


class Harness:
    def __init__(self, repo):
        self.trashed = []
        self.fail = None
        self.service = ConversionService(repo, self.trash, self.convert)

    def convert(self, source, dest, target, bitrate):
        if self.fail:
            raise RuntimeError(self.fail)
        dest.write_bytes(b"nuevo")

    def trash(self, path):
        self.trashed.append(path.name)
        path.unlink()


class TestExplaining:
    def test_mp3_to_aiff_says_it_does_not_gain(self, repo, tmp_path):
        text = explain(plan_conversion([_track(repo, tmp_path)], "aiff"))
        assert "van a sonar igual y ocupar más" in text and "MB" in text

    def test_lossless_to_mp3_warns(self, repo, tmp_path):
        text = explain(plan_conversion([_track(repo, tmp_path, suffix=".wav")], "mp3"))
        assert "perder" in text

    def test_nothing_to_do(self, repo, tmp_path):
        assert "Ya están" in explain(plan_conversion([_track(repo, tmp_path)], "mp3"))

    def test_the_size_estimate(self, repo, tmp_path):
        plan = plan_conversion([_track(repo, tmp_path, duration=100)], "wav")[0]
        assert plan.estimated_bytes == 17_640_000


class TestReplacing:
    def test_the_track_points_to_the_new_file_and_the_old_goes_to_the_bin(self, repo, tmp_path):
        h = Harness(repo)
        track = _track(repo, tmp_path)
        result = h.service.convert(track, "aiff", replace=True)
        asset = repo.get_by_id(track.id).assets[0]
        assert not result.error and asset.file_path.name == "Tema.aiff"
        assert asset.asset_type is AssetType.AUDIO_AIFF and h.trashed == ["Tema.mp3"]
        assert sorted(p.name for p in tmp_path.iterdir() if p.suffix != ".db" and "library" not in p.name) == ["Tema.aiff"]

    def test_a_failed_conversion_leaves_everything(self, repo, tmp_path):
        h = Harness(repo)
        h.fail = "FFmpeg explotó"
        track = _track(repo, tmp_path)
        assert h.service.convert(track, "aiff", replace=True).error
        assert (tmp_path / "Tema.mp3").read_bytes() == b"viejo" and h.trashed == []
        assert not list(tmp_path.glob("*.wl-nuevo.*"))

    def test_a_file_in_the_way_is_not_overwritten(self, repo, tmp_path):
        h = Harness(repo)
        track = _track(repo, tmp_path)
        (tmp_path / "Tema.aiff").write_bytes(b"otro")
        assert "Ya existe" in h.service.convert(track, "aiff", replace=True).error
        assert (tmp_path / "Tema.aiff").read_bytes() == b"otro"


class TestCopying:
    def test_the_copy_sits_next_to_it_and_the_library_does_not_change(self, repo, tmp_path):
        h = Harness(repo)
        track = _track(repo, tmp_path)
        result = h.service.convert(track, "flac", replace=False)
        assert result.new_path.endswith("Tema.flac") and h.trashed == []
        assert repo.get_by_id(track.id).assets[0].file_path.name == "Tema.mp3"

    def test_a_second_copy_gets_another_name(self, repo, tmp_path):
        h = Harness(repo)
        track = _track(repo, tmp_path)
        h.service.convert(track, "flac", replace=False)
        assert h.service.convert(track, "flac", replace=False).new_path.endswith("Tema (2).flac")


class TestBatch:
    def test_same_format_is_skipped_with_a_reason(self, repo, tmp_path):
        h = Harness(repo)
        assert "Ya está" in h.service.convert(_track(repo, tmp_path), "mp3", replace=True).error

    def test_cancelling_stops(self, repo, tmp_path):
        import threading
        h = Harness(repo)
        a, b = _track(repo, tmp_path, "A"), _track(repo, tmp_path, "B")
        stop = threading.Event()
        results = h.service.convert_many([a, b], "aiff", False, on_done=lambda r: stop.set(), cancelled=stop)
        assert len(results) == 1


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sin FFmpeg")
def test_a_real_conversion_keeps_the_audio(tmp_path):
    """Con FFmpeg de verdad: WAV a FLAC y de vuelta, mismo audio."""
    t = np.arange(44100 * 2) / 44100
    y = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    source = tmp_path / "tono.wav"
    sf.write(str(source), np.stack((y, y), axis=1), 44100, subtype="PCM_16")
    flac = tmp_path / "tono.flac"
    ffmpeg_convert(source, flac, FLAC)
    back, rate = sf.read(str(flac))
    assert rate == 44100 and np.max(np.abs(back[:, 0] - y)) < 1e-3
