"""
ui/workspaces/tracklist_workspace.py
====================================
Pegás el enlace de un set (YouTube, SoundCloud, Mixcloud o 1001Tracklists) y ves
todos los temas que sonaron: cuáles ya tenés, y los que no, para escucharlos y
bajarlos ahí mismo.

La lógica vive en ``services/tracklist_service.py`` (de dónde sale la lista) y en
``services/set_recognition_service.py`` (identificar escuchando).
"""

from typing import Callable, Optional

from PySide6.QtCore import Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from services import set_recognition_service
from services.set_recognition_service import SetRecognitionService
from services.tracklist_service import (
    FROM_LISTENING, SOURCE_LABELS, Tracklist, TracklistService, find_in_library, find_online,
    format_time, library_index,
)
from ui.components.buttons import WLGhostButton, WLIconButton, WLPrimaryButton, WLSecondaryButton
from ui.components.empty_state import WLEmptyState
from ui.components.library_picker import ElidedLabel
from ui.theme.colors import (
    ACCENT, BORDER_SUBTLE, HOVER_SOFT, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY,
)
from ui.theme.icons import Icons
from ui.workspaces.base_workspace import BaseWorkspace
from workers.tracklist_worker import LookupWorker, RecognitionWorker, TracklistWorker

PLACEHOLDER = "Pegá el enlace del set: YouTube, SoundCloud, Mixcloud o 1001Tracklists"
LISTEN_TOOLTIP = (
    "Toma un pedazo del audio por minuto y lo identifica con Shazam. Un set de dos horas "
    "tarda unos minutos. Los IDs y edits sin publicar no aparecen."
)
# Pocas búsquedas a la vez en YouTube: son de a una por clic, o en tanda al bajar todo.
LOOKUP_THREADS = 3


def _duration_text(seconds) -> str:
    return format_time(int(seconds)) if seconds else ""


def _joined(*parts) -> str:
    return "  ·  ".join(str(p) for p in parts if p)


class _TrackRow(QFrame):
    """Un tema del set: número, minuto, nombre, y lo que se puede hacer con él."""
    play_clicked = Signal()
    download_clicked = Signal()

    STATES = {
        "available": "Descargar",
        "searching": "Buscando…",
        "queued": "En cola",
        "owned": "En tu librería",
        "missing": "No lo encontré",
        "unknown": "Sin identificar",
    }

    def __init__(self, entry, owned: Optional[dict], parent=None):
        super().__init__(parent)
        self.entry = entry
        self.library_row = owned
        self.online = None          # Recommendation, una vez buscado
        self.state = ""
        self.setObjectName("wl_tracklistRow")
        self.setStyleSheet(
            f"QFrame#wl_tracklistRow {{ border-radius: 8px; }}"
            f"QFrame#wl_tracklistRow:hover {{ background-color: {HOVER_SOFT}; }}"
        )
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 5, 8, 5)
        h.setSpacing(10)

        number = QLabel(f"{entry.position:02d}")
        number.setFixedWidth(24)
        number.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        h.addWidget(number)

        time = QLabel(format_time(entry.start))
        time.setFixedWidth(52)
        time.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        h.addWidget(time)

        self.play_btn = WLIconButton(Icons.PLAY, tooltip="Escuchar", size=30, icon_px=14)
        self.play_btn.clicked.connect(self.play_clicked.emit)
        h.addWidget(self.play_btn)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title_label = ElidedLabel(entry.title)
        self.detail_label = ElidedLabel(_joined(entry.artist, entry.label))
        self.detail_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        texts.addWidget(self.title_label)
        texts.addWidget(self.detail_label)
        h.addLayout(texts, 1)

        self.action_btn = WLGhostButton("Descargar", icon=Icons.DOWNLOAD)
        self._download_icon = self.action_btn.icon()
        self.action_btn.clicked.connect(self.download_clicked.emit)
        h.addWidget(self.action_btn)

        if entry.is_id:
            self.set_state("unknown")
        elif owned is not None:
            self.set_state("owned")
        else:
            self.set_state("available")

    def set_state(self, state: str):
        self.state = state
        self.action_btn.setText(self.STATES[state])
        self.action_btn.setEnabled(state == "available")
        self.action_btn.setIcon(self._download_icon if state == "available" else QIcon())
        self.play_btn.setEnabled(state not in ("unknown", "missing", "searching"))
        dim = state in ("unknown", "missing")
        self.title_label.setStyleSheet(
            f"color: {TEXT_SECONDARY if dim else TEXT_PRIMARY}; font-size: 13px;"
        )
        if state == "owned":
            self.action_btn.setStyleSheet(f"color: {ACCENT};")
        else:
            self.action_btn.setStyleSheet("")


class PasteDialog(QDialog):
    """Para pegar un tracklist copiado de cualquier lado, una línea por tema."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Pegar tracklist")
        self.resize(560, 440)
        v = QVBoxLayout(self)
        hint = QLabel("Una línea por tema, como \"Artista - Tema\". Puede llevar número, "
                      "minuto y sello: \"03. [12:30] Artista - Tema [SELLO]\".")
        hint.setWordWrap(True)
        hint.setObjectName("wl_caption")
        v.addWidget(hint)
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("Nombre del set (opcional)")
        v.addWidget(self.title_input)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("00:00 Artista - Tema\n04:30 Otro artista - Otro tema\n…")
        v.addWidget(self.text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Ver temas")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)


class TracklistWorkspace(BaseWorkspace):
    # [(url, título)] para sumar a la cola de Descargas
    download_requested = Signal(list)

    def __init__(self, library_rows: Callable[[], list], audio_player=None,
                 service: Optional[TracklistService] = None,
                 recognition: Optional[SetRecognitionService] = None,
                 find: Callable = find_online, parent=None):
        super().__init__(parent)
        self.library_rows = library_rows
        self.audio = audio_player
        self.service = service or TracklistService()
        self.recognition = recognition or SetRecognitionService()
        self._find = find
        self.tracklist: Optional[Tracklist] = None
        self._token = 0
        self._workers: set = set()
        self._recognizer: Optional[RecognitionWorker] = None
        self._lookup_pool = QThreadPool(self)
        self._lookup_pool.setMaxThreadCount(LOOKUP_THREADS)
        self._pending_action: dict = {}     # posición → "play" o "download"
        self._build_ui()
        if self.audio is not None:
            self.audio.playback_started.connect(lambda *_: self._sync_play_buttons())
            self.audio.playback_paused.connect(self._sync_play_buttons)
            self.audio.playback_stopped.connect(self._sync_play_buttons)

    # --- construcción ---------------------------------------------------------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 14, 24, 0)
        layout.setSpacing(12)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText(PLACEHOLDER)
        self.url_input.setClearButtonEnabled(True)
        self.url_input.setFixedHeight(40)
        self.url_input.returnPressed.connect(self.analyze)
        bar.addWidget(self.url_input, 1)
        self.analyze_btn = WLPrimaryButton("Ver tracklist", icon=Icons.SEARCH)
        self.analyze_btn.clicked.connect(self.analyze)
        bar.addWidget(self.analyze_btn)
        self.paste_btn = WLSecondaryButton("Pegar tracklist", icon=Icons.PASTE)
        self.paste_btn.setToolTip("Si ya tenés la lista en texto, por ejemplo copiada de 1001Tracklists")
        self.paste_btn.clicked.connect(self.paste_tracklist)
        bar.addWidget(self.paste_btn)
        layout.addLayout(bar)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.page_empty = WLEmptyState(
            Icons.TRACKLIST, "¿Qué temas pasó?",
            "Pegá el enlace de un set y te muestro los temas que sonaron: de 1001Tracklists, "
            "de los capítulos, de la descripción o de los comentarios. Si no hay lista en "
            "ningún lado, los identifico escuchando el audio.",
            text_width=460,
        )
        self.stack.addWidget(self.page_empty)

        self.page_loading = WLEmptyState(Icons.TRACKLIST, "Buscando el tracklist…", "")
        self.stack.addWidget(self.page_loading)

        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        v.addWidget(self._build_header())

        self.note_label = QLabel()
        self.note_label.setObjectName("wl_caption")
        self.note_label.setWordWrap(True)
        self.note_label.setContentsMargins(8, 0, 8, 0)
        v.addWidget(self.note_label)

        self.listen_bar = self._build_listen_bar()
        v.addWidget(self.listen_bar)

        self.candidates_box = QWidget()
        self.candidates_layout = QVBoxLayout(self.candidates_box)
        self.candidates_layout.setContentsMargins(0, 0, 0, 0)
        self.candidates_layout.setSpacing(0)
        v.addWidget(self.candidates_box)

        rows_holder = QWidget()
        self.rows = QVBoxLayout(rows_holder)
        self.rows.setContentsMargins(0, 0, 8, 0)
        self.rows.setSpacing(0)
        outer = QWidget()
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(rows_holder)
        outer_layout.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(outer)
        v.addWidget(area, 1)
        self.stack.addWidget(page)
        self.page_results = page

    def _build_header(self) -> QWidget:
        card = QFrame()
        card.setObjectName("wl_tracklistHeader")
        card.setStyleSheet(
            f"QFrame#wl_tracklistHeader {{ border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
        )
        h = QHBoxLayout(card)
        h.setContentsMargins(16, 10, 12, 10)
        h.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.set_title = ElidedLabel("")
        self.set_title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 15px; font-weight: 600;")
        self.set_detail = ElidedLabel("")
        self.set_detail.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        texts.addWidget(self.set_title)
        texts.addWidget(self.set_detail)
        h.addLayout(texts, 1)

        self.open_btn = WLIconButton(Icons.EXPORT, tooltip="Abrir el set en el navegador", size=32)
        self.open_btn.clicked.connect(self._open_set)
        h.addWidget(self.open_btn)
        self.copy_btn = WLGhostButton("Copiar", icon=Icons.DUPLICATE)
        self.copy_btn.setToolTip("Copia la lista como texto")
        self.copy_btn.clicked.connect(self.copy_tracklist)
        h.addWidget(self.copy_btn)
        self.download_all_btn = WLSecondaryButton("Descargar los que faltan", icon=Icons.DOWNLOAD)
        self.download_all_btn.clicked.connect(self.download_missing)
        h.addWidget(self.download_all_btn)
        self.listen_btn = WLSecondaryButton("Identificar escuchando", icon=Icons.VOLUME)
        self.listen_btn.setToolTip(LISTEN_TOOLTIP)
        self.listen_btn.clicked.connect(self.listen)
        h.addWidget(self.listen_btn)
        return card

    def _build_listen_bar(self) -> QWidget:
        bar = QWidget()
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 0, 8, 0)
        self.listen_label = QLabel()
        self.listen_label.setStyleSheet(f"color: {ACCENT}; font-size: 12px;")
        h.addWidget(self.listen_label, 1)
        self.listen_cancel = WLGhostButton("Detener", icon=Icons.CANCEL)
        self.listen_cancel.clicked.connect(self.stop_listening)
        h.addWidget(self.listen_cancel)
        bar.setVisible(False)
        return bar

    # --- pedir el tracklist ----------------------------------------------------------

    def activate(self):
        """La librería pudo cambiar mientras no se veía esta pantalla."""
        index = library_index(self.library_rows())
        for row in self.row_widgets():
            owned = find_in_library(row.entry, index)
            if owned is not None and row.state in ("available", "missing"):
                row.library_row = owned
                row.set_state("owned")
            elif owned is None and row.state == "owned" and row.online is None:
                row.library_row = None
                row.set_state("available")
        self._update_download_all()

    def deactivate(self):
        pass  # lo que está corriendo sigue: escuchar un set lleva minutos

    def analyze(self, url: Optional[str] = None, force: bool = False):
        url = (url if isinstance(url, str) else self.url_input.text()).strip()
        if not url:
            self.url_input.setFocus()
            return
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        self.url_input.setText(url)
        self.stop_listening()
        self._token += 1
        self.page_loading.title_label.setText("Buscando el tracklist…")
        self.page_loading.subtitle_label.setText("")
        self.stack.setCurrentWidget(self.page_loading)
        self.analyze_btn.setEnabled(False)
        worker = TracklistWorker(self.service, self._token, url, force)
        worker.signals.progress.connect(self._on_progress)
        worker.signals.finished.connect(self._on_tracklist)
        self._keep(worker)
        QThreadPool.globalInstance().start(worker)

    def _on_progress(self, token: int, text: str):
        if token == self._token:
            self.page_loading.subtitle_label.setText(text)

    def _on_tracklist(self, token: int, tracklist, error: str):
        if token != self._token:
            return
        self.analyze_btn.setEnabled(True)
        if error or tracklist is None:
            self.page_loading.title_label.setText("No pude leer ese enlace")
            self.page_loading.subtitle_label.setText(error or "Probá con otro.")
            return
        self._show(tracklist)

    def paste_tracklist(self):
        dialog = PasteDialog(self)
        if self.tracklist is not None and self.tracklist.title:
            dialog.title_input.setText(self.tracklist.title)
        if dialog.exec() != QDialog.Accepted:
            return
        url = self.tracklist.url if self.tracklist else ""
        pasted = self.service.from_text(dialog.text.toPlainText(),
                                        dialog.title_input.text().strip() or "Tracklist pegado", url)
        if self.tracklist is not None and pasted.found:
            pasted.duration = self.tracklist.duration
            pasted.uploader = self.tracklist.uploader
            pasted.listenable = self.tracklist.listenable
        self.stop_listening()
        self._token += 1
        self._show(pasted)

    # --- mostrar ---------------------------------------------------------------------

    def _show(self, tracklist: Tracklist):
        self.tracklist = tracklist
        self.stack.setCurrentWidget(self.page_results)
        self.set_title.set_full_text(tracklist.title or tracklist.url or "Tracklist")
        found = _joined(
            f"{len(tracklist.entries)} temas" if tracklist.found else "",
            f"sacado de {SOURCE_LABELS[tracklist.source]}" if tracklist.source else "",
        )
        self.set_detail.set_full_text(_joined(tracklist.uploader, _duration_text(tracklist.duration), found))
        self.note_label.setText(tracklist.note)
        self.note_label.setVisible(bool(tracklist.note))
        self.open_btn.setEnabled(bool(tracklist.url))
        self.copy_btn.setEnabled(tracklist.found)
        self.listen_btn.setVisible(tracklist.listenable)
        self.listen_btn.setEnabled(set_recognition_service.is_available())
        if not set_recognition_service.is_available():
            self.listen_btn.setToolTip("Falta instalar shazamio (pip install shazamio).")
        self._fill_candidates(tracklist.candidates)
        self._fill_rows(tracklist.entries)

    def _fill_candidates(self, candidates: list):
        self._clear(self.candidates_layout)
        self.candidates_box.setVisible(bool(candidates))
        if not candidates:
            return
        title = QLabel("Parecidos en 1001Tracklists")
        title.setObjectName("wl_sectionTitle")
        title.setContentsMargins(8, 4, 8, 2)
        self.candidates_layout.addWidget(title)
        for name, url in candidates:
            row = QHBoxLayout()
            row.setContentsMargins(8, 0, 8, 0)
            label = ElidedLabel(name)
            label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
            row.addWidget(label, 1)
            button = WLGhostButton("Abrir", icon=Icons.EXPORT)
            button.clicked.connect(lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            row.addWidget(button)
            holder = QWidget()
            holder.setLayout(row)
            self.candidates_layout.addWidget(holder)

    def _fill_rows(self, entries: list):
        self._clear(self.rows)
        index = library_index(self.library_rows())
        for entry in entries:
            row = _TrackRow(entry, find_in_library(entry, index))
            row.play_clicked.connect(lambda r=row: self._play(r))
            row.download_clicked.connect(lambda r=row: self._download(r))
            self.rows.addWidget(row)
        self._update_download_all()
        self._sync_play_buttons()

    @staticmethod
    def _clear(layout):
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def row_widgets(self) -> list:
        return [self.rows.itemAt(i).widget() for i in range(self.rows.count())
                if isinstance(self.rows.itemAt(i).widget(), _TrackRow)]

    def _update_download_all(self):
        missing = [r for r in self.row_widgets() if r.state == "available"]
        self.download_all_btn.setVisible(bool(self.row_widgets()))
        self.download_all_btn.setEnabled(bool(missing))
        self.download_all_btn.setText(
            f"Descargar los que faltan ({len(missing)})" if missing else "No falta ninguno"
        )

    # --- escuchar y bajar ------------------------------------------------------------

    def _play(self, row: _TrackRow):
        if self.audio is None:
            return
        lib = row.library_row
        if lib and lib.get("path") and not lib.get("missing"):
            artist = lib.get("artist")
            self.audio.toggle_play_pause_for(lib["path"], True, lib.get("title", ""),
                                             "" if artist == "—" else artist or "")
            return
        if row.online is not None:
            self.audio.toggle_play_pause_for(row.online.url, False, row.entry.title, row.entry.artist)
            return
        self._lookup(row, "play")

    def _download(self, row: _TrackRow):
        if row.online is not None:
            self._queue([row])
        else:
            self._lookup(row, "download")

    def download_missing(self):
        rows = [r for r in self.row_widgets() if r.state == "available"]
        ready = [r for r in rows if r.online is not None]
        if ready:
            self._queue(ready)
        for row in rows:
            if row.online is None:
                self._lookup(row, "download")
        self._update_download_all()

    def _lookup(self, row: _TrackRow, action: str):
        position = row.entry.position
        if position in self._pending_action:
            if action == "download":
                self._pending_action[position] = "download"
            return
        self._pending_action[position] = action
        previous = row.state
        row.set_state("searching")
        row.setProperty("previous_state", previous)
        worker = LookupWorker(self._find, position, row.entry)
        worker.signals.finished.connect(self._on_lookup)
        self._keep(worker)
        self._lookup_pool.start(worker)

    def _on_lookup(self, position: int, found):
        action = self._pending_action.pop(position, None)
        row = next((r for r in self.row_widgets() if r.entry.position == position), None)
        if row is None or action is None:
            return
        if found is None:
            row.set_state("missing")
            self._update_download_all()
            return
        row.online = found
        row.set_state(row.property("previous_state") or "available")
        if action == "download":
            self._queue([row])
        elif self.audio is not None:
            self.audio.toggle_play_pause_for(found.url, False, row.entry.title, row.entry.artist)
        self._update_download_all()

    def _queue(self, rows: list):
        pairs = []
        for row in rows:
            if row.state != "available" or row.online is None:
                continue
            row.set_state("queued")
            pairs.append((row.online.url, row.entry.name))
        if pairs:
            self.download_requested.emit(pairs)
        self._update_download_all()

    def on_track_added(self, track: dict):
        """Terminó una descarga: si salió de esta lista, se marca."""
        index = library_index([track])
        for row in self.row_widgets():
            same_url = row.online is not None and row.online.url == track.get("source_url")
            if same_url or (row.state in ("available", "queued") and find_in_library(row.entry, index)):
                row.library_row = track
                row.set_state("owned")
        self._update_download_all()

    def on_downloads_settled(self):
        """La cola terminó: lo que sigue "En cola" no llegó, y se puede volver a pedir."""
        for row in self.row_widgets():
            if row.state == "queued":
                row.set_state("available")
        self._update_download_all()

    # --- identificar escuchando ------------------------------------------------------

    def listen(self):
        if self.tracklist is None or not self.tracklist.listenable or self._recognizer is not None:
            return
        self._token += 1
        worker = RecognitionWorker(self.recognition, self._token, self.tracklist.url,
                                   self.tracklist.duration)
        worker.signals.progress.connect(self._on_listen_progress)
        worker.signals.finished.connect(self._on_listen_finished)
        self._recognizer = worker
        self._keep(worker)
        self.listen_btn.setEnabled(False)
        self.listen_label.setText("Escuchando el set…")
        self.listen_bar.setVisible(True)
        QThreadPool.globalInstance().start(worker)

    def stop_listening(self):
        if self._recognizer is not None:
            self._recognizer.cancel()
            self.listen_label.setText("Deteniendo…")

    def _listened(self, entries: list) -> Tracklist:
        base = self.tracklist
        return Tracklist(base.url, base.title, base.uploader, base.duration, FROM_LISTENING,
                         list(entries), listenable=True)

    def _on_listen_progress(self, token: int, done: int, total: int, entries: list):
        if token != self._token:
            return
        self.listen_label.setText(
            f"Escuchando el set: {done} de {total} pedazos, {len(entries)} temas hasta ahora"
        )
        if entries and len(entries) != len(self.row_widgets()):
            listened = self._listened(entries)
            listened.note = ""
            self._show(listened)
            self.listen_btn.setEnabled(False)

    def _on_listen_finished(self, token: int, entries: list, error: str):
        self._recognizer = None
        self.listen_bar.setVisible(False)
        self.listen_btn.setEnabled(set_recognition_service.is_available())
        if token != self._token or self.tracklist is None:
            return
        if error:
            self.note_label.setText(f"No pude escuchar el set: {error}")
            self.note_label.setVisible(True)
            return
        if not entries:
            self.note_label.setText("Escuchando no reconocí ningún tema. Puede ser un set de "
                                    "temas sin publicar, o que Shazam no respondió.")
            self.note_label.setVisible(True)
            return
        listened = self._listened(entries)
        listened.note = ("Identificado escuchando un pedazo por minuto: puede faltar algún "
                         "tema corto, y los IDs no aparecen.")
        self._show(listened)

    # --- varios ----------------------------------------------------------------------

    def copy_tracklist(self):
        if self.tracklist is not None and self.tracklist.found:
            QGuiApplication.clipboard().setText(self.tracklist.as_text())
            self.copy_btn.setText("Copiado")

    def _open_set(self):
        if self.tracklist is not None and self.tracklist.url:
            QDesktopServices.openUrl(QUrl(self.tracklist.url))

    def _keep(self, worker):
        """Una referencia mientras corre: si no, Python lo puede borrar antes de avisar."""
        self._workers.add(worker)
        worker.signals.finished.connect(lambda *_, w=worker: self._workers.discard(w))

    def _sync_play_buttons(self):
        """Sólo el botón de lo que está sonando muestra pausa."""
        current = self.audio.current_key() if self.audio else None
        playing = bool(self.audio and self.audio.is_playing())
        for row in self.row_widgets():
            keys = {(row.library_row or {}).get("path"), row.online.url if row.online else None}
            on = playing and current is not None and current in keys
            row.play_btn.set_icon(Icons.PAUSE if on else Icons.PLAY, ACCENT if on else None)
