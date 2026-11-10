"""Limpieza de nombres: los casos reales de la librería, incluidos los que no hay que tocar."""

import os
import uuid

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from domain.track import Track
from infrastructure.database import DatabaseManager
from services.metadata_cleanup_service import plan, propose
from storage.sqlite_track_repository import SqliteTrackRepository
from ui.dialogs.metadata_cleanup_dialog import MetadataCleanupDialog


def _fix(title, artist):
    f = propose("x", title, artist)
    return f.new_artist, f.new_title


@pytest.mark.parametrize("title, artist, esperado", [
    ("Get A Way", "Maxx - Topic", ("Maxx", "Get A Way")),
    ("Sabb - One Of Us feat. Forrest (Dennis Ferrer Remix)", "Moon Harbour",
     ("Sabb", "One Of Us feat. Forrest (Dennis Ferrer Remix)")),
    ("Kolter - Liquor Store (feat. Nate Dogg)", "Kolter", ("Kolter", "Liquor Store (feat. Nate Dogg)")),
    ("Renegade Master (Fatboy Slim Old Skool Mix) - Wildchild", "Seun Moore",
     ("Wildchild", "Renegade Master (Fatboy Slim Old Skool Mix)")),
    ("Suga (Extended Mix) ** Classic, House, Acid", "Technasia", ("Technasia", "Suga (Extended Mix)")),
    ("Tema (Official Video)", "Artista", ("Artista", "Tema")),
    ("Tema [Official Music Video]", "Artista", ("Artista", "Tema")),
    ("Tema (Video Oficial)", "Artista", ("Artista", "Tema")),
    ("Tema | Free Download", "Artista", ("Artista", "Tema")),
    ("Tema", "ArtistaVEVO", ("Artista", "Tema")),
])
def test_what_gets_fixed(title, artist, esperado):
    assert _fix(title, artist) == esperado


@pytest.mark.parametrize("title, artist", [
    ("RMB (Ring My Bell) - German Remix", "Aitch"),          # después del guion va la versión
    ("Tema - Remastered 2011", "Artista"),
    ("Tema - Radio Edit", "Artista"),
    ("Tema (Dub Remix)", "Artista"),                          # un remix es parte del nombre
    ("Tema (Extended Mix)", "Artista"),
])
def test_what_is_left_alone(title, artist):
    assert _fix(title, artist) == (artist, title)


def test_a_topic_channel_already_names_the_artist():
    """'How Deep Is Your Love - UK HOUSE' de 'UK AUX - Topic': el título no se parte."""
    assert _fix("How Deep Is Your Love - UK HOUSE", "UK AUX - Topic") == ("UK AUX", "How Deep Is Your Love - UK HOUSE")


def test_a_ripper_filename_gets_its_artist():
    assert _fix("1994_-_Tyree_Cooper_-_Acid_Over_KLICKAUD", "") == ("Tyree Cooper", "Acid Over")


def test_the_plan_only_has_what_changes_and_says_why():
    rows = [{"id": "a", "title": "Get A Way", "artist": "Maxx - Topic"},
            {"id": "b", "title": "Tema", "artist": "Artista"}]
    fixes = plan(rows)
    assert [f.track_id for f in fixes] == ["a"] and fixes[0].reasons


def test_names_are_saved(tmp_path):
    repo = SqliteTrackRepository(db=DatabaseManager(tmp_path / "library.db"))
    track_id = uuid.uuid4()
    repo.save(Track(id=track_id, title="Get A Way", artist="Maxx - Topic"))
    repo.update_names(track_id, "Get A Way", "Maxx")
    assert repo.get_by_id(track_id).artist == "Maxx"


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_the_dialog_applies_only_what_stays_ticked(qapp):
    fixes = plan([{"id": "a", "title": "Get A Way", "artist": "Maxx - Topic"},
                  {"id": "b", "title": "Tema (Official Video)", "artist": "X"}])
    dialog = MetadataCleanupDialog(fixes)
    assert dialog.apply.text() == "Aplicar a todas"
    dialog.table.item(1, 0).setCheckState(Qt.Unchecked)
    assert [f.track_id for f in dialog.selected()] == ["a"] and dialog.apply.text() == "Aplicar a 1"
    dialog._check_all(False)
    assert not dialog.apply.isEnabled()


REAL_CASES = [
    ("work it", "sim0ne - Topic"), ("How Deep Is Your Love - UK HOUSE", "UK AUX - Topic"),
    ("Sabb - One Of Us feat. Forrest (Dennis Ferrer Remix)", "Moon Harbour"),
    ("Renegade Master (Fatboy Slim Old Skool Mix) - Wildchild", "Seun Moore"),
    ("Kolter - Liquor Store (feat. Nate Dogg) [Extended]", "Kolter"),
    ("RMB (Ring My Bell) - German Remix", "Aitch"),
    ("Technasia & Green Velvet - Suga (Extended Mix) ** Classic, House", "Toolroom Records"),
    ("LIVIN' LARGE - ANYTIME, ANYWHERE (KISS EDIT)", "Maslow Unknown"),
    ("1994_-_Tyree_Cooper_-_Acid_Over_KLICKAUD", ""),
]


@pytest.mark.parametrize("title, artist", REAL_CASES)
def test_cleaning_twice_is_the_same_as_once(title, artist):
    once = propose("x", title, artist)
    again = propose("x", once.new_title, once.new_artist)
    assert not again.changed, (once.new_artist, once.new_title, again.new_artist, again.new_title)


def test_a_style_tag_after_the_title_is_not_split():
    assert _fix("How Deep Is Your Love - UK HOUSE", "UK AUX") == ("UK AUX", "How Deep Is Your Love - UK HOUSE")
