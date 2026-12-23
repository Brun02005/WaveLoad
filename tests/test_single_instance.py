"""WaveLoad se abre una sola vez por librería, y la lista se entera cuando un
archivo vuelve (o se va) mientras la app está abierta."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from core.single_instance import SingleInstance, channel_name
from ui.mappers.track_mapper import refresh_file_state


ROOT = Path(__file__).resolve().parent.parent

_SECOND_COPY = """
import sys
from PySide6.QtCore import QCoreApplication
from core.single_instance import SingleInstance
app = QCoreApplication([])
print(SingleInstance(sys.argv[1]).acquire())
"""


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _wait_for(app, condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not condition():
        app.processEvents()
        time.sleep(0.01)
    return condition()


class TestOneCopyPerLibrary:
    def test_the_second_copy_steps_aside_and_wakes_the_first(self, app, tmp_path):
        first = SingleInstance(tmp_path)
        assert first.acquire()
        woken = []
        first.activation_requested.connect(lambda: woken.append(True))
        try:
            # La segunda copia es otro proceso, como cuando se abre dos veces.
            second = subprocess.Popen(
                [sys.executable, "-c", _SECOND_COPY, str(tmp_path)],
                cwd=ROOT, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                stdout=subprocess.PIPE, text=True,
            )
            assert _wait_for(app, lambda: woken, seconds=20)
            out, _ = second.communicate(timeout=20)
            assert out.strip() == "False"
        finally:
            first.release()

    def test_after_closing_it_opens_again(self, app, tmp_path):
        first = SingleInstance(tmp_path)
        assert first.acquire()
        first.release()
        again = SingleInstance(tmp_path)
        assert again.acquire()
        again.release()

    def test_another_library_folder_does_not_collide(self, app, tmp_path):
        real = SingleInstance(tmp_path / "real")
        (tmp_path / "real").mkdir()
        (tmp_path / "copy").mkdir()
        copy = SingleInstance(tmp_path / "copy")
        try:
            assert real.acquire()
            assert copy.acquire()
        finally:
            real.release()
            copy.release()

    def test_channel_name_depends_on_the_folder(self, tmp_path):
        assert channel_name(tmp_path / "a") != channel_name(tmp_path / "b")
        assert channel_name(tmp_path / "a") == channel_name(tmp_path / "a")


def _row(path, missing):
    return {"id": "1", "path": str(path), "missing": missing,
            "status": "Archivo no encontrado" if missing else "Disponible"}


class TestFilesComeBack:
    def test_a_file_that_came_back_is_no_longer_missing(self, tmp_path):
        audio = tmp_path / "Tema.mp3"
        audio.write_bytes(b"x" * 2048)
        fixed = refresh_file_state(_row(audio, missing=True))
        assert fixed["missing"] is False
        assert fixed["status"] == "Disponible"
        assert fixed["folder"] == tmp_path.name

    def test_a_file_that_went_away_is_marked(self, tmp_path):
        fixed = refresh_file_state(_row(tmp_path / "Ido.mp3", missing=False))
        assert fixed["missing"] is True
        assert fixed["status"] == "Archivo no encontrado"

    def test_nothing_changed_means_nothing_to_do(self, tmp_path):
        audio = tmp_path / "Tema.mp3"
        audio.write_bytes(b"x")
        assert refresh_file_state(_row(audio, missing=False)) is None
        assert refresh_file_state(_row(tmp_path / "Nunca.mp3", missing=True)) is None
        assert refresh_file_state({"id": "2", "path": "", "missing": True}) is None

    def test_the_library_list_fixes_its_rows_and_its_counters(self, app, tmp_path):
        from ui.workspaces.library_workspace import LibraryWorkspace
        back = tmp_path / "Volvio.mp3"
        ws = LibraryWorkspace()
        ws.set_tracks([
            dict(_row(back, missing=True), id="a", title="Volvió",
                 source_url="https://youtu.be/x", quality_level="high"),
            dict(_row(tmp_path / "Sigue.mp3", missing=True), id="b", title="Sigue",
                 source_url="https://youtu.be/y", quality_level="high"),
        ])
        assert "2 sin archivo" in ws.lbl_library_title.text()
        back.write_bytes(b"x")
        assert ws.recheck_files() == 1
        assert "1 sin archivo" in ws.lbl_library_title.text()
        assert ws.btn_improve.text() == "Mejorar calidad (1)"
        rows = {r["id"]: r for r in ws.get_all_track_dicts()}
        assert rows["a"]["missing"] is False
        assert rows["b"]["missing"] is True
