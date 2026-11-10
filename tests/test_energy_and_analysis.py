"""Energía comparada con la librería, y el análisis mirando el cuerpo del tema."""

import uuid
import warnings

import librosa
import numpy as np
import pytest
import soundfile as sf

from domain.track import AssetType, Track, TrackAsset
from infrastructure.database import DatabaseManager
from services.analysis_service import AnalysisService
from services.energy_calibration_service import EnergyCalibrator, calibrate, measure_features
from storage.sqlite_track_repository import SqliteTrackRepository

warnings.filterwarnings("ignore")
SR = 22050


class TestCalibration:
    def _library(self, n=20):
        # Sube el volumen, los golpes y el brillo de a poco: el orden tiene que salir igual.
        return {f"t{i}": (-14.0 + i * 0.3, 2.0 + i * 0.2, 0.2 + i * 0.01) for i in range(n)}

    def test_the_scale_uses_the_whole_range(self):
        levels = calibrate(self._library())
        assert min(levels.values()) == 1 and max(levels.values()) == 10

    def test_the_80th_percentile_is_about_8(self):
        levels = calibrate(self._library(101))
        assert levels["t80"] == 8

    def test_loud_but_sparse_is_not_the_top(self):
        """A igual volumen, el tema con más golpes y más brillo tiene más energía."""
        library = self._library()
        library["calmo"] = (-6.0, 1.0, 0.10)
        library["pista"] = (-6.0, 7.0, 0.45)
        levels = calibrate(library)
        assert levels["pista"] > levels["calmo"]

    def test_with_few_tracks_it_does_not_guess(self):
        assert calibrate(self._library(5)) == {}

    def test_unmeasured_tracks_are_left_out(self):
        library = self._library()
        library["sin medir"] = None
        library["a medias"] = (-10.0, None, 0.2)
        levels = calibrate(library)
        assert "sin medir" not in levels and "a medias" not in levels


def _clicks(bpm, seconds, start=0.0, sr=SR):
    times = np.arange(start, seconds, 60.0 / bpm)
    return librosa.clicks(times=times, sr=sr, click_duration=0.04, length=int(seconds * sr)).astype("float32")


class TestFeatures:
    def test_more_hits_more_onsets(self):
        calm = measure_features(_clicks(60, 30), SR)
        busy = measure_features(_clicks(140, 30), SR)
        assert busy[1] > calm[1] * 1.8

    def test_silence_has_no_measure(self):
        assert measure_features(np.zeros(SR * 30, dtype=np.float32), SR) is None


class TestAnalysisLooksAtTheBody:
    def test_an_extended_intro_does_not_decide_the_bpm(self, tmp_path):
        """70 s de intro a otro tempo, como un extended mix: antes se analizaba justo ahí."""
        intro = _clicks(100, 70)
        body = _clicks(128, 170)
        path = tmp_path / "extended.wav"
        sf.write(str(path), np.concatenate((intro, body)), SR)
        result = AnalysisService.analyze_file(str(path))
        assert result.bpm == pytest.approx(128, abs=1.0)

    def test_a_breakdown_in_the_middle_does_not_decide_the_bpm(self, tmp_path):
        """El cuerpo cae en un quiebre de un minuto sin bombo, sólo con un golpe cada tres
        tiempos: un tramo solo ahí daría 2/3 del tempo."""
        period = 60.0 / 128.0
        main = _clicks(128, 80)
        breakdown = _clicks(128 / 3, 70)
        tail = _clicks(128, 90)
        path = tmp_path / "quiebre.wav"
        sf.write(str(path), np.concatenate((main, breakdown, tail)), SR)
        assert AnalysisService.analyze_file(str(path)).bpm == pytest.approx(128, abs=1.0)

    def test_the_bpm_comes_out_precise(self, tmp_path):
        path = tmp_path / "preciso.wav"
        sf.write(str(path), _clicks(128, 150), SR)
        assert AnalysisService.analyze_file(str(path)).bpm == 128.0

    def test_it_brings_the_energy_measures(self, tmp_path):
        path = tmp_path / "medidas.wav"
        sf.write(str(path), _clicks(128, 90), SR)
        features = AnalysisService.analyze_file(str(path)).energy_features
        assert features is not None and len(features) == 3

    def test_a_short_track_still_works(self, tmp_path):
        path = tmp_path / "corto.wav"
        sf.write(str(path), _clicks(128, 25), SR)
        assert AnalysisService.analyze_file(str(path)).bpm == pytest.approx(128, abs=2)


class TestRecalibratingTheLibrary:
    def _repo(self, tmp_path, n=12):
        db = DatabaseManager(tmp_path / "library.db")
        repo = SqliteTrackRepository(db=db)
        ids = []
        for i in range(n):
            track_id = uuid.uuid4()
            repo.save(Track(id=track_id, title=f"T{i}", assets=[TrackAsset(
                id=uuid.uuid4(), track_id=track_id, asset_type=AssetType.AUDIO_MP3,
                file_path=tmp_path / f"{i}.mp3")]))
            # Todos dicen energía 9: el problema de la escala vieja.
            repo.save_analysis(track_id, 128.0, "8A", 9,
                               energy_features=(-14.0 + i, 2.0 + i * 0.3, 0.2 + i * 0.02))
            ids.append(track_id)
        return db, repo, ids

    def test_saturated_energies_spread_out(self, tmp_path):
        db, repo, ids = self._repo(tmp_path)
        changed = EnergyCalibrator(db).recalibrate()
        energies = [repo.get_by_id(i).energy for i in ids]
        assert energies[0] == 1 and energies[-1] == 10 and len(changed) == len(ids) - 1

    def test_running_it_again_changes_nothing(self, tmp_path):
        db, _, _ = self._repo(tmp_path)
        EnergyCalibrator(db).recalibrate()
        assert EnergyCalibrator(db).recalibrate() == []

    def test_the_energy_tags_follow(self, tmp_path):
        db, repo, ids = self._repo(tmp_path)
        seen = {}

        class Tagging:
            def sync_derived(self, track_id, bpm, key, energy, conn=None, spectral_cutoff=None):
                seen[track_id] = energy

        EnergyCalibrator(db, Tagging()).recalibrate()
        assert seen[str(ids[0])] == 1

    def test_reanalyzing_without_measures_keeps_the_old_ones(self, tmp_path):
        db, repo, ids = self._repo(tmp_path)
        repo.save_analysis(ids[0], 130.0, "9A", 5)
        with db.get_connection() as conn:
            row = conn.execute("SELECT energy_rms_db FROM track_analysis WHERE track_id = ?",
                               (str(ids[0]),)).fetchone()
        assert row[0] == -14.0

    def test_with_few_measured_tracks_nothing_moves(self, tmp_path):
        db, repo, ids = self._repo(tmp_path, n=4)
        assert EnergyCalibrator(db).recalibrate() == []
        assert repo.get_by_id(ids[0]).energy == 9
