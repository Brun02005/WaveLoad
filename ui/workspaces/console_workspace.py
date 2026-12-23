"""
ui/workspaces/console_workspace.py
==================================
Dos decks para probar a oído si dos temas transicionan bien o zapatean, pensada para
subir o bajar de tempo. La lógica está en ``services/mix_engine.py``; esto es la cara.
"""

from typing import Callable, Optional

from PySide6.QtCore import Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from domain.cues import HOT_SLOTS, LABEL_PURPOSE
from services.cue_service import TrackCues

from services.mix_engine import CUT_BEATS, MODE_CUT, MODE_RAMP, MixEngine
from services.transition_advisor import (
    advise, describe_phase, semitones_for, shifted_camelot,
)
from ui.components.buttons import WLGhostButton, WLIconButton, WLPrimaryButton, WLSecondaryButton
from ui.components.library_picker import ElidedLabel
from ui.components.tables import camelot_qcolors
from ui.dialogs.console_guide_dialog import AUTO_GUIDE, ConsoleGuideDialog, HOT_GUIDE, MATCHING
from ui.shell.player_bar import SeekSlider
from ui.theme.colors import (
    ACCENT, ACCENT_LINE, ACCENT_SOFT, BORDER_SUBTLE, PRIMARY_ORANGE, PRIMARY_RED, STATUS_VALID,
    TEXT_INVERSE, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY,
)
from ui.theme.icons import Icons
from ui.widgets.console_browser import ConsoleBrowser, TRACKS_MIME, decode_track_ids
from ui.widgets.deck_wave import HOT_CUE_COLORS, OverviewWave, PhaseMeter, ZoomWave
from ui.workspaces.base_workspace import BaseWorkspace
from workers.deck_load_worker import DeckLoadWorker

DECK_COLORS = (ACCENT, PRIMARY_ORANGE)
DECK_NAMES = ("A", "B")
PLAY_KEYS = ("Q", "P")
TEMPO_RANGE = 0.20          # ±20 % en el control de cada deck
TEMPO_STEPS = 10000         # el control va de a 0,01 %
FINE_BPM_STEP = 0.05
# Un clic cerca de un golpe se lleva al golpe: con el mouse no se le pega al milisegundo.
CLICK_SNAP_SECONDS = 0.06
NUDGE = 0.04
ACTIVE_MS = 33
IDLE_MS = 200
BARS_OPTIONS = (4, 8, 16, 32)
# Sin memorias marcadas, un tema que sale arranca a esta distancia de su final.
EXIT_BEATS_BEFORE_END = 64
_STATE_COLORS = {"ok": STATUS_VALID, "warn": PRIMARY_ORANGE, "clash": PRIMARY_RED, "idle": TEXT_MUTED}
_TOGGLE_STYLE = (
    f"QPushButton:checked {{ background-color: {ACCENT_SOFT}; border-color: {ACCENT_LINE}; "
    f"color: {ACCENT}; }}"
)


def _time_text(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


_SHORT_LABELS = {"Antes del drop": "Pre-drop", "Segundo drop": "Drop 2"}
# Mantener apretado un cue con el deck parado lo hace sonar mientras se mantiene.
PREVIEW_HOLD_MS = 250


class _HotCuePad(QPushButton):
    """Un botón de hot cue: vacío marca, lleno salta. Con clic derecho, borrar o mover.
    Parado, mantenerlo apretado lo escucha desde ahí; al soltar vuelve."""

    def __init__(self, slot: int):
        super().__init__(str(slot + 1))
        self.slot = slot
        self._label = ""
        self.setFixedHeight(36)
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.show_state(None)

    def show_state(self, cue):
        self._label = _SHORT_LABELS.get(cue.label, cue.label) if cue is not None else ""
        if cue is None:
            self.setToolTip(f"Hot cue {self.slot + 1}: clic para marcar este punto")
            self.setStyleSheet(
                f"QPushButton {{ color: {TEXT_MUTED}; background: transparent; font-weight: 600;"
                f" border: 1px solid {BORDER_SUBTLE}; border-radius: 6px; }}"
                f"QPushButton:hover {{ color: {TEXT_PRIMARY}; }}"
            )
        else:
            name = f"{cue.label}, en {_time_text(cue.position)}" if cue.label \
                else f"Hot cue {self.slot + 1}, en {_time_text(cue.position)}"
            why = f"\n{LABEL_PURPOSE[cue.label]}" if cue.label in LABEL_PURPOSE else ""
            self.setToolTip(f"{name}: clic para saltar, clic derecho para borrarlo o moverlo. "
                            f"Con el deck parado, mantenelo apretado para escucharlo.{why}")
            self.setStyleSheet(
                f"QPushButton {{ color: {TEXT_INVERSE}; background-color: {HOT_CUE_COLORS[self.slot]};"
                " font-weight: 700; font-size: 11px; border: none; border-radius: 6px;"
                " padding: 0px 3px; }"
            )
        self._refresh_text()

    def _refresh_text(self):
        """El nombre se achica con "…" si el botón es angosto: cortado al medio
        ("ntrad") no se entiende. El nombre completo queda en el tooltip."""
        if not self._label:
            self.setText(str(self.slot + 1))
            return
        # La misma letra que pone la hoja de estilo del pad lleno (11 px, negrita).
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setBold(True)
        room = max(self.width() - 8, 10)
        label = QFontMetrics(font).elidedText(self._label, Qt.ElideRight, room)
        self.setText(f"{self.slot + 1}\n{label}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_text()


def _toggle(text: str, tooltip: str) -> QPushButton:
    button = WLSecondaryButton(text)
    button.setCheckable(True)
    button.setToolTip(tooltip)
    button.setStyleSheet(_TOGGLE_STYLE)
    return button


class DeckPanel(QFrame):
    """Los controles de un deck. Recibe los temas arrastrados desde la lista."""

    def __init__(self, index: int, console: "ConsoleWorkspace"):
        super().__init__()
        self.index = index
        self.console = console
        self.engine = console.engine
        self.deck = self.engine.decks[index]
        self.key: Optional[str] = None
        self.cues = TrackCues()
        self._previewing = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(PREVIEW_HOLD_MS)
        self._preview_timer.timeout.connect(self._begin_preview)
        self._updating = False
        self._tip_is_result = False
        self.setObjectName("wl_consoleDeck")
        self._paint_border(False)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        badge = QLabel(DECK_NAMES[index])
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(26, 26)
        badge.setStyleSheet(
            f"color: {DECK_COLORS[index]}; border: 1px solid {DECK_COLORS[index]}; "
            "border-radius: 13px; font-weight: 700;"
        )
        head.addWidget(badge)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.title = ElidedLabel("Sin tema")
        self.title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 14px; font-weight: 600;")
        self.subtitle = ElidedLabel("Arrastrá una canción desde la lista")
        self.subtitle.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        names.addWidget(self.title)
        names.addWidget(self.subtitle)
        head.addLayout(names, 1)
        self.chip = QLabel()
        self.chip.setAlignment(Qt.AlignCenter)
        self.chip.setFixedSize(42, 22)
        self.chip.setVisible(False)
        head.addWidget(self.chip)
        layout.addLayout(head)

        self.overview = OverviewWave(DECK_COLORS[index])
        self.overview.seek_requested.connect(self._on_seek)
        layout.addWidget(self.overview)

        tempo = QHBoxLayout()
        tempo.setSpacing(8)
        self.bpm = QLabel("—")
        self.bpm.setFixedWidth(84)
        self.bpm.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 20px; font-weight: 600;")
        tempo.addWidget(self.bpm)
        column = QVBoxLayout()
        column.setSpacing(0)
        self.bpm_detail = QLabel("")
        self.bpm_detail.setObjectName("wl_caption")
        column.addWidget(self.bpm_detail)
        self.tempo_slider = SeekSlider(Qt.Horizontal)
        self.tempo_slider.setRange(int(-TEMPO_RANGE * TEMPO_STEPS), int(TEMPO_RANGE * TEMPO_STEPS))
        self.tempo_slider.setToolTip("Tempo de este deck, hasta 20 % para cada lado")
        self.tempo_slider.valueChanged.connect(self._on_tempo_slider)
        column.addWidget(self.tempo_slider)
        tempo.addLayout(column, 1)
        for text, step, tooltip in (("−", -FINE_BPM_STEP, "Bajar 0,05 BPM. Mantené apretado para seguir."),
                                    ("+", FINE_BPM_STEP, "Subir 0,05 BPM. Mantené apretado para seguir.")):
            fine = WLSecondaryButton(text)
            fine.setFixedWidth(34)
            fine.setToolTip(tooltip)
            fine.setAutoRepeat(True)
            fine.setAutoRepeatDelay(350)
            fine.setAutoRepeatInterval(60)
            fine.clicked.connect(lambda _=False, s=step: self._fine_tempo(s))
            tempo.addWidget(fine)
            if step < 0:
                self.btn_tempo_down = fine
            else:
                self.btn_tempo_up = fine
        self.btn_native = WLGhostButton("Original")
        self.btn_native.setToolTip("Volver al tempo original del tema")
        self.btn_native.clicked.connect(lambda: self.console.reset_tempo(self.index))
        tempo.addWidget(self.btn_native)
        layout.addLayout(tempo)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.btn_play = WLIconButton(
            Icons.PLAY, tooltip=f"Reproducir o pausar (tecla {PLAY_KEYS[index]})", size=40, icon_px=18,
        )
        self.btn_play.clicked.connect(lambda: self.console.toggle_play(self.index))
        controls.addWidget(self.btn_play)
        self.btn_cue = WLSecondaryButton("Volver")
        self.btn_cue.setToolTip("Para el deck y vuelve al punto de entrada. Parado, mantenelo "
                                "apretado para escuchar desde ahí; al soltar vuelve.")
        self.btn_cue.clicked.connect(self._on_cue)
        self.btn_cue.pressed.connect(lambda: self._start_preview(None))
        self.btn_cue.released.connect(self._end_preview)
        controls.addWidget(self.btn_cue)
        self.btn_slow = WLSecondaryButton("Frenar")
        self.btn_slow.setToolTip("Mantené apretado para atrasarlo un poco y acomodar el golpe")
        self.btn_slow.pressed.connect(lambda: self._nudge(-NUDGE))
        self.btn_slow.released.connect(lambda: self._nudge(0.0))
        controls.addWidget(self.btn_slow)
        self.btn_fast = WLSecondaryButton("Empujar")
        self.btn_fast.setToolTip("Mantené apretado para adelantarlo un poco y acomodar el golpe")
        self.btn_fast.pressed.connect(lambda: self._nudge(NUDGE))
        self.btn_fast.released.connect(lambda: self._nudge(0.0))
        controls.addWidget(self.btn_fast)
        controls.addStretch()
        layout.addLayout(controls)

        toggles = QHBoxLayout()
        toggles.setSpacing(6)
        self.btn_bass = _toggle("Graves", "Apagalos para que no choquen dos bajos a la vez")
        self.btn_bass.setChecked(True)
        self.btn_bass.clicked.connect(lambda on: setattr(self.deck, "bass_on", on))
        toggles.addWidget(self.btn_bass, 1)
        self.btn_keylock = _toggle(
            "Keylock", "Cambia el tempo sin cambiar el tono. Apagado, suena como un disco acelerado."
        )
        self.btn_keylock.setChecked(True)
        self.btn_keylock.clicked.connect(lambda on: self.engine.set_keylock(self.index, on))
        toggles.addWidget(self.btn_keylock, 1)
        self.btn_auto = WLSecondaryButton("Cues automáticos")
        self.btn_auto.setToolTip("Marca entrada, drops, quiebres y salida según la estructura del "
                                 "tema. No pisa lo que marcaste vos.")
        self.btn_auto.clicked.connect(self._on_auto_cues)
        toggles.addWidget(self.btn_auto, 1)
        layout.addLayout(toggles)

        pads = QHBoxLayout()
        pads.setSpacing(4)
        self.pads = []
        for slot in range(HOT_SLOTS):
            pad = _HotCuePad(slot)
            pad.clicked.connect(lambda _=False, s=slot: self._on_pad(s))
            pad.pressed.connect(lambda s=slot: self._start_preview(self.cues.hot(s)))
            pad.released.connect(self._end_preview)
            pad.customContextMenuRequested.connect(lambda _pos, s=slot: self._on_pad_menu(s))
            pads.addWidget(pad, 1)
            self.pads.append(pad)
        layout.addLayout(pads)

        memories = QHBoxLayout()
        memories.setSpacing(6)
        self.btn_memory = WLSecondaryButton("Guardar memoria")
        self.btn_memory.setToolTip("Marca este punto para volver. La primera memoria es donde "
                                   "entra el tema; la última, donde empieza a salir.")
        self.btn_memory.clicked.connect(self._on_add_memory)
        self.btn_memory.setMinimumWidth(self.btn_memory.sizeHint().width())
        memories.addWidget(self.btn_memory, 1)
        # Flechas en vez de "Anterior"/"Siguiente": con el texto completo no
        # entraban los cuatro botones y "Guardar memoria" quedaba cortado.
        self.btn_memory_previous = WLSecondaryButton(icon=Icons.ARROW_LEFT)
        self.btn_memory_previous.setToolTip("Ir a la memoria anterior")
        self.btn_memory_previous.clicked.connect(lambda: self._go_to_memory(-1))
        memories.addWidget(self.btn_memory_previous)
        self.btn_memory_next = WLSecondaryButton(icon=Icons.ARROW_RIGHT)
        self.btn_memory_next.setToolTip("Ir a la memoria siguiente")
        self.btn_memory_next.clicked.connect(lambda: self._go_to_memory(1))
        memories.addWidget(self.btn_memory_next)
        self.btn_memory_list = WLSecondaryButton("Lista (0)")
        self.btn_memory_list.setToolTip("Ver o borrar las memorias de este tema")
        self.memory_menu = QMenu(self.btn_memory_list)
        self.memory_menu.aboutToShow.connect(self._fill_memory_menu)
        self.btn_memory_list.setMenu(self.memory_menu)
        memories.addWidget(self.btn_memory_list)
        layout.addLayout(memories)

        self.cue_tip = QLabel("")
        self.cue_tip.setObjectName("wl_caption")
        self.cue_tip.setWordWrap(True)
        self.cue_tip.setTextFormat(Qt.RichText)
        self.cue_tip.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.cue_tip.linkActivated.connect(self._on_tip_link)
        self.cue_tip.setVisible(False)
        layout.addWidget(self.cue_tip)

        self.warning = QLabel("")
        self.warning.setObjectName("wl_caption")
        self.warning.setWordWrap(True)
        self.warning.setVisible(False)
        layout.addWidget(self.warning)
        layout.addStretch()
        self._set_controls_enabled(False)

    # --- estado ---------------------------------------------------------------------

    def _set_controls_enabled(self, enabled: bool):
        for control in (self.btn_play, self.btn_cue, self.btn_slow, self.btn_fast, self.btn_bass,
                        self.btn_keylock, self.tempo_slider, self.btn_native, self.btn_memory,
                        self.btn_tempo_down, self.btn_tempo_up, self.btn_auto,
                        self.btn_memory_previous, self.btn_memory_next, self.btn_memory_list,
                        *self.pads):
            control.setEnabled(enabled)

    def _paint_border(self, highlighted: bool):
        color = DECK_COLORS[self.index] if highlighted else BORDER_SUBTLE
        self.setStyleSheet(
            f"QFrame#wl_consoleDeck {{ border: 1px solid {color}; border-radius: 10px; }}"
        )

    # --- arrastrar ------------------------------------------------------------------

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(TRACKS_MIME):
            self._paint_border(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._paint_border(False)

    def dropEvent(self, event):
        self._paint_border(False)
        ids = decode_track_ids(event.mimeData())
        if ids:
            event.acceptProposedAction()
            self.console.load_dropped(self.index, ids)

    # --- cues -----------------------------------------------------------------------

    def set_cues(self, cues: TrackCues):
        self.cues = cues
        self._tip_is_result = False
        self._refresh_cues()

    def _refresh_cues(self):
        for pad in self.pads:
            pad.show_state(self.cues.hot(pad.slot))
        self.btn_memory_list.setText(f"Lista ({len(self.cues.memories())})")
        everything = self.cues.all()
        self.overview.set_cues(everything)
        self.console.waves[self.index].set_cues(everything)
        self.btn_auto.setText("Quitar automáticos" if self.cues.has_automatic() else "Cues automáticos")
        # Un tema sin marcas es el momento de ofrecer las dos opciones, y de enseñar.
        if self.deck.loaded and not everything:
            self._show_tip("Este tema no tiene cues. <a href='auto'>Marcalos automáticamente</a>, "
                           "agregalos vos con los botones, o <a href='guide'>aprendé cómo se usan</a>.")
        elif not self._tip_is_result:
            self.cue_tip.setVisible(False)

    def _show_tip(self, html: str, is_result: bool = False):
        self._tip_is_result = is_result
        # Qt pinta los enlaces de azul oscuro: sobre este fondo casi no se leen.
        styled = html.replace("<a ", f"<a style='color: {ACCENT};' ")
        self.cue_tip.setText(f"<span>{styled}</span>")
        self.cue_tip.setVisible(True)

    def _on_tip_link(self, link: str):
        if link == "auto":
            self._on_auto_cues()
        elif link == "guide-auto":
            self.console.open_guide(AUTO_GUIDE)
        else:
            self.console.open_guide(HOT_GUIDE)

    def _on_auto_cues(self):
        if self.cues.has_automatic():
            self.cues.clear_automatic()
            self._tip_is_result = False
            self._refresh_cues()
            return
        self.apply_auto_cues()

    def apply_auto_cues(self):
        loaded = self.console.loaded[self.index]
        suggestions = loaded.suggestions if loaded else ()
        if not suggestions:
            self._show_tip("No pude leer la estructura de este tema: no tiene un pulso claro o es "
                           "muy corto. Marcá los cues a mano, con los botones.", is_result=True)
            return
        added, skipped = self.cues.apply_suggestions(suggestions)
        self._tip_is_result = True
        self._refresh_cues()
        text = f"Marqué {added} cues con la estructura del tema."
        if skipped:
            text += f" {skipped} ya estaban ocupados por los tuyos y no los toqué."
        self._show_tip(f"{text} Revisalos: <a href='guide-auto'>cómo los elige</a>.", is_result=True)
        self.console.place_if_stopped(self.index)

    def _here(self) -> float:
        """Dónde marcar: sobre el golpe más cercano, salvo que el tema no tenga pulso claro."""
        seconds = self.deck.seconds()
        grid = self.deck.grid
        return grid.snap(seconds) if grid and grid.is_reliable else seconds

    # --- preescucha: mantener apretado ---------------------------------------------

    def _start_preview(self, cue):
        """Sólo con el deck parado: sonando, el botón salta y nada más."""
        if not self.deck.loaded or self.deck.playing:
            return
        if cue is not None:
            self.console.jump_to(self.index, cue.position)
        self._preview_timer.start()

    def _begin_preview(self):
        if self.deck.loaded and not self.deck.playing:
            self._previewing = True
            with self.engine.lock:
                self.deck.playing = True
            self.console.started_playing()

    def _end_preview(self):
        self._preview_timer.stop()
        if not self._previewing:
            return
        self._previewing = False
        with self.engine.lock:
            self.deck.playing = False
            self.deck.seek(self.deck.cue)
        self.console.refresh_waves()

    def _on_pad(self, slot: int):
        if not self.deck.loaded:
            return
        cue = self.cues.hot(slot)
        if cue is None:
            self.cues.set_hot(slot, self._here())
            self._refresh_cues()
        else:
            self.console.jump_to(self.index, cue.position)

    def _on_pad_menu(self, slot: int):
        if self.cues.hot(slot) is None:
            return
        menu = QMenu(self)
        menu.addAction("Mover a este punto", lambda: self._move_pad(slot))
        menu.addAction("Borrar", lambda: self._clear_pad(slot))
        menu.exec(self.pads[slot].mapToGlobal(self.pads[slot].rect().bottomLeft()))

    def _move_pad(self, slot: int):
        self.cues.set_hot(slot, self._here())
        self._refresh_cues()

    def _clear_pad(self, slot: int):
        self.cues.clear_hot(slot)
        self._refresh_cues()

    def _on_add_memory(self):
        if self.deck.loaded and self.cues.add_memory(self._here()):
            self._refresh_cues()

    def _go_to_memory(self, direction: int):
        seconds = self.deck.seconds()
        cue = self.cues.next_memory(seconds) if direction > 0 else self.cues.previous_memory(seconds)
        if cue is not None:
            self.console.jump_to(self.index, cue.position)

    def _fill_memory_menu(self):
        menu = self.memory_menu
        menu.clear()
        memories = self.cues.memories()
        if not memories:
            menu.addAction("Todavía no hay memorias").setEnabled(False)
            return
        for cue in memories:
            name = f"{_time_text(cue.position)}  {cue.label}" if cue.label else _time_text(cue.position)
            action = menu.addAction(f"Ir a {name}",
                                    lambda c=cue: self.console.jump_to(self.index, c.position))
            action.setToolTip(LABEL_PURPOSE.get(cue.label, ""))
        erase = menu.addMenu("Borrar")
        for cue in memories:
            name = f"{_time_text(cue.position)}  {cue.label}" if cue.label else _time_text(cue.position)
            erase.addAction(name, lambda c=cue: self._remove_memory(c))

    def _remove_memory(self, cue):
        self.cues.remove_memory(cue)
        self._refresh_cues()

    def show_loading(self, row: dict):
        self.title.set_full_text(row.get("title") or "")
        self.subtitle.set_full_text("Cargando…")
        self.chip.setVisible(False)
        self.bpm.setText("—")
        self.bpm_detail.setText("")
        self.warning.setVisible(False)
        self._set_controls_enabled(False)

    def show_failure(self, reason: str):
        self.subtitle.set_full_text("No se pudo cargar")
        self.warning.setText(reason)
        self.warning.setVisible(True)

    def show_loaded(self, loaded):
        row = loaded.row
        self.key = loaded.key
        artist = row.get("artist")
        self.title.set_full_text(row.get("title") or "")
        self.subtitle.set_full_text("" if artist == "—" else artist or "")
        self.overview.set_track(self.deck, loaded.waveform)
        self._paint_chip(loaded.key)
        self.btn_bass.setChecked(True)
        self.btn_keylock.setChecked(self.deck.keylock)
        self._set_controls_enabled(True)
        avisos = []
        if not loaded.grid.is_reliable:
            avisos.append("Este tema no tiene un pulso claro: la fase que marque el medidor es "
                          "orientativa, confiá en tu oído.")
        if not row.get("id"):
            avisos.append("Todavía no está en tu librería: sus cues no se guardan.")
        self.warning.setText(" ".join(avisos))
        self.warning.setVisible(bool(avisos))

    def _paint_chip(self, key: Optional[str]):
        self.chip.setVisible(bool(key))
        if key:
            bg, fg = camelot_qcolors(key)
            self.chip.setText(key)
            self.chip.setStyleSheet(
                f"background-color: {bg.name()}; color: {fg.name()}; border-radius: 11px; "
                "font-weight: 600; font-size: 12px;"
            )

    def sounding_key(self) -> Optional[str]:
        """El tono que se escucha: sin keylock, cambiar el tempo también lo cambia."""
        if self.deck.keylock:
            return self.key
        return shifted_camelot(self.key, semitones_for(self.deck.rate))

    def refresh(self):
        deck = self.deck
        self.btn_play.set_icon(Icons.PAUSE if deck.playing else Icons.PLAY,
                               ACCENT if deck.playing else None)
        self.overview.update()
        if not deck.loaded or not deck.grid:
            return
        self.bpm.setText(f"{deck.effective_bpm:.2f}")
        change = (deck.rate - 1.0) * 100
        self.bpm_detail.setText(f"Original {deck.grid.bpm:.2f}" + (f"  ·  {change:+.2f} %" if abs(change) >= 0.01 else ""))
        if self.btn_bass.isChecked() != deck.bass_on:
            self.btn_bass.setChecked(deck.bass_on)
        self._updating = True
        self.tempo_slider.setValue(int(round((deck.rate - 1.0) * TEMPO_STEPS)))
        self._updating = False
        self._paint_chip(self.sounding_key())

    # --- acciones -------------------------------------------------------------------

    def _on_seek(self, fraction: float):
        deck = self.deck
        if not deck.loaded:
            return
        seconds = fraction * deck.length / deck.sample_rate
        with self.engine.lock:
            if deck.playing:
                deck.seek(seconds * deck.sample_rate)
            else:
                # Parado, marca dónde va a entrar: siempre sobre un golpe.
                target = (deck.grid.snap(seconds) if deck.grid else seconds) * deck.sample_rate
                deck.cue = target
                deck.seek(target)
        self.console.refresh_waves()

    def _on_cue(self):
        if self._previewing:
            return  # lo resuelve el soltar
        with self.engine.lock:
            self.deck.playing = False
            self.deck.seek(self.deck.cue)
        self.console.refresh_waves()

    def _nudge(self, amount: float):
        self.deck.nudge = amount

    def _on_tempo_slider(self, value: int):
        if self._updating or not self.deck.grid:
            return
        self.engine.set_tempo(self.index, self.deck.grid.bpm * (1.0 + value / TEMPO_STEPS))

    def _fine_tempo(self, step: float):
        if self.deck.grid:
            self.engine.set_tempo(self.index, self.deck.effective_bpm + step)
            self.refresh()


class ConsoleWorkspace(BaseWorkspace):
    # Empezó a sonar: que el reproductor de abajo se calle, no se pueden pisar los dos.
    playback_started = Signal()

    def __init__(self, library_rows: Callable[[], list], engine: Optional[MixEngine] = None,
                 output=None, parent=None, cue_repository=None, collection_service=None):
        super().__init__(parent)
        self.library_rows = library_rows
        self.engine = engine or MixEngine()
        self.output = output
        self.cue_repository = cue_repository
        self.collection_service = collection_service
        self.loaded = [None, None]
        self._requested = [None, None]    # lo último pedido, aunque siga cargando
        self._placement = ["in", "in"]    # dónde ubicarlo al terminar de cargar
        self._preferred_outgoing = 0      # de cuál salir si no suena ninguno
        self._advice_outgoing = None
        self.set_rows: list = []
        self.set_index = 0
        self._tokens = [0, 0]
        self._workers = set()
        self._armed_mode = None
        self._active = False
        self._build_ui()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(IDLE_MS)
        if self.output is not None:
            self.output.failed.connect(self._on_output_failed)
        self._shortcuts()

    def _shortcuts(self):
        for index, keys in enumerate(PLAY_KEYS):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda i=index: self.toggle_play(i))

    # --- construcción ---------------------------------------------------------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 14, 24, 14)
        layout.setSpacing(10)

        self.wave_a = ZoomWave(DECK_COLORS[0], name=DECK_NAMES[0])
        self.wave_b = ZoomWave(DECK_COLORS[1], name=DECK_NAMES[1])
        self.waves = (self.wave_a, self.wave_b)
        self.wave_a.tracks_dropped.connect(lambda ids: self.load_dropped(0, ids))
        self.wave_b.tracks_dropped.connect(lambda ids: self.load_dropped(1, ids))
        for index, wave in enumerate(self.waves):
            wave.shift_requested.connect(lambda seconds, i=index: self.shift_track(i, seconds))
            wave.point_clicked.connect(lambda seconds, i=index: self.click_on_wave(i, seconds))
            wave.zoom_requested.connect(self.change_zoom)
        waves_box = QWidget()
        waves = QVBoxLayout(waves_box)
        waves.setContentsMargins(0, 0, 0, 4)
        waves.setSpacing(2)
        waves.addWidget(self.wave_a)
        waves.addWidget(self.wave_b)

        decks_box = QWidget()
        row = QHBoxLayout(decks_box)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(12)
        self.panel_a = DeckPanel(0, self)
        self.panel_b = DeckPanel(1, self)
        self.panels = (self.panel_a, self.panel_b)
        row.addWidget(self.panel_a, 3)
        row.addWidget(self._build_mixer(), 2)
        row.addWidget(self.panel_b, 3)

        self.browser = ConsoleBrowser(self.library_rows, self.collection_service)
        self.browser.track_activated.connect(self.load_on_free_deck)
        self.browser.transition_requested.connect(self.go_to_transition)
        self.browser.btn_previous.clicked.connect(lambda: self.go_to_transition(self.set_index - 1))
        self.browser.btn_next.clicked.connect(lambda: self.go_to_transition(self.set_index + 1))

        # Se puede correr el borde: más lista para elegir, más onda para mezclar.
        splitter = QSplitter(Qt.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(4)
        splitter.addWidget(waves_box)
        splitter.addWidget(decks_box)
        splitter.addWidget(self.browser)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 0)
        splitter.setStretchFactor(2, 3)
        layout.addWidget(splitter, 1)

    def _build_mixer(self) -> QWidget:
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        self.phase_text = QLabel("Poné a sonar los dos para ver si se pisan")
        self.phase_text.setAlignment(Qt.AlignCenter)
        self.phase_text.setWordWrap(True)
        self.phase_text.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px; font-weight: 600;")
        v.addWidget(self.phase_text)
        self.phase_meter = PhaseMeter()
        v.addWidget(self.phase_meter)

        self.btn_both = WLPrimaryButton("Tocar los dos")
        self.btn_both.setToolTip("Arrancan o paran juntos, desde donde está cada uno (barra espaciadora)")
        self.btn_both.clicked.connect(self.toggle_both)
        v.addWidget(self.btn_both)

        self.btn_sync = _toggle("Sincronizar", "Automático: lleva un deck al tempo del otro y alinea los golpes")
        self.btn_sync.clicked.connect(self._on_sync)

        fader = QHBoxLayout()
        fader.addWidget(QLabel("A"))
        self.crossfader = SeekSlider(Qt.Horizontal)
        self.crossfader.setRange(0, 1000)
        self.crossfader.setToolTip("Crossfader: de qué deck sale el sonido")
        self.crossfader.valueChanged.connect(self._on_crossfader)
        fader.addWidget(self.crossfader, 1)
        fader.addWidget(QLabel("B"))
        v.addLayout(fader)

        options = QHBoxLayout()
        options.setSpacing(6)
        self.bars_combo = QComboBox()
        for bars in BARS_OPTIONS:
            self.bars_combo.addItem(f"{bars} compases", bars)
        options.addWidget(self.bars_combo, 1)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Rampa de BPM", MODE_RAMP)
        self.mode_combo.addItem("Corte", MODE_CUT)
        self.mode_combo.currentIndexChanged.connect(
            lambda: self.bars_combo.setEnabled(self.mode_combo.currentData() != MODE_CUT)
        )
        options.addWidget(self.mode_combo, 1)
        v.addLayout(options)

        self.btn_mix = WLSecondaryButton("Mezcla automática de A a B")
        self.btn_mix.setToolTip("La hace sola la Consola, con el largo y el modo elegidos")
        self.btn_mix.clicked.connect(self._on_mix)
        v.addWidget(self.btn_mix)
        replay = QHBoxLayout()
        replay.setSpacing(6)
        replay.addWidget(self.btn_sync, 1)
        self.btn_replay = WLSecondaryButton("Repetir")
        self.btn_replay.setToolTip("Vuelve 8 beats antes de que entre el otro tema, para probar otra vez")
        self.btn_replay.clicked.connect(self._on_replay)
        self.btn_replay.setEnabled(False)
        replay.addWidget(self.btn_replay, 1)
        self.btn_cancel = WLGhostButton("Cancelar")
        self.btn_cancel.clicked.connect(self.engine.cancel_transition)
        self.btn_cancel.setVisible(False)
        replay.addWidget(self.btn_cancel)
        v.addLayout(replay)

        self.mix_state = QLabel("")
        self.mix_state.setObjectName("wl_caption")
        self.mix_state.setAlignment(Qt.AlignCenter)
        v.addWidget(self.mix_state)

        self.advice = QLabel("Cargá dos temas y te digo cómo conviene pasar de uno a otro.")
        self.advice.setObjectName("wl_caption")
        self.advice.setWordWrap(True)
        v.addWidget(self.advice)
        self.btn_guide = WLGhostButton("Cómo empatar a mano y usar los cues")
        self.btn_guide.clicked.connect(lambda: self.open_guide(MATCHING))
        v.addWidget(self.btn_guide)
        v.addStretch()
        return box

    # --- ciclo de la pantalla -------------------------------------------------------

    def activate(self):
        self._active = True
        self.browser.refresh()
        self._timer.start()

    def deactivate(self):
        """Fuera de la pantalla sigue sonando, pero no se dibuja."""
        self._active = False
        if not self.engine.is_active():
            self._timer.stop()

    def shutdown(self):
        self._timer.stop()
        with self.engine.lock:
            for deck in self.engine.decks:
                deck.playing = False
        if self.output is not None:
            self.output.shutdown()

    def pause_all(self):
        with self.engine.lock:
            self.engine.cancel_transition()
            for deck in self.engine.decks:
                deck.playing = False

    # --- cargar ---------------------------------------------------------------------

    def load_dropped(self, index: int, ids: list):
        """Lo que se soltó en un deck. Si eran dos, el segundo va al otro."""
        rows = self._rows_by_id(ids)
        for offset, row in enumerate(rows[:2]):
            target = index if offset == 0 else 1 - index
            self._placement[target] = "in"
            self.load_track(target, row)

    def load_on_free_deck(self, row: dict):
        """El primero vacío; si no, el que no está sonando."""
        decks = self.engine.decks
        free = next((i for i in (0, 1) if self._requested[i] is None and not decks[i].loaded), None)
        if free is None:
            free = next((i for i in (0, 1) if not decks[i].playing), 1)
        self._placement[free] = "in"
        self.load_track(free, row)

    def _rows_by_id(self, ids: list) -> list:
        by_id = {str(r.get("id")): r for r in self.library_rows()}
        return [by_id[str(i)] for i in ids if str(i) in by_id]

    # --- recorrer un set ------------------------------------------------------------

    def load_set(self, ids: list):
        """El set que vino del grafo, listo para probar transición por transición."""
        rows = self._rows_by_id(ids)
        self.set_rows = rows
        self.browser.show_set(rows)
        if len(rows) >= 2:
            self.go_to_transition(0)

    def _deck_holding(self, row: dict) -> Optional[int]:
        for index in (0, 1):
            requested = self._requested[index]
            if requested and requested.get("id") == row.get("id"):
                return index
        return None

    def go_to_transition(self, index: int):
        """Del tema ``index`` al siguiente. El que sale, si ya está en un deck (porque
        recién terminó de entrar), se queda ahí sonando."""
        rows = self.set_rows
        if len(rows) < 2:
            return
        index = max(0, min(index, len(rows) - 2))
        self.set_index = index
        out_row, in_row = rows[index], rows[index + 1]
        outgoing = self._deck_holding(out_row)
        if outgoing is None:
            outgoing = 0
            self._placement[outgoing] = "out"
            self.load_track(outgoing, out_row)
        incoming = 1 - outgoing
        if self._deck_holding(in_row) != incoming:
            self._placement[incoming] = "in"
            self.load_track(incoming, in_row)
        self._preferred_outgoing = outgoing
        self.browser.show_transition(index, len(rows) - 1, out_row.get("title", ""),
                                     in_row.get("title", ""))
        self._refresh_advice()

    # --- a mano --------------------------------------------------------------------

    def shift_track(self, index: int, seconds: float):
        self.engine.shift(index, seconds * self.engine.sample_rate)
        # Sólo la onda que se mueve; lo demás lo refresca el reloj de la pantalla.
        self.waves[index].update()

    def change_zoom(self, direction: int):
        """Las dos ondas con el mismo zoom: si no, no se pueden comparar."""
        from ui.widgets.deck_wave import ZOOM_LEVELS  # noqa: PLC0415
        current = min(range(len(ZOOM_LEVELS)), key=lambda i: abs(ZOOM_LEVELS[i] - self.wave_a.zoom))
        level = ZOOM_LEVELS[max(0, min(len(ZOOM_LEVELS) - 1, current + direction))]
        for wave in self.waves:
            wave.zoom = level
            wave.update()

    def click_on_wave(self, index: int, seconds: float):
        """Lleva ese punto a la línea. Si el clic cayó cerca de un golpe, al golpe."""
        grid = self.engine.decks[index].grid
        if grid and grid.is_reliable:
            beat = grid.snap(seconds)
            if abs(beat - seconds) <= CLICK_SNAP_SECONDS:
                seconds = beat
        self.jump_to(index, max(seconds, 0.0))

    def toggle_both(self):
        engine = self.engine
        if not any(deck.loaded for deck in engine.decks):
            return
        start = not any(deck.playing for deck in engine.decks)
        engine.play_together(start)
        if start:
            self._ensure_output()

    def open_guide(self, page: str = MATCHING):
        ConsoleGuideDialog(page, self).exec()

    def place_if_stopped(self, index: int):
        if not self.engine.decks[index].playing:
            self._place_on_load(index)
            self.refresh_waves()

    def started_playing(self):
        """Algo empezó a sonar sin pasar por play: hay que abrir la salida igual."""
        self._ensure_output()

    def reload_cues(self, track_id: str):
        """Si el tema está en un deck y le cambiaron los cues de fondo, se ven ya."""
        for index, loaded in enumerate(self.loaded):
            if loaded and str(loaded.row.get("id")) == str(track_id):
                self.panels[index].set_cues(TrackCues(track_id, self.cue_repository))

    def jump_to(self, index: int, seconds: float):
        self.engine.jump(index, seconds)
        self.refresh_waves()

    def load_track(self, index: int, row: dict):
        self._requested[index] = row
        self._tokens[index] += 1
        with self.engine.lock:
            self.engine.cancel_transition()
            self.engine.unsync()
            self.engine.decks[index].playing = False
        self.btn_sync.setChecked(False)
        self.panels[index].show_loading(row)
        worker = DeckLoadWorker(index, self._tokens[index], row)
        worker.signals.loaded.connect(self._on_loaded)
        worker.signals.failed.connect(self._on_load_failed)
        self._workers.add(worker)
        worker.signals.loaded.connect(lambda *_, w=worker: self._workers.discard(w))
        worker.signals.failed.connect(lambda *_, w=worker: self._workers.discard(w))
        QThreadPool.globalInstance().start(worker)

    def _on_loaded(self, index: int, token: int, loaded):
        if token != self._tokens[index]:
            return  # mientras cargaba se pidió otro tema
        with self.engine.lock:
            self.engine.decks[index].load(loaded.samples, loaded.grid)
        self.loaded[index] = loaded
        panel = self.panels[index]
        panel.show_loaded(loaded)
        self.waves[index].set_track(self.engine.decks[index], loaded.waveform)
        cues = TrackCues(loaded.row.get("id"), self.cue_repository)
        panel.set_cues(cues)
        if self.browser.auto_cues.isChecked() and not cues.all() and loaded.suggestions:
            panel.apply_auto_cues()
        self._place_on_load(index)
        self._refresh_advice()
        self.refresh_waves()

    def _place_on_load(self, index: int):
        """Deja el tema donde tiene sentido: el que entra, en su primera memoria; el que
        sale, en la última o cerca del final, para no escuchar el tema entero."""
        deck, cues = self.engine.decks[index], self.panels[index].cues
        if self._placement[index] == "out":
            seconds = cues.exit_point()
            if seconds is None and deck.grid:
                end = deck.length / deck.sample_rate
                seconds = deck.grid.snap(max(end - EXIT_BEATS_BEFORE_END * deck.grid.period, 0.0))
        else:
            seconds = cues.entry_point()
        if seconds is not None:
            self.engine.jump(index, seconds)

    def _on_load_failed(self, index: int, token: int, reason: str):
        if token == self._tokens[index]:
            self.panels[index].show_failure(reason)

    def _on_output_failed(self, message: str):
        self.pause_all()
        self.phase_text.setText(message)
        self.phase_text.setStyleSheet(f"color: {PRIMARY_RED}; font-size: 13px; font-weight: 600;")

    def _refresh_advice(self):
        if not all(self.loaded):
            return
        outgoing = self._outgoing()
        self._advice_outgoing = outgoing
        a, b = self.loaded[outgoing], self.loaded[1 - outgoing]
        self.current_advice = advise(a.grid.bpm, b.grid.bpm, a.key, b.key)
        advice = self.current_advice
        self.advice.setText(f"{advice.tempo_text}\n{advice.key_text}\n{advice.technique}")
        self.bars_combo.setCurrentIndex(max(self.bars_combo.findData(advice.bars), 0))
        self.mode_combo.setCurrentIndex(max(self.mode_combo.findData(advice.mode), 0))

    # --- tocar ----------------------------------------------------------------------

    def _ensure_output(self):
        self.playback_started.emit()
        if self.output is not None:
            self.output.ensure_running()
        self._timer.setInterval(ACTIVE_MS)
        self._timer.start()

    def toggle_play(self, index: int):
        deck = self.engine.decks[index]
        if not deck.loaded:
            return
        with self.engine.lock:
            deck.playing = not deck.playing
            if deck.playing and self.engine.synced and self.engine.decks[1 - index].playing:
                self.engine.align(index)
        if deck.playing:
            self._ensure_output()

    def reset_tempo(self, index: int):
        deck = self.engine.decks[index]
        if deck.grid:
            self.engine.set_tempo(index, deck.grid.bpm * deck.fold)
            if not self.engine.synced:
                deck.rate = 1.0

    def _on_sync(self, enabled: bool):
        if not enabled:
            self.engine.unsync()
            return
        a, b = self.engine.decks
        follower = 0 if (b.playing and not a.playing) else 1
        if not self.engine.sync(follower):
            self.btn_sync.setChecked(False)

    def _on_crossfader(self, value: int):
        # Mientras una transición lo mueve, el control sólo muestra.
        if self.engine.transition is None and not self.crossfader.signalsBlocked():
            self.engine.crossfader = value / 1000.0

    def _outgoing(self) -> int:
        a, b = self.engine.decks
        if a.playing and b.playing:
            return 0 if self.engine.crossfader < 0.5 else 1
        if a.playing or b.playing:
            return 1 if b.playing else 0
        return self._preferred_outgoing

    def _on_mix(self):
        engine = self.engine
        if not all(deck.loaded and deck.grid for deck in engine.decks):
            self.mix_state.setText("Faltan temas en los decks.")
            return
        outgoing = self._outgoing()
        out_deck = engine.decks[outgoing]
        if not out_deck.playing:
            out_deck.playing = True
        # El que entra arranca desde su punto, aunque haya estado sonando.
        engine.decks[1 - outgoing].playing = False
        engine.crossfader = float(outgoing)
        mode = self.mode_combo.currentData()
        beats = CUT_BEATS if mode == MODE_CUT else int(self.bars_combo.currentData()) * 4.0
        engine.start_transition(outgoing, beats=beats, mode=mode)
        self.btn_replay.setEnabled(True)
        self._ensure_output()

    def _on_replay(self):
        if self.engine.replay():
            self._ensure_output()

    # --- refresco -------------------------------------------------------------------

    def refresh_waves(self):
        self.wave_a.update()
        self.wave_b.update()
        for panel in self.panels:
            panel.refresh()

    def _tick(self):
        engine = self.engine
        active = engine.is_active()
        self._timer.setInterval(ACTIVE_MS if active else IDLE_MS)
        if not self._active:
            if not active:
                self._timer.stop()
            return
        self.refresh_waves()

        self.crossfader.blockSignals(True)
        self.crossfader.setValue(int(engine.crossfader * 1000))
        self.crossfader.blockSignals(False)
        if self.btn_sync.isChecked() != engine.synced:
            self.btn_sync.setChecked(engine.synced)

        reading = engine.phase()
        state, text = describe_phase(reading)
        if engine.decks[0].playing or engine.decks[1].playing or reading:
            self.phase_text.setText(text)
            self.phase_text.setStyleSheet(
                f"color: {_STATE_COLORS[state]}; font-size: 13px; font-weight: 600;"
            )
        self.phase_meter.show_reading(reading.offset_ms if reading else None, state)

        left = engine.armed_beats_left()
        progress = engine.transition_progress()
        busy = left is not None or progress is not None
        self.btn_cancel.setVisible(busy)
        self.btn_mix.setEnabled(not busy)
        if left is not None:
            self.mix_state.setText(f"Entra en {left:.0f} beats")
        elif progress is not None:
            self.mix_state.setText(f"Transición: {progress * 100:.0f} %")
        else:
            self.mix_state.setText("")
        direction = engine.mix_direction()
        self.btn_both.setText("Parar los dos" if any(d.playing for d in engine.decks) else "Tocar los dos")
        if direction:
            self.btn_mix.setText(f"Mezclando {DECK_NAMES[direction[0]]} a {DECK_NAMES[direction[1]]}")
        else:
            outgoing = self._outgoing()
            self.btn_mix.setText(f"Mezcla automática de {DECK_NAMES[outgoing]} a {DECK_NAMES[1 - outgoing]}")
            # Si cambió de qué deck se sale, el consejo se da en ese sentido.
            if outgoing != self._advice_outgoing:
                self._refresh_advice()
