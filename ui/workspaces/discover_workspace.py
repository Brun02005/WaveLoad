"""
ui/workspaces/discover_workspace.py
===================================
Elegís una canción y ves dos cosas: con qué mezcla de lo que ya tenés, y qué temas
nuevos hay para escuchar y bajar ahí mismo.
"""

from typing import Callable, Optional

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from services.compatibility_service import CompatibilityService, describe_match
from services.recommendation_service import (
    RecommendationService, SOUNDCLOUD, Seed, YOUTUBE, not_owned,
)
from services.stream_analysis_service import StreamAnalysisService
from ui.components.buttons import WLGhostButton, WLIconButton
from ui.components.empty_state import WLEmptyState
from ui.components.library_picker import ElidedLabel, LibraryPicker
from ui.components.tables import camelot_qcolors
from ui.theme.colors import (
    ACCENT, BORDER_SUBTLE, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY,
)
from ui.theme.icons import Icons
from ui.workspaces.base_workspace import BaseWorkspace
from workers.recommendation_worker import RecommendationWorker
from workers.stream_analysis_worker import StreamAnalysisWorker

SECTIONS = {
    YOUTUBE: ("Relacionadas en YouTube", "La radio de YouTube para este tema."),
    SOUNDCLOUD: ("Versiones y más en SoundCloud",
                 "Edits, remixes y otros temas del artista. Suelen bajar en calidad baja."),
}
SPOTIFY_NOTE = (
    "Spotify no le da recomendaciones a apps nuevas. Un enlace de Spotify pegado en "
    "Descargas sí funciona."
)
HOVER_BG = "rgba(255, 255, 255, 0.04)"
# Pocos a la vez: cada uno baja un pedazo de audio, y esto corre de fondo.
ANALYSIS_THREADS = 2


def _duration_text(seconds) -> str:
    """Acepta lo que venga de la fuente o de la tabla: segundos, en número o en texto."""
    try:
        seconds = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds else ""


def _joined(*parts) -> str:
    return "  ·  ".join(str(p) for p in parts if p and p != "—")


class _Row(QFrame):
    """Una fila: botón de escuchar, chip opcional, título y detalle, acción opcional."""
    clicked = Signal()

    def __init__(self, title: str, detail: str, camelot: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("wl_discoverRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(
            f"QFrame#wl_discoverRow {{ border-radius: 8px; }}"
            f"QFrame#wl_discoverRow:hover {{ background-color: {HOVER_BG}; }}"
        )
        self.layout_ = QHBoxLayout(self)
        self.layout_.setContentsMargins(8, 6, 8, 6)
        self.layout_.setSpacing(10)

        self.play_btn = WLIconButton(Icons.PLAY, tooltip="Escuchar", size=30, icon_px=14)
        self.layout_.addWidget(self.play_btn)

        self.chip = QLabel()
        self.chip.setAlignment(Qt.AlignCenter)
        self.chip.setFixedSize(38, 20)
        self.layout_.addWidget(self.chip)
        self.set_camelot(camelot)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title_label = ElidedLabel(title)
        self.title_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13px;")
        self.detail_label = ElidedLabel(detail)
        self.detail_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        texts.addWidget(self.title_label)
        texts.addWidget(self.detail_label)
        self.layout_.addLayout(texts, 1)

        self.mix_btn = WLIconButton(Icons.CONSOLE, tooltip="Probar la transición en la Consola",
                                    size=30, icon_px=16)
        self.layout_.addWidget(self.mix_btn)

    def set_camelot(self, camelot: str):
        known = bool(camelot and camelot != "—")
        self.chip.setVisible(known)
        if known:
            bg, fg = camelot_qcolors(camelot)
            self.chip.setText(camelot)
            self.chip.setStyleSheet(
                f"background-color: {bg.name()}; color: {fg.name()}; border-radius: 10px; "
                "font-weight: 600; font-size: 11px;"
            )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _OnlineRow(_Row):
    """Un tema que no tenés. Sigue en la lista después de bajarlo, marcado."""
    download_clicked = Signal()

    def __init__(self, recommendation, parent=None):
        super().__init__(recommendation.title,
                         _joined(recommendation.artist, _duration_text(recommendation.duration)),
                         parent=parent)
        self.recommendation = recommendation
        self.state = "available"
        self._base_detail = _joined(recommendation.artist, _duration_text(recommendation.duration))
        self.setToolTip("Clic para escuchar")
        self.mixes = True
        self.download_btn = WLGhostButton("Descargar", icon=Icons.DOWNLOAD)
        self._download_icon = self.download_btn.icon()
        self.download_btn.clicked.connect(self.download_clicked.emit)
        self.layout_.addWidget(self.download_btn)

    def show_analyzing(self):
        self.detail_label.set_full_text(_joined(self._base_detail, "analizando…"))

    def show_analysis(self, result, relation: str, mixes: bool):
        """BPM, tono y cómo le queda a la canción elegida, sin haberlo bajado."""
        self.set_camelot(result.key_camelot if result else "")
        self.mixes = mixes
        # Lo que mezcla resalta; el resto se puede escuchar igual.
        self.title_label.setStyleSheet(
            f"color: {TEXT_PRIMARY if mixes else TEXT_SECONDARY}; font-size: 13px;"
        )
        if result is None:
            self.detail_label.set_full_text(self._base_detail)
            return
        self.detail_label.set_full_text(_joined(self._base_detail, f"{result.bpm:.0f} BPM", relation))

    def set_state(self, state: str):
        self.state = state
        textos = {"available": "Descargar", "queued": "En cola", "owned": "En tu librería"}
        self.download_btn.setText(textos[state])
        self.download_btn.setEnabled(state == "available")
        self.download_btn.setIcon(self._download_icon if state == "available" else QIcon())


class _Section(QWidget):
    """Título, explicación y filas de una fuente; el estado de la búsqueda se ve acá,
    así una fuente caída no tapa los resultados de la otra."""
    retry_requested = Signal()

    def __init__(self, title: str, caption: str, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 8, 0)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("wl_sectionTitle")
        head.addWidget(self.title_label)
        head.addStretch()
        self.retry_btn = WLGhostButton("Reintentar", icon=Icons.REFRESH)
        self.retry_btn.setVisible(False)
        self.retry_btn.clicked.connect(self.retry_requested.emit)
        head.addWidget(self.retry_btn)
        layout.addLayout(head)

        self.caption = QLabel(caption)
        self.caption.setObjectName("wl_caption")
        self.caption.setWordWrap(True)
        self.caption.setContentsMargins(8, 0, 8, 6)
        layout.addWidget(self.caption)
        self._base_caption = caption

        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        layout.addLayout(self.rows)

    def clear(self):
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def add_row(self, row: QWidget):
        self.rows.addWidget(row)

    def row_widgets(self) -> list:
        return [self.rows.itemAt(i).widget() for i in range(self.rows.count())]

    def set_message(self, text: str = "", retry: bool = False):
        self.caption.setText(text or self._base_caption)
        self.retry_btn.setVisible(retry)


class DiscoverWorkspace(BaseWorkspace):
    # [(url, título)] para sumar a la cola de Descargas
    download_requested = Signal(list)
    # La canción elegida y la otra, para probar la transición en la Consola
    mix_requested = Signal(dict, dict)

    def __init__(self, service: RecommendationService, library_rows: Callable[[], list],
                 audio_player=None, parent=None, stream_analysis=None):
        super().__init__(parent)
        self.service = service
        self.stream_analysis = stream_analysis or StreamAnalysisService()
        self._analysis_pool = QThreadPool(self)
        self._analysis_pool.setMaxThreadCount(ANALYSIS_THREADS)
        self._analysis_workers = set()   # urls en curso
        self.library_rows = library_rows
        self.audio = audio_player
        self.seed_row: Optional[dict] = None
        self._token = 0
        self._workers = set()
        self._analysis_refs: list = []
        self._play_buttons: dict = {}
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

        self.picker = LibraryPicker()
        self.picker.picked.connect(self.set_seed)
        layout.addWidget(self.picker)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.page_empty = WLEmptyState(
            Icons.DISCOVER, "Elegí una canción",
            "Te muestro con qué mezcla de lo que ya tenés y qué temas nuevos hay en "
            "YouTube y SoundCloud. También podés llegar acá con clic derecho sobre una "
            "pista: Buscar parecidas.",
        )
        self.stack.addWidget(self.page_empty)

        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(12)
        page_layout.addWidget(self._build_seed_card())

        columns = QHBoxLayout()
        columns.setSpacing(16)
        self.library_section = _Section("De tu librería", "")
        self.section_youtube = _Section(*SECTIONS[YOUTUBE])
        self.section_soundcloud = _Section(*SECTIONS[SOUNDCLOUD])
        self.section_youtube.retry_requested.connect(lambda: self._search(YOUTUBE, force=True))
        self.section_soundcloud.retry_requested.connect(lambda: self._search(SOUNDCLOUD, force=True))
        self.sections = {YOUTUBE: self.section_youtube, SOUNDCLOUD: self.section_soundcloud}

        columns.addWidget(self._scrolling(self.library_section), 1)
        online = QWidget()
        online_layout = QVBoxLayout(online)
        online_layout.setContentsMargins(0, 0, 0, 0)
        online_layout.setSpacing(20)
        online_layout.addWidget(self.section_youtube)
        online_layout.addWidget(self.section_soundcloud)
        note = QLabel(SPOTIFY_NOTE)
        note.setObjectName("wl_caption")
        note.setWordWrap(True)
        note.setContentsMargins(8, 0, 8, 12)
        online_layout.addWidget(note)
        columns.addWidget(self._scrolling(online), 1)
        page_layout.addLayout(columns, 1)
        self.stack.addWidget(page)
        self.page_results = page

    def _build_seed_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("wl_discoverSeed")
        card.setStyleSheet(
            f"QFrame#wl_discoverSeed {{ border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
        )
        h = QHBoxLayout(card)
        h.setContentsMargins(12, 10, 16, 10)
        h.setSpacing(12)
        self.seed_play = WLIconButton(Icons.PLAY, tooltip="Escuchar", size=36, icon_px=16)
        self.seed_play.clicked.connect(lambda: self._play_library(self.seed_row))
        h.addWidget(self.seed_play)
        self.seed_chip = QLabel()
        self.seed_chip.setAlignment(Qt.AlignCenter)
        self.seed_chip.setFixedSize(42, 22)
        h.addWidget(self.seed_chip)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.seed_title = ElidedLabel("")
        self.seed_title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 15px; font-weight: 600;")
        self.seed_detail = ElidedLabel("")
        self.seed_detail.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        texts.addWidget(self.seed_title)
        texts.addWidget(self.seed_detail)
        h.addLayout(texts, 1)
        return card

    @staticmethod
    def _scrolling(content: QWidget) -> QScrollArea:
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(0, 0, 8, 0)
        v.addWidget(content)
        v.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(holder)
        return area

    # --- elegir la canción -----------------------------------------------------------

    def activate(self):
        """La librería pudo cambiar mientras no se veía esta pantalla."""
        self.picker.refresh(self.library_rows())
        if self.seed_row is not None:
            self._fill_library_section()
            self._sync_play_buttons()
            self._analyze_rows()

    def deactivate(self):
        """Lo que no se está viendo no se sigue bajando; al volver se retoma."""
        self._drop_pending_analysis()

    def _drop_pending_analysis(self):
        """Cancela lo que no empezó. Lo que ya está corriendo termina y queda guardado."""
        self._analysis_pool.clear()
        self._analysis_workers.clear()

    def set_seed(self, row: dict):
        self.seed_row = row
        self.picker.set_current(row)
        self._token += 1
        self._drop_pending_analysis()
        self.stack.setCurrentWidget(self.page_results)

        camelot = row.get("key")
        if camelot and camelot != "—":
            bg, fg = camelot_qcolors(camelot)
            self.seed_chip.setText(camelot)
            self.seed_chip.setStyleSheet(
                f"background-color: {bg.name()}; color: {fg.name()}; border-radius: 11px; "
                "font-weight: 600; font-size: 12px;"
            )
        self.seed_chip.setVisible(bool(camelot and camelot != "—"))
        self.seed_title.set_full_text(row.get("title") or "")
        bpm = row.get("bpm")
        self.seed_detail.set_full_text(_joined(
            row.get("artist"), f"{bpm} BPM" if bpm and bpm != "—" else "",
            _duration_text(row.get("duration")),
        ))
        self.seed_play.setEnabled(bool(row.get("path")) and not row.get("missing"))

        self._fill_library_section()
        self._search(YOUTUBE)
        self._search(SOUNDCLOUD)
        self._sync_play_buttons()

    # --- de tu librería --------------------------------------------------------------

    def _fill_library_section(self):
        section = self.library_section
        section.clear()
        self._forget_play_buttons(prefix="library")
        row = self.seed_row
        if row.get("key") in (None, "—"):
            section.set_message("Esta pista todavía no está analizada: sin tono y BPM no "
                                "hay con qué compararla.")
            return
        rows = self.library_rows()
        by_id = {r.get("id"): r for r in rows}
        compatibles = CompatibilityService.find_compatible(row, rows)
        if not compatibles:
            section.set_message("Nada de tu librería mezcla bien con esta por tono y BPM.")
            return
        section.set_message("Mezclan por tono y BPM. Clic en una para seguir desde ahí.")
        for c in compatibles:
            target = by_id.get(c.id)
            bpm = f"{round(c.bpm)} BPM" if c.bpm else ""
            item = _Row(c.title, _joined(c.artist, c.relation, bpm), c.key_camelot)
            item.setToolTip("Clic para buscar desde esta pista")
            if target:
                item.clicked.connect(lambda t=target: self.set_seed(t))
                item.play_btn.clicked.connect(lambda _=False, t=target: self._play_library(t))
                item.play_btn.setEnabled(bool(target.get("path")) and not target.get("missing"))
                item.mix_btn.setEnabled(bool(target.get("path")) and not target.get("missing"))
                item.mix_btn.clicked.connect(
                    lambda _=False, t=target: self.mix_requested.emit(self.seed_row, t)
                )
                self._remember_play_button(target.get("path"), item.play_btn, "library")
            section.add_row(item)

    # --- de internet -----------------------------------------------------------------

    def _search(self, source: str, force: bool = False):
        section = self.sections[source]
        section.clear()
        self._forget_play_buttons(prefix=source)
        section.set_message("Buscando…")
        worker = RecommendationWorker(self.service, self._token, source,
                                      Seed.from_row(self.seed_row), force)
        worker.signals.finished.connect(self._on_results)
        self._workers.add(worker)
        worker.signals.finished.connect(lambda *_, w=worker: self._workers.discard(w))
        QThreadPool.globalInstance().start(worker)

    def _on_results(self, token: int, source: str, results: list, error: str):
        if token != self._token:
            return  # el usuario ya eligió otra canción
        section = self.sections[source]
        if error:
            section.set_message(f"No se pudo buscar: {error}", retry=True)
            return
        visibles = not_owned(results, Seed.from_row(self.seed_row), self.library_rows(),
                             RecommendationService.LIMITS[source])
        if not visibles:
            section.set_message("No encontré temas nuevos para esta canción.")
            return
        section.set_message()
        for recommendation in visibles:
            item = _OnlineRow(recommendation)
            item.clicked.connect(lambda r=recommendation: self._play_online(r))
            item.play_btn.clicked.connect(lambda _=False, r=recommendation: self._play_online(r))
            item.download_clicked.connect(lambda i=item: self._download(i))
            item.mix_btn.clicked.connect(lambda _=False, i=item: self._mix_online(i))
            self._remember_play_button(recommendation.url, item.play_btn, source)
            section.add_row(item)
        self._sync_play_buttons()
        self._analyze_rows()

    # --- BPM y tono de lo que está en línea ------------------------------------------

    def _analyze_rows(self):
        for row in self._online_rows():
            url = row.recommendation.url
            known = self.stream_analysis.cached(url)
            if known is not None:
                self._show_analysis(row, known)
            elif url not in self._analysis_workers:
                row.show_analyzing()
                worker = StreamAnalysisWorker(self.stream_analysis, url)
                worker.setAutoDelete(False)
                worker.signals.finished.connect(self._on_stream_analyzed)
                self._analysis_workers.add(url)
                self._analysis_refs.append(worker)
                self._analysis_pool.start(worker)

    def _show_analysis(self, row, result):
        relation, mixes = "", True
        if result is not None and self.seed_row is not None:
            relation, mixes = describe_match(self.seed_row, result.key_camelot, result.bpm)
        row.show_analysis(result, relation, mixes)

    def _on_stream_analyzed(self, url: str, result):
        self._analysis_workers.discard(url)
        self._analysis_refs = [w for w in self._analysis_refs if w.url != url]
        for row in self._online_rows():
            if row.recommendation.url == url:
                self._show_analysis(row, result)

    def _mix_online(self, row):
        recommendation = row.recommendation
        known = self.stream_analysis.cached(recommendation.url)
        self.mix_requested.emit(self.seed_row, {
            "title": recommendation.title,
            "artist": recommendation.artist,
            "stream_url": recommendation.url,
            "bpm": known.bpm if known else None,
            "key": known.key_camelot if known else None,
        })

    def _online_rows(self) -> list:
        return [row for section in self.sections.values() for row in section.row_widgets()
                if isinstance(row, _OnlineRow)]

    def _download(self, row: _OnlineRow):
        row.set_state("queued")
        self.download_requested.emit([(row.recommendation.url, row.recommendation.title)])

    def on_track_added(self, track: dict):
        """Terminó una descarga: si salió de esta lista, se marca."""
        for row in self._online_rows():
            if row.recommendation.url == track.get("source_url"):
                row.set_state("owned")

    def on_downloads_settled(self):
        """La cola terminó: lo que sigue "En cola" no llegó, y se puede volver a pedir."""
        for row in self._online_rows():
            if row.state == "queued":
                row.set_state("available")

    # --- escuchar --------------------------------------------------------------------

    def _play_library(self, row: Optional[dict]):
        if self.audio and row and row.get("path") and not row.get("missing"):
            artist = row.get("artist")
            self.audio.toggle_play_pause_for(row["path"], True, row.get("title", ""),
                                             "" if artist == "—" else artist or "")

    def _play_online(self, recommendation):
        if self.audio:
            self.audio.toggle_play_pause_for(recommendation.url, False, recommendation.title,
                                             recommendation.artist)

    def _remember_play_button(self, key, button, group: str):
        if key:
            self._play_buttons.setdefault(key, []).append((group, button))

    def _forget_play_buttons(self, prefix: str):
        for key in list(self._play_buttons):
            quedan = [(g, b) for g, b in self._play_buttons[key] if g != prefix]
            if quedan:
                self._play_buttons[key] = quedan
            else:
                del self._play_buttons[key]

    def _sync_play_buttons(self):
        """Sólo el botón de lo que está sonando muestra pausa."""
        current = self.audio.current_key() if self.audio else None
        playing = bool(self.audio and self.audio.is_playing())
        for key, buttons in self._play_buttons.items():
            for _group, button in buttons:
                self._paint_play(button, key == current and playing)
        seed_path = (self.seed_row or {}).get("path")
        self._paint_play(self.seed_play, bool(seed_path) and seed_path == current and playing)

    @staticmethod
    def _paint_play(button, is_playing: bool):
        button.set_icon(Icons.PAUSE if is_playing else Icons.PLAY, ACCENT if is_playing else None)
