"""Volver a descargar: sólo se reemplaza el archivo si el nuevo es mejor."""

import threading
import uuid

import pytest

from domain.tags import Tag
from domain.track import AssetType, Track, TrackAsset
from infrastructure.database import DatabaseManager
from services.cookie_service import CookieService
from services.redownload_service import (
    CANCELLED, FAILED, IMPROVED, NO_GAIN, RATE_LIMITED, RedownloadService, is_eligible,
)
from services.tagging_service import TaggingService
from storage.sqlite_track_repository import SqliteTrackRepository
from storage.tag_repository import SqliteTagRepository
from ui.mappers.track_mapper import improvable

URL = "https://music.youtube.com/watch?v=abc"
VIEJO = b"audio viejo"
NUEVO = b"audio nuevo"


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(tmp_path / "library.db")


@pytest.fixture
def repo(db):
    return SqliteTrackRepository(db=db)


@pytest.fixture
def music(tmp_path):
    carpeta = tmp_path / "musica"
    carpeta.mkdir()
    return carpeta


class Harness:
    """Las piezas de afuera, de mentira, y un registro de lo que se pidió."""

    def __init__(self, repo, new_cutoff=20000.0, old_cutoff=15800.0):
        self.new_cutoff, self.old_cutoff = new_cutoff, old_cutoff
        self.trashed = []
        self.trash_error = None
        self.download_error = None
        self.convert_error = None
        self.service = RedownloadService(
            repo, resolve=lambda url: url, download=self.download, convert=self.convert,
            measure=self.measure, trash=self.trash,
        )

    def download(self, url, folder):
        if self.download_error:
            raise RuntimeError(self.download_error)
        path = f"{folder}/audio.webm"
        with open(path, "wb") as f:
            f.write(b"opus")
        return path

    def convert(self, source, dest, title, artist, audio_format, bitrate):
        if self.convert_error:
            raise RuntimeError(self.convert_error)
        with open(dest, "wb") as f:
            f.write(NUEVO)

    def measure(self, path):
        return self.new_cutoff if ".wl-nuevo." in str(path) else self.old_cutoff

    def trash(self, path):
        if self.trash_error:
            raise OSError(self.trash_error)
        self.trashed.append(path.name)
        path.unlink()


def _track(repo, folder, name="Tema", url=URL, with_file=True):
    track_id = uuid.uuid4()
    path = folder / f"{name}.mp3"
    if with_file:
        path.write_bytes(VIEJO)
    repo.save(Track(id=track_id, title=name, artist="Artista", source_url=url, assets=[
        TrackAsset(id=uuid.uuid4(), track_id=track_id, asset_type=AssetType.AUDIO_MP3, file_path=path)
    ]))
    return repo.get_by_id(track_id)


def _files(folder):
    return sorted(p.name for p in folder.iterdir())


class TestReplace:
    def test_a_better_file_replaces_the_old_one(self, repo, music):
        h = Harness(repo)
        track = _track(repo, music)
        resultado = h.service.redownload(track)
        assert resultado.status == IMPROVED
        assert (music / "Tema.mp3").read_bytes() == NUEVO
        assert h.trashed == ["Tema.mp3"]
        assert _files(music) == ["Tema.mp3"]

    def test_it_keeps_the_library_entry(self, db, repo, music):
        h = Harness(repo)
        track = _track(repo, music)
        repo.save_analysis(track.id, 126.0, "8A", 7)
        tagging = TaggingService(SqliteTagRepository(db=db))
        tagging.edit_manual([str(track.id)], add=[Tag("genre", "techno")])

        h.service.redownload(track)

        vuelta = repo.get_by_id(track.id)
        assert vuelta.bpm == 126.0 and vuelta.spectral_cutoff == 20000.0
        etiquetas = tagging.manual_tags([str(track.id)])[str(track.id)]
        assert [(t.namespace, t.value) for t in etiquetas] == [("genre", "techno")]

    def test_a_format_change_updates_path_and_type(self, repo, music):
        h = Harness(repo)
        track = _track(repo, music)
        h.service.redownload(track, audio_format="aiff")
        asset = repo.get_by_id(track.id).assets[0]
        assert asset.file_path.name == "Tema.aiff" and asset.asset_type is AssetType.AUDIO_AIFF
        assert _files(music) == ["Tema.aiff"]

    def test_a_missing_file_is_restored(self, repo, music):
        h = Harness(repo)
        track = _track(repo, music, with_file=False)
        assert h.service.redownload(track).status == IMPROVED
        assert (music / "Tema.mp3").read_bytes() == NUEVO
        assert h.trashed == []


class TestNothingIsTouchedWhenItShouldNotBe:
    def _assert_intact(self, repo, track, music, h):
        assert (music / "Tema.mp3").read_bytes() == VIEJO
        assert _files(music) == ["Tema.mp3"]  # sin temporales
        assert h.trashed == []
        assert repo.get_by_id(track.id).assets[0].file_path.name == "Tema.mp3"

    def test_no_real_gain_keeps_the_old_file(self, repo, music):
        h = Harness(repo, new_cutoff=16000.0, old_cutoff=15800.0)
        track = _track(repo, music)
        assert h.service.redownload(track).status == NO_GAIN
        self._assert_intact(repo, track, music, h)

    def test_a_worse_file_keeps_the_old_one(self, repo, music):
        h = Harness(repo, new_cutoff=15000.0, old_cutoff=20000.0)
        track = _track(repo, music)
        assert h.service.redownload(track).status == NO_GAIN
        self._assert_intact(repo, track, music, h)

    def test_an_unmeasurable_file_keeps_the_old_one(self, repo, music):
        h = Harness(repo, new_cutoff=None)
        track = _track(repo, music)
        assert h.service.redownload(track).status == NO_GAIN
        self._assert_intact(repo, track, music, h)

    def test_a_failed_download_keeps_the_old_one(self, repo, music):
        h = Harness(repo)
        h.download_error = "ERROR: [youtube] abc: This video is not available"
        track = _track(repo, music)
        resultado = h.service.redownload(track)
        assert resultado.status == FAILED and resultado.message == "El video no está disponible."
        self._assert_intact(repo, track, music, h)

    def test_a_failed_conversion_keeps_the_old_one(self, repo, music):
        h = Harness(repo)
        h.convert_error = "FFmpeg explotó"
        track = _track(repo, music)
        assert h.service.redownload(track).status == FAILED
        self._assert_intact(repo, track, music, h)

    def test_a_file_open_in_another_program_keeps_everything(self, repo, music):
        h = Harness(repo)
        h.trash_error = "el archivo está en uso"
        track = _track(repo, music)
        assert h.service.redownload(track).status == FAILED
        self._assert_intact(repo, track, music, h)

    def test_it_never_overwrites_a_file_of_another_format(self, repo, music):
        h = Harness(repo)
        track = _track(repo, music)
        (music / "Tema.aiff").write_bytes(b"otro")
        resultado = h.service.redownload(track, audio_format="aiff")
        assert resultado.status == FAILED and "Ya existe" in resultado.message
        assert (music / "Tema.aiff").read_bytes() == b"otro"
        assert (music / "Tema.mp3").read_bytes() == VIEJO


class TestEligibility:
    def test_a_download_is_eligible(self, repo, music):
        assert is_eligible(_track(repo, music))

    def test_an_imported_file_has_nowhere_to_come_from(self, repo, music):
        h = Harness(repo)
        track = _track(repo, music, url=str(music / "Tema.mp3"))
        assert not is_eligible(track)
        assert h.service.redownload(track).status == FAILED
        assert (music / "Tema.mp3").read_bytes() == VIEJO

    @pytest.mark.parametrize("fila, esperado", [
        ({"source_url": URL, "quality_level": "low"}, True),
        ({"source_url": URL, "quality_level": "medium"}, True),
        ({"source_url": URL, "quality_level": "high"}, False),
        ({"source_url": URL, "quality_level": None}, False),         # sin medir todavía
        ({"source_url": URL, "quality_level": None, "missing": True}, True),
        ({"source_url": "C:/musica/a.mp3", "quality_level": "low"}, False),
        ({"source_url": None, "quality_level": "low"}, False),
    ])
    def test_which_rows_are_offered(self, fila, esperado):
        assert bool(improvable([fila])) is esperado


class TestBatch:
    def test_one_failure_does_not_stop_the_rest(self, repo, music):
        h = Harness(repo)
        tracks = [_track(repo, music, name=f"T{i}") for i in range(4)]
        original = h.download
        cerrojo = threading.Lock()
        pendiente = {"fallar": True}

        def falla_una(url, folder):
            with cerrojo:
                if pendiente["fallar"]:
                    pendiente["fallar"] = False
                    raise RuntimeError("HTTP Error 429")
            return original(url, folder)

        h.service._download = falla_una
        avisos = []
        resultados = h.service.redownload_many(tracks, on_done=avisos.append, workers=2)
        assert sorted(r.status for r in resultados) == sorted([FAILED, IMPROVED, IMPROVED, IMPROVED])
        assert len(avisos) == 4

    def test_cancelling_skips_what_has_not_started(self, repo, music):
        h = Harness(repo)
        tracks = [_track(repo, music, name=f"T{i}") for i in range(3)]
        cancelar = threading.Event()
        cancelar.set()
        resultados = h.service.redownload_many(tracks, cancelled=cancelar)
        assert {r.status for r in resultados} == {CANCELLED}
        assert h.trashed == []


class TestSharedCookieSession:
    @pytest.fixture
    def session(self, monkeypatch):
        borrados = []
        monkeypatch.setattr("services.cookie_service.get_cookies_for_ytdlp", lambda url: "cookies.txt")
        monkeypatch.setattr("services.cookie_service.cleanup_cookie_file", borrados.append)
        servicio = CookieService()
        servicio._cookie_file_path, servicio._is_initialized = None, False
        servicio._owners = set()
        yield servicio, borrados
        servicio._cookie_file_path, servicio._is_initialized = None, False
        servicio._owners = set()

    def test_one_user_finishing_does_not_pull_the_file_from_the_other(self, session):
        servicio, borrados = session
        servicio.initialize_session(URL)
        servicio.initialize_session(URL, owner="redownload")
        servicio.cleanup_session(owner="redownload")
        assert servicio.get_cookie_file() == "cookies.txt" and borrados == []
        servicio.cleanup_session()
        assert servicio.get_cookie_file() is None and borrados == ["cookies.txt"]

    def test_cleaning_twice_is_harmless(self, session):
        servicio, borrados = session
        servicio.initialize_session(URL)
        servicio.cleanup_session()
        servicio.cleanup_session()
        assert borrados == ["cookies.txt"]


BOT = "ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser"


class TestManyAtOnceGoSlowly:
    """125 pistas sin archivo: de a una, con esperas, y si YouTube frena, pausa."""

    def _harness(self, repo, n, music):
        from core.config import CAREFUL_BATCH_SIZE
        h = Harness(repo)
        h.sleeps = []
        h.service._sleep = h.sleeps.append
        tracks = [_track(repo, music, name=f"T{i}", with_file=False) for i in range(max(n, CAREFUL_BATCH_SIZE))]
        return h, tracks

    def test_a_big_batch_goes_one_by_one_with_random_gaps(self, repo, music):
        from core.config import CAREFUL_SPACING_SECONDS
        h, tracks = self._harness(repo, 0, music)
        activos, maximo = [0], [0]
        original = h.download

        def contar(url, folder):
            activos[0] += 1
            maximo[0] = max(maximo[0], activos[0])
            try:
                return original(url, folder)
            finally:
                activos[0] -= 1

        h.service._download = contar
        resultados = h.service.redownload_many(tracks)
        assert maximo[0] == 1 and all(r.status == IMPROVED for r in resultados)
        assert len(h.sleeps) == len(tracks) - 1
        assert all(CAREFUL_SPACING_SECONDS[0] <= s <= CAREFUL_SPACING_SECONDS[1] for s in h.sleeps)

    def test_a_block_pauses_and_retries_the_same_track(self, repo, music):
        from core.config import RATE_LIMIT_PAUSES
        h, tracks = self._harness(repo, 0, music)
        original = h.download
        bloqueos = {"quedan": 1}

        def frena_una_vez(url, folder):
            if bloqueos["quedan"]:
                bloqueos["quedan"] -= 1
                raise RuntimeError(BOT)
            return original(url, folder)

        h.service._download = frena_una_vez
        esperas = []
        resultados = h.service.redownload_many(tracks, on_wait=esperas.append)
        assert all(r.status == IMPROVED for r in resultados)
        assert esperas[0] == RATE_LIMIT_PAUSES[0] and esperas[-1] == 0
        assert h.sleeps.count(1) == RATE_LIMIT_PAUSES[0]

    def test_when_youtube_does_not_let_go_it_fails_with_a_reason(self, repo, music):
        h, tracks = self._harness(repo, 0, music)

        def siempre_frena(url, folder):
            raise RuntimeError(BOT)

        h.service._download = siempre_frena
        resultados = h.service.redownload_many(tracks[:1] + tracks[1:])
        assert resultados[0].status == FAILED and "muchas seguidas" in resultados[0].message
        assert RATE_LIMITED not in {r.status for r in resultados}

    def test_cancelling_during_a_pause_stops(self, repo, music):
        h, tracks = self._harness(repo, 0, music)
        cancelar = threading.Event()

        def frena(url, folder):
            raise RuntimeError(BOT)

        h.service._download = frena
        h.service._sleep = lambda s: cancelar.set()
        resultados = h.service.redownload_many(tracks, cancelled=cancelar)
        assert {r.status for r in resultados} == {CANCELLED}

    def test_a_small_batch_never_reports_a_pause_as_a_status(self, repo, music):
        h = Harness(repo)
        track = _track(repo, music)

        def frena(url, folder):
            raise RuntimeError(BOT)

        h.service._download = frena
        assert h.service.redownload_many([track])[0].status == FAILED
