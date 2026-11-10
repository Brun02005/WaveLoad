"""Calidad real del audio: la descarga, los formatos de salida y el detector."""

import shutil
import sqlite3
import subprocess
import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile

from core.audio_formats import (
    AIFF, FLAC, MP3, WAV, ffmpeg_output_args, get_output_format,
)
from core.utils import build_final_audio_path, build_final_mp3_path
from domain.models import DownloadItem
from domain.tags import DERIVED_NAMESPACES, Tag, TagSource
from domain.track import AssetType, Track, TrackAsset, audio_type_for
from infrastructure.database import DatabaseManager
from services.download_service import DownloadService
from services.quality_service import load_audio, measure_file, spectral_cutoff
from services.stream_resolver_service import StreamResolverService
from services.tagging_service import TaggingService, derived_tags, quality_level
from storage.sqlite_track_repository import SqliteTrackRepository
from storage.tag_repository import SqliteTagRepository
from workers.postprocess_worker import PostProcessWorker

SR = 44100
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="hace falta FFmpeg")


def _noise(cutoff_hz=None, seconds=8.0, gain=0.3):
    """Ruido blanco, con un corte brusco opcional: lo que deja un códec."""
    rng = np.random.default_rng(1)
    samples = rng.standard_normal(int(SR * seconds))
    if cutoff_hz:
        spectrum = np.fft.rfft(samples)
        spectrum[np.fft.rfftfreq(samples.size, 1 / SR) > cutoff_hz] = 0
        samples = np.fft.irfft(spectrum, samples.size)
    return gain * samples / np.abs(samples).max()


class TestSpectralCutoff:
    @pytest.mark.parametrize("corte", [15000, 16000, 18000])
    def test_finds_the_cut_of_a_lossy_file(self, corte):
        assert spectral_cutoff(_noise(corte), SR) == pytest.approx(corte, abs=300)

    def test_full_band_audio_reaches_the_top(self):
        assert spectral_cutoff(_noise(), SR) > 21000

    def test_silence_cannot_be_measured(self):
        assert spectral_cutoff(np.zeros(SR * 4), SR) is None

    def test_a_too_short_clip_cannot_be_measured(self):
        assert spectral_cutoff(_noise()[:100], SR) is None

    def test_measures_a_real_file_shorter_than_the_segments(self, tmp_path):
        # Los tramos empiezan en 30 s: un tema corto cae al tramo del principio.
        wav = tmp_path / "corto.wav"
        soundfile.write(wav, _noise(16000), SR)
        assert measure_file(wav) == pytest.approx(16000, abs=300)

    def test_the_best_segment_wins(self, tmp_path):
        # Un tramo tranquilo no condena al tema entero.
        tranquilo = _noise(12000, seconds=60)
        fuerte = _noise(20000, seconds=60)
        wav = tmp_path / "tema.wav"
        soundfile.write(wav, np.concatenate([tranquilo, fuerte]), SR)
        assert measure_file(wav) == pytest.approx(20000, abs=300)


class TestQualityLevel:
    @pytest.mark.parametrize("corte, nivel", [
        (20000.0, "high"), (19000.0, "high"),
        (18000.0, "medium"), (17000.0, "medium"),
        (16000.0, "low"), (11000.0, "low"),
        (None, None),
    ])
    def test_bands(self, corte, nivel):
        assert quality_level(corte) == nivel

    def test_is_a_derived_namespace(self):
        assert "quality" in DERIVED_NAMESPACES

    def test_becomes_a_derived_tag(self):
        assert Tag("quality", "low") in derived_tags(spectral_cutoff=15800.0)

    def test_no_measure_no_tag(self):
        assert not [t for t in derived_tags(bpm=126.0) if t.namespace == "quality"]


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(tmp_path / "library.db")


@pytest.fixture
def repo(db):
    return SqliteTrackRepository(db=db)


def _track(repo, tmp_path) -> Track:
    track_id = uuid.uuid4()
    path = tmp_path / f"{track_id}.mp3"
    repo.save(Track(id=track_id, title="Tema", assets=[
        TrackAsset(id=uuid.uuid4(), track_id=track_id, asset_type=AssetType.AUDIO_MP3, file_path=path)
    ]))
    return repo.get_by_id(track_id)


class TestPersistence:
    def test_old_databases_get_the_column(self, tmp_path):
        ruta = tmp_path / "vieja.db"
        DatabaseManager(ruta)
        conn = sqlite3.connect(ruta)
        conn.execute("ALTER TABLE track_analysis DROP COLUMN spectral_cutoff_hz")
        conn.commit()
        conn.close()
        DatabaseManager(ruta)  # la migración corre de nuevo, sin fallar
        DatabaseManager(ruta)  # y es idempotente
        conn = sqlite3.connect(ruta)
        columnas = {r[1] for r in conn.execute("PRAGMA table_info(track_analysis)")}
        conn.close()
        assert "spectral_cutoff_hz" in columnas

    def test_saving_quality_keeps_the_analysis(self, repo, tmp_path):
        track = _track(repo, tmp_path)
        repo.save_analysis(track.id, 126.0, "8A", 7)
        repo.save_quality(track.id, 15800.0)
        vuelta = repo.get_by_id(track.id)
        assert (vuelta.bpm, vuelta.key_camelot, vuelta.spectral_cutoff) == (126.0, "8A", 15800.0)

    def test_quality_can_arrive_before_the_analysis(self, repo, tmp_path):
        track = _track(repo, tmp_path)
        repo.save_quality(track.id, 20000.0)
        vuelta = repo.get_by_id(track.id)
        assert vuelta.spectral_cutoff == 20000.0 and vuelta.bpm is None

    def test_a_failed_measure_does_not_erase_the_previous_one(self, repo, tmp_path):
        track = _track(repo, tmp_path)
        repo.save_analysis(track.id, 126.0, "8A", 7, spectral_cutoff=20000.0)
        repo.save_analysis(track.id, 127.0, "8A", 7, spectral_cutoff=None)
        assert repo.get_by_id(track.id).spectral_cutoff == 20000.0

    def test_every_way_of_reading_a_track_brings_it(self, repo, tmp_path):
        track = _track(repo, tmp_path)
        repo.save_quality(track.id, 15800.0)
        assert repo.get_all()[0].spectral_cutoff == 15800.0
        assert repo.get_by_ids([str(track.id)])[0].spectral_cutoff == 15800.0

    def test_the_backfill_rebuilds_the_quality_tag(self, db, repo, tmp_path):
        track = _track(repo, tmp_path)
        repo.save_analysis(track.id, 126.0, "8A", 7, spectral_cutoff=15800.0)
        tags = SqliteTagRepository(db=db)
        TaggingService(tags).backfill_derived()
        claves = {a.tag.key for a in tags.tags_for_track(str(track.id), TagSource.DERIVED)}
        assert "quality:low" in claves


class TestOutputFormats:
    def test_mp3_uses_the_chosen_bitrate(self):
        assert ffmpeg_output_args(MP3, "192")[-2:] == ["-b:a", "192k"]

    def test_an_unknown_bitrate_falls_back_to_320(self):
        assert ffmpeg_output_args(MP3, "999")[-1] == "320k"

    def test_flac_is_16_bits(self):
        # Sin esto, desde Opus sale de 24 bits y pesa más que el AIFF.
        args = ffmpeg_output_args(FLAC)
        assert args[args.index("-sample_fmt") + 1] == "s16"

    def test_lossless_formats_have_no_bitrate(self):
        for formato in (AIFF, FLAC, WAV):
            assert "-b:a" not in ffmpeg_output_args(formato)

    def test_an_unknown_format_is_mp3(self):
        assert get_output_format("nada") is MP3
        assert get_output_format(None) is MP3

    @pytest.mark.parametrize("formato, extension", [
        ("mp3", ".mp3"), ("aiff", ".aiff"), ("flac", ".flac"), ("wav", ".wav"),
    ])
    def test_the_final_path_follows_the_format(self, formato, extension, tmp_path):
        assert build_final_audio_path(tmp_path, "Tema", formato).suffix == extension

    def test_the_old_helper_still_means_mp3(self, tmp_path):
        assert build_final_mp3_path(tmp_path, "Tema").suffix == ".mp3"

    def test_the_worker_asks_ffmpeg_for_the_format(self, tmp_path):
        item = DownloadItem(id="u", url="u", title="Tema", output_dir=tmp_path)
        worker = PostProcessWorker(item, str(tmp_path / "in.webm"), audio_format="aiff")
        cmd = worker._build_ffmpeg_cmd(tmp_path / "Tema.aiff")
        assert cmd[cmd.index("-c:a") + 1] == "pcm_s16be"
        assert "-vn" in cmd

    @pytest.mark.parametrize("nombre, tipo", [
        ("a.mp3", AssetType.AUDIO_MP3), ("a.WAV", AssetType.AUDIO_WAV),
        ("a.flac", AssetType.AUDIO_FLAC), ("a.aiff", AssetType.AUDIO_AIFF),
        ("a.aif", AssetType.AUDIO_AIFF), ("a.m4a", AssetType.AUDIO_M4A),
    ])
    def test_asset_type_by_extension(self, nombre, tipo):
        assert audio_type_for(nombre) is tipo


class _FakeYDL:
    """yt-dlp de mentira: registra las opciones y falla si se le pide."""

    calls: list = []
    errors: list = []

    def __init__(self, opts):
        self.opts = dict(opts)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def download(self, urls):
        _FakeYDL.calls.append(self.opts)
        if _FakeYDL.errors:
            raise Exception(_FakeYDL.errors.pop(0))

    def extract_info(self, url, download=False):
        return _FakeYDL.info


@pytest.fixture
def fake_ydl(monkeypatch):
    _FakeYDL.calls, _FakeYDL.errors = [], []
    monkeypatch.setattr("yt_dlp.YoutubeDL", _FakeYDL)
    return _FakeYDL


class TestDownloadSource:
    def test_it_does_not_force_the_clients_that_only_offer_a_360p_video(self, fake_ydl):
        # Esa opción dejaba disponible un solo formato: el 18, con audio de ~96 kbps.
        DownloadService.download("u", "t", "320", lambda d: None, use_cookies=False)
        assert "extractor_args" not in fake_ydl.calls[0]
        assert fake_ydl.calls[0]["format"] == "bestaudio/best"

    def test_if_the_default_fails_it_tries_the_alternative_clients(self, fake_ydl):
        fake_ydl.errors = ["ERROR: Requested format is not available"]
        DownloadService.download("u", "t", "320", lambda d: None, use_cookies=False)
        assert len(fake_ydl.calls) == 2
        assert fake_ydl.calls[1]["extractor_args"]["youtube"]["player_client"]

    def test_other_errors_are_not_retried(self, fake_ydl):
        fake_ydl.errors = ["ERROR: This video is not available"]
        with pytest.raises(Exception, match="not available"):
            DownloadService.download("u", "t", "320", lambda d: None, use_cookies=False)
        assert len(fake_ydl.calls) == 1


class TestStreamPreview:
    def test_storyboards_are_not_audio(self, fake_ydl, monkeypatch):
        # Dicen vcodec "none" como el audio, pero son miniaturas del video.
        monkeypatch.setattr(
            "services.stream_resolver_service.cookie_service.get_cookie_file", lambda: None
        )
        fake_ydl.info = {"formats": [
            {"url": "storyboard", "vcodec": "none", "acodec": "none", "abr": 0},
            {"url": "opus", "vcodec": "none", "acodec": "opus", "abr": 140},
            {"url": "aac", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 130},
            {"url": "video", "vcodec": "avc1", "acodec": "mp4a.40.2", "tbr": 500},
        ]}
        assert StreamResolverService.resolve_audio_url("u") == "opus"

    def test_a_video_with_audio_is_the_last_resort(self, fake_ydl, monkeypatch):
        monkeypatch.setattr(
            "services.stream_resolver_service.cookie_service.get_cookie_file", lambda: None
        )
        fake_ydl.info = {"formats": [
            {"url": "storyboard", "vcodec": "none", "acodec": "none", "abr": 0},
            {"url": "video", "vcodec": "avc1", "acodec": "mp4a.40.2", "tbr": 500},
        ]}
        assert StreamResolverService.resolve_audio_url("u") == "video"


@needs_ffmpeg
class TestFormatsLibrosaCannotRead:
    def _m4a(self, tmp_path) -> Path:
        wav, m4a = tmp_path / "x.wav", tmp_path / "x.m4a"
        soundfile.write(wav, _noise(seconds=4), SR)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), str(m4a)], check=True)
        return m4a

    def test_an_m4a_is_decoded_with_ffmpeg(self, tmp_path):
        # La app permite importar M4A, y esta versión de librosa ya no los lee.
        samples, sample_rate = load_audio(self._m4a(tmp_path))
        assert sample_rate == SR and samples.size > SR * 3

    def test_its_quality_can_be_measured(self, tmp_path):
        assert measure_file(self._m4a(tmp_path)) is not None
