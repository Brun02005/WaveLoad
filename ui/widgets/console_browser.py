"""
ui/widgets/console_browser.py
=============================
La lista de temas de la Consola: de acá se arrastran a los decks. Muestra la librería,
una colección, un crate o el set que vino del grafo.
"""

import json
from typing import Callable, Optional

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui.components.buttons import WLGhostButton, WLSecondaryButton
from ui.components.inputs import WLSearchInput
from ui.components.tables import WLTrackTable
from ui.theme.icons import Icons

TRACKS_MIME = "application/x-waveload-track-ids"
_ROW_HEIGHT = 36
_PAGE = 5000

SOURCE_LIBRARY = "library"
SOURCE_SET = "set"
SOURCE_COLLECTION = "collection"
SOURCE_CRATE = "crate"


def encode_track_ids(ids: list) -> QMimeData:
    mime = QMimeData()
    mime.setData(TRACKS_MIME, json.dumps([str(i) for i in ids]).encode("utf-8"))
    return mime


def decode_track_ids(mime) -> list:
    if not mime.hasFormat(TRACKS_MIME):
        return []
    try:
        return json.loads(bytes(mime.data(TRACKS_MIME)).decode("utf-8"))
    except ValueError:
        return []


class DraggableTrackTable(WLTrackTable):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setDragDropMode(WLTrackTable.DragOnly)
        self.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT)

    def startDrag(self, supported_actions):
        tracks = self.get_selected_tracks()
        if not tracks:
            return
        drag = QDrag(self)
        drag.setMimeData(encode_track_ids([t.get("id") for t in tracks]))
        drag.exec(Qt.CopyAction)


class ConsoleBrowser(QWidget):
    track_activated = Signal(dict)     # doble clic
    transition_requested = Signal(int) # en un set: de qué transición se habla
    prepare_requested = Signal(list)   # filas del set, para afinar BPM y marcar cues

    def __init__(self, library_rows: Callable[[], list], collection_service=None, parent=None):
        super().__init__(parent)
        self.library_rows = library_rows
        self.collections = collection_service
        self.set_rows: list = []
        self.setMinimumHeight(150)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.source = QComboBox()
        self.source.setMinimumWidth(200)
        self.source.currentIndexChanged.connect(self._on_source_changed)
        head.addWidget(self.source)
        self.search = WLSearchInput(placeholder="Filtrar esta lista")
        self.search.textChanged.connect(lambda text: self.table.apply_search(text))
        head.addWidget(self.search, 1)
        self.set_label = QLabel("")
        self.set_label.setObjectName("wl_caption")
        self.set_label.setVisible(False)
        head.addWidget(self.set_label)
        self.btn_previous = WLSecondaryButton("Anterior")
        self.btn_previous.setToolTip("Volver a la transición anterior del set")
        self.btn_next = WLSecondaryButton("Siguiente")
        self.btn_next.setToolTip("El tema que quedó sonando sigue, y se carga el próximo del set")
        self.btn_previous.setVisible(False)
        self.btn_next.setVisible(False)
        head.addWidget(self.btn_previous)
        head.addWidget(self.btn_next)
        self.btn_prepare = WLSecondaryButton("Preparar el set")
        self.btn_prepare.setToolTip("Afina el BPM y marca los cues automáticos de todos los temas del "
                                    "set. No pisa los cues que marcaste vos.")
        self.btn_prepare.clicked.connect(lambda: self.prepare_requested.emit(list(self.set_rows)))
        self.btn_prepare.setVisible(False)
        head.addWidget(self.btn_prepare)
        self.hint = QLabel("Arrastrá un tema a un deck, o doble clic para cargarlo en el que esté libre")
        self.hint.setObjectName("wl_caption")
        head.addWidget(self.hint)
        layout.addLayout(head)

        options = QHBoxLayout()
        options.setSpacing(12)
        self.auto_cues = QCheckBox("Marcar cues automáticos al cargar un tema que no tiene")
        self.auto_cues.setToolTip("Si el tema no tiene ningún cue, la Consola los marca sola al "
                                  "cargarlo. Los tuyos nunca se tocan.")
        options.addWidget(self.auto_cues)
        options.addStretch()
        self.prep_status = QLabel("")
        self.prep_status.setObjectName("wl_caption")
        options.addWidget(self.prep_status)
        layout.addLayout(options)

        self.table = DraggableTrackTable()
        self.table.doubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table, 1)

    # --- fuentes --------------------------------------------------------------------

    def refresh(self):
        """Vuelve a armar las opciones y la lista: pudo cambiar todo mientras no se veía."""
        current = self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        if self.set_rows:
            self.source.addItem(f"Set del grafo ({len(self.set_rows)})", (SOURCE_SET, None))
        self.source.addItem("Toda la librería", (SOURCE_LIBRARY, None))
        if self.collections is not None:
            for collection_id, name in self.collections.list_names():
                self.source.addItem(f"Colección: {name}", (SOURCE_COLLECTION, collection_id))
            for crate in self.collections.list_crates():
                self.source.addItem(f"Crate: {crate.name}", (SOURCE_CRATE, crate.id))
        index = self.source.findData(current) if current else -1
        self.source.setCurrentIndex(max(index, 0))
        self.source.blockSignals(False)
        self._on_source_changed()

    def _rows_for(self, source) -> list:
        kind, ident = source or (SOURCE_LIBRARY, None)
        rows = self.library_rows()
        if kind == SOURCE_SET:
            return self.set_rows
        if kind == SOURCE_LIBRARY or self.collections is None:
            return rows
        by_id = {r.get("id"): r for r in rows}
        if kind == SOURCE_COLLECTION:
            tracks = self.collections.page(self.collections.get(ident), page_size=_PAGE).tracks
        else:
            tracks = self.collections.crate_tracks(self.collections.get_crate(ident))
        return [by_id[str(t.id)] for t in tracks if str(t.id) in by_id]

    def _on_source_changed(self, *_):
        source = self.source.currentData()
        in_set = bool(source) and source[0] == SOURCE_SET
        self.table.setSortingEnabled(False)
        # En un set el orden es el del set: ordenar la tabla lo escondería.
        self.table.model().sort(-1)
        self.table.set_tracks(list(self._rows_for(source)))
        self.table.setSortingEnabled(not in_set)
        for widget in (self.set_label, self.btn_previous, self.btn_next, self.btn_prepare):
            widget.setVisible(in_set)
        self.hint.setVisible(not in_set)

    # --- set ------------------------------------------------------------------------

    def show_set(self, rows: list):
        self.set_rows = list(rows)
        self.refresh()
        self.source.setCurrentIndex(0)

    def show_transition(self, index: int, total: int, title_out: str, title_in: str):
        self.set_label.setText(f"Transición {index + 1} de {total}")
        self.set_label.setToolTip(f"{title_out} a {title_in}")
        self.btn_previous.setEnabled(index > 0)
        self.btn_next.setEnabled(index < total - 1)
        # Marca en la lista el tema del que se está saliendo.
        source = self.source.currentData()
        if source and source[0] == SOURCE_SET:
            self.table.selectRow(index)

    def show_prep_progress(self, done: int, total: int):
        self.btn_prepare.setEnabled(not total)
        self.prep_status.setText(f"Preparando {done} de {total}…" if total else "")

    def _on_double_click(self, index):
        row = index.data(Qt.UserRole) or {}
        source = self.source.currentData()
        if source and source[0] == SOURCE_SET:
            position = next((i for i, r in enumerate(self.set_rows) if r.get("id") == row.get("id")), None)
            if position is not None:
                self.transition_requested.emit(position)
            return
        if row:
            self.track_activated.emit(row)
