"""Pruebas visuales: compara cómo se dibuja la interfaz contra capturas de referencia.

La suite de pytest no dibuja nada (ver el principio 2 de `ARQUITECTURA.md`), así
que un cambio de tema o de layout que rompa una pantalla pasa todos los tests.
Esto levanta la ventana real, recorre las pantallas y los estados que se rompen
con más facilidad, y compara cada captura con la guardada en
``tests/visual_baseline``.

**Es hermético:** librería sintética con datos fijos en una carpeta temporal, y
``QSettings`` redirigido a un archivo temporal. No lee ni escribe la librería, el
registro de Windows ni la carpeta de descargas del usuario.

Las referencias valen para esta plataforma: otra versión de Windows puede dibujar
el texto un poco distinto. Si una máquina nueva falla entera, no es una regresión:
hay que regenerarlas ahí y comparar a ojo.

Uso:
    python tools/visual_check.py            # compara; 0 si todo pasa, 1 si algo cambió
    python tools/visual_check.py --update   # acepta lo actual como referencia

Después de ``--update``, revisar el diff de las imágenes antes de commitear:
aceptar sin mirar convierte a la referencia en un sello de goma.
"""

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASELINE_DIR = ROOT / "tests" / "visual_baseline"

# Un directorio fijo y no uno nuevo por corrida: el modo WAL deja archivos que
# Windows no suelta hasta que termina el proceso, así que lo que no se pudo
# borrar se limpia en la corrida siguiente en vez de acumularse.
WORK_DIR = Path(tempfile.gettempdir()) / "waveload_visual_check"
DATA_DIR = WORK_DIR / "data"
OUTPUT_DIR = WORK_DIR / "out"
SETTINGS_FILE = WORK_DIR / "settings.ini"
# La carpeta real tiene una ruta que cambia por usuario y se muestra en Ajustes.
DISPLAYED_MUSIC_DIR = r"C:\Musica\WaveLoad"
MUSIC_DIR = WORK_DIR / "WAVELOAD MUSICA"

# Cuánto puede cambiar un canal (0-255) sin contar como distinto. En la misma
# máquina el dibujo es estable, así que sólo cubre el redondeo: con 12 pasaban sin
# detectarse cambios reales de tokens, como un fondo corrido 2 niveles.
PIXEL_TOLERANCE = 1
# Qué fracción de la imagen puede cambiar: 0,01 % son unos 120 px de una ventana.
MAX_CHANGED_FRACTION = 0.0001

SETTLE_TIMEOUT_S = 8.0
SETTLE_STABLE_GRABS = 3

TRACK_COUNT = 30
WORDS = ["Dark", "Night", "Machine", "Pulse", "Echo", "Drift", "Signal", "Void",
         "Neon", "Static", "Orbit", "Ritual"]
KEYS = ["8A", "8B", "9A", "9B", "3A", "3B", "4A", "10A", "12B", "5A", "1A", "7B"]
FIXED_DATE = "2026-01-15T12:00:00+00:00"
CUTOFFS_HZ = (20000, 18000, 15500)  # Una de cada nivel de la columna Calidad.


def _prepare_environment():
    """Tiene que correr antes de importar cualquier módulo de la aplicación."""
    shutil.rmtree(WORK_DIR, ignore_errors=True)
    for folder in (DATA_DIR, OUTPUT_DIR, MUSIC_DIR):
        folder.mkdir(parents=True, exist_ok=True)

    os.environ["WAVELOAD_DATA_DIR"] = str(DATA_DIR)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_SCALE_FACTOR"] = "1"
    os.environ["QT_FONT_DPI"] = "96"

    from PySide6 import QtCore  # noqa: PLC0415

    real_settings = QtCore.QSettings

    class IsolatedSettings(real_settings):
        """``QSettings(org, app)`` siempre va al registro; esto lo impide. Se
        reemplaza antes de importar la aplicación, que lo importa por nombre."""

        def __init__(self, *_args, **_kwargs):
            super().__init__(str(SETTINGS_FILE), real_settings.Format.IniFormat)

    QtCore.QSettings = IsolatedSettings
    settings = IsolatedSettings()
    settings.setValue("output_dir", str(MUSIC_DIR))
    settings.sync()


def _seed_library(db):
    """Una librería fija. La cuarta pista no tiene archivo, para cubrir ese estado."""
    with db.get_connection() as conn:
        for i in range(TRACK_COUNT):
            track_id = f"00000000-0000-4000-8000-{i:012d}"
            title = f"{WORDS[i % len(WORDS)]} {WORDS[(i * 5 + 3) % len(WORDS)]}"
            conn.execute(
                "INSERT INTO tracks (id, title, artist, duration, created_at, updated_at,"
                " source_platform) VALUES (?,?,?,?,?,?,?)",
                (track_id, title, f"Artista {i % 6}", 300 + i * 3, FIXED_DATE, FIXED_DATE, "local"),
            )
            conn.execute(
                "INSERT INTO track_analysis (track_id, bpm, musical_key, energy_level,"
                " spectral_cutoff_hz, analyzed_at) VALUES (?,?,?,?,?,?)",
                # El corte ya medido: los archivos están vacíos, y sin esto la app
                # intenta medirlos con ffmpeg en segundo plano.
                (track_id, 124.0 + (i * 7) % 12, KEYS[i % len(KEYS)],
                 float(1 + (i * 3) % 10), CUTOFFS_HZ[i % len(CUTOFFS_HZ)], FIXED_DATE),
            )
            audio = MUSIC_DIR / f"track_{i:02d}.mp3"
            if i != 3:
                audio.touch()
            conn.execute(
                "INSERT INTO track_assets (id, track_id, asset_type, file_path, created_at,"
                " updated_at) VALUES (?,?,?,?,?,?)",
                (f"00000000-0000-4000-9000-{i:012d}", track_id, "AUDIO_MP3", str(audio),
                 FIXED_DATE, FIXED_DATE),
            )
        conn.commit()


def _to_array(image):
    """Una QImage como array RGBA de numpy, sin el relleno de fin de línea."""
    import numpy as np  # noqa: PLC0415
    from PySide6.QtGui import QImage  # noqa: PLC0415

    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    raw = np.frombuffer(rgba.constBits(), np.uint8).reshape(rgba.height(), rgba.bytesPerLine())
    return raw[:, : rgba.width() * 4].reshape(rgba.height(), rgba.width(), 4).copy()


def compare_images(actual, reference):
    """Devuelve (motivo del fallo o None, máscara de píxeles distintos o None)."""
    import numpy as np  # noqa: PLC0415

    if actual.size() != reference.size():
        return (f"cambió de tamaño: {reference.width()}x{reference.height()}"
                f" -> {actual.width()}x{actual.height()}"), None
    a, b = _to_array(actual), _to_array(reference)
    changed = np.abs(a.astype(int) - b.astype(int)).max(axis=2) > PIXEL_TOLERANCE
    count = int(changed.sum())
    if count > changed.size * MAX_CHANGED_FRACTION:
        return f"{count} px distintos ({count / changed.size:.2%})", changed
    return None, None


def _save_diff(actual, changed, path):
    """La captura atenuada, con lo que cambió en magenta."""
    from PySide6.QtGui import QImage  # noqa: PLC0415

    pixels = _to_array(actual)
    pixels[..., :3] //= 3
    pixels[..., 3] = 255
    pixels[changed] = (255, 0, 255, 255)
    height, width = pixels.shape[:2]
    QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBA8888).save(str(path))


class Capture:
    """Recorre la aplicación y junta las capturas, ya estabilizadas."""

    def __init__(self, app):
        self.app = app
        self.images: dict = {}
        self.unstable: list = []

    def pump(self, cycles: int = 20):
        for _ in range(cycles):
            self.app.processEvents()

    def grab(self, name: str, widget):
        """Espera a que el dibujo deje de cambiar: la librería y el grafo cargan
        en otros hilos, y una espera fija es lo que hace que estas pruebas fallen
        al azar. Si nunca se estabiliza, es un fallo y no se compara."""
        from PySide6.QtCore import QThreadPool  # noqa: PLC0415

        deadline = time.monotonic() + SETTLE_TIMEOUT_S
        previous, stable = None, 0
        while time.monotonic() < deadline:
            QThreadPool.globalInstance().waitForDone(50)
            self.pump()
            image = widget.grab().toImage()
            stable = stable + 1 if image == previous else 0
            previous = image
            if stable >= SETTLE_STABLE_GRABS:
                self.images[name] = image
                return
            time.sleep(0.03)
        self.unstable.append(name)
        self.images[name] = previous


def _capture_brand(capture: Capture):
    from ui.theme import brand  # noqa: PLC0415

    capture.images["logo"] = brand.render_svg(brand.logo_svg(), 944, 138)
    for size in (16, 32, 256):
        capture.images[f"icon_{size}"] = brand.render_svg(
            brand.app_icon_svg(small=size <= 32), size, size)


def _capture_screens(capture: Capture, window, collection_id):
    window.resize(1400, 880)
    window.settings_page.dir_path_label.setText(DISPLAYED_MUSIC_DIR)

    for key in ("downloads", "discover", "library", "console", "settings"):
        window._on_navigation_requested(key)
        capture.grab(f"screen_{key}", window)

    window._on_navigation_requested("collections")
    capture.pump()
    workspace = window.collections_ws
    workspace.current = window.collection_service.get(collection_id)
    workspace._render_current()
    capture.grab("screen_collections", window)

    window._on_navigation_requested("graph")
    capture.grab("screen_graph_empty", window)
    graph = window.graph_ws
    graph._selected_ids.extend(list(graph._list_items)[:14])
    graph._rebuild_graph()
    capture.pump()
    graph._on_build_set()
    capture.grab("screen_graph_set", window)

    # El reproductor queda abierto: la ventana mínima se captura con él.
    window._on_navigation_requested("library")
    player = window.shell.player_bar
    player._on_now_playing("k", "Night Drift", "Artista 1", True)
    player._on_duration(300000)
    player._on_position(92000)
    player._set_loading(False)
    player._set_playing(True)
    player.setVisible(True)
    window.resize(1024, 680)
    capture.grab("window_minimum_player", window)


def _capture_download_states(capture: Capture):
    from PySide6.QtCore import Qt  # noqa: PLC0415
    from PySide6.QtWidgets import QFrame, QVBoxLayout  # noqa: PLC0415
    from ui.widgets.download_card import DownloadCard  # noqa: PLC0415
    from ui.widgets.summary_widget import SummaryWidget  # noqa: PLC0415

    # Con el fondo del área de trabajo: suelto, un widget cae al fondo claro de Fusion.
    host = QFrame()
    host.setObjectName("wl_mainContainer")
    host.setAttribute(Qt.WA_StyledBackground, True)
    layout = QVBoxLayout(host)

    states = [
        ("Descargando", lambda c: c.update_progress("[download]  42.0% of 8.00MiB at 1.20MiB/s ETA 00:04")),
        ("Terminada", lambda c: c.set_finished("ok", "Night Drift")),
        ("Duplicada", lambda c: c.set_finished("duplicado", "Ya existe")),
        ("Fallida", lambda c: c.set_finished("error", "No se pudo descargar")),
    ]
    for index, (title, apply_state) in enumerate(states):
        card = DownloadCard(index, "https://example.com/pista")
        card.set_title(title)
        apply_state(card)
        layout.addWidget(card)

    summary = SummaryWidget()
    summary.set_stats(12, 1, 93.0)
    layout.addWidget(summary)

    host.resize(900, 660)
    host.show()
    capture.grab("states_downloads", host)
    host.close()


def _capture_dialogs(capture: Capture, window):
    from domain.tags import Tag  # noqa: PLC0415
    from ui.dialogs.import_progress_dialog import ImportProgressDialog  # noqa: PLC0415
    from ui.dialogs.import_selection_dialog import WLImportSelectionDialog  # noqa: PLC0415
    from ui.dialogs.journey_dialog import JourneyDialog  # noqa: PLC0415
    from ui.dialogs.layer_editor_dialog import LayerEditorDialog  # noqa: PLC0415
    from ui.dialogs.tag_editor_dialog import TagEditorDialog  # noqa: PLC0415

    progress = ImportProgressDialog(window)
    # Indeterminada se anima y nunca se estabiliza.
    progress.progress_bar.setRange(0, 100)
    progress.progress_bar.setValue(55)

    tracks = [{"id": "a", "title": "Night Drift"}, {"id": "b", "title": "Dark Pulse"}]
    current = {
        "a": [Tag("genre", "techno"), Tag("mood", "dark")],
        "b": [Tag("genre", "techno")],
    }
    vocabulary = {"genre": ["techno", "house"], "mood": ["dark", "hypnotic"]}

    dialogs = {
        "dialog_import": WLImportSelectionDialog(window),
        "dialog_progress": progress,
        "dialog_journey": JourneyDialog(parent=window),
        "dialog_layer": LayerEditorDialog(service=window.collection_service, parent=window),
        "dialog_tags": TagEditorDialog(tracks, current, vocabulary, parent=window),
    }
    for name, dialog in dialogs.items():
        dialog.show()
        capture.grab(name, dialog)
        dialog.hide()


def capture_everything(app) -> Capture:
    from application.bootstrap import app_container  # noqa: PLC0415
    from domain.collections import LayerMode  # noqa: PLC0415
    from domain.query_ast import range_, tag  # noqa: PLC0415
    from services.tagging_service import TaggingService  # noqa: PLC0415
    from storage.tag_repository import SqliteTagRepository  # noqa: PLC0415
    from ui.main_window import MainWindow  # noqa: PLC0415

    db = app_container.track_repository.db
    _seed_library(db)
    TaggingService(SqliteTagRepository(db=db)).backfill_derived()
    # Si la librería no carga, las pantallas salen vacías pero iguales entre sí:
    # la comparación daría OK sin haber mirado nada.
    loaded = len(app_container.track_repository.get_all())
    if loaded != TRACK_COUNT:
        raise RuntimeError(f"La librería sintética no cargó: {loaded} de {TRACK_COUNT} pistas")

    window = MainWindow()
    window.show()

    # Una capa de cada modo: cada una lleva su color de etiqueta.
    service = window.collection_service
    collection = service.create("Peak time")
    collection = service.add_layer(collection, range_("bpm", 120, 135))
    collection = service.add_layer(collection, tag("key", "8a"), LayerMode.UNION)
    collection = service.add_layer(collection, tag("energy", "low"), LayerMode.EXCLUDE)

    capture = Capture(app)
    _capture_brand(capture)
    _capture_screens(capture, window, collection.id)
    _capture_download_states(capture)
    _capture_dialogs(capture, window)
    return capture


def update_baselines(capture: Capture) -> int:
    if capture.unstable:
        print(f"No se actualizó nada; no se estabilizaron: {capture.unstable}")
        return 1
    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    for old in BASELINE_DIR.glob("*.png"):
        old.unlink()
    for name, image in capture.images.items():
        image.save(str(BASELINE_DIR / f"{name}.png"))
    print(f"Referencias actualizadas: {len(capture.images)} en {BASELINE_DIR}")
    print("Revisá el diff de las imágenes antes de commitear.")
    return 0


def check_baselines(capture: Capture) -> int:
    from PySide6.QtGui import QImage  # noqa: PLC0415

    failures = []
    for name, image in capture.images.items():
        if name in capture.unstable:
            failures.append(f"{name}: nunca dejó de cambiar en {SETTLE_TIMEOUT_S:.0f} s")
            continue
        path = BASELINE_DIR / f"{name}.png"
        if not path.exists():
            failures.append(f"{name}: no tiene referencia")
            image.save(str(OUTPUT_DIR / f"{name}.png"))
            continue
        reason, changed = compare_images(image, QImage(str(path)))
        if reason:
            failures.append(f"{name}: {reason}")
            image.save(str(OUTPUT_DIR / f"{name}.png"))
            if changed is not None:
                _save_diff(image, changed, OUTPUT_DIR / f"{name}.diff.png")

    known = set(capture.images)
    for path in BASELINE_DIR.glob("*.png"):
        if path.stem not in known:
            failures.append(f"{path.stem}: la referencia existe pero ya no se captura")

    for failure in failures:
        print(f"  FALLA {failure}")
    if failures:
        print(f"\nFALLARON {len(failures)} de {len(capture.images)}. Capturas y diferencias en:")
        print(f"  {OUTPUT_DIR}")
        print("Si el cambio es intencional: python tools/visual_check.py --update")
        return 1
    print(f"Todo OK: {len(capture.images)} capturas iguales a la referencia.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true",
                        help="Acepta lo actual como referencia.")
    args = parser.parse_args()

    _prepare_environment()
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = QApplication(sys.argv)
    capture = capture_everything(app)
    return update_baselines(capture) if args.update else check_baselines(capture)


if __name__ == "__main__":
    code = main()
    # Sin apagado ordenado a propósito: lo que importa acá es el código de salida,
    # y los servicios globales no tienen un orden seguro de destrucción sin ventana.
    sys.stdout.flush()
    os._exit(code)
