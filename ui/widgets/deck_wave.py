"""
ui/widgets/deck_wave.py
=======================
Lo que se ve de un deck: la onda en detalle, que corre bajo una línea fija; el tema
entero, para saltar; y el medidor de cuánto se pisan los golpes.

La onda en detalle se dibuja en tiempo real, igual para los dos decks. Con tempos
distintos sus marcas de beat quedan separadas de otra forma, y eso es lo que se mira
para empatar a mano. Se agarra con el mouse: arrastrar corre el tema, un clic lleva ese
punto a la línea, y la rueda hace el ajuste fino.
"""

from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.theme.colors import (
    ACCENT, BORDER_DEFAULT, HOT_CUE_COLORS, PRIMARY_ORANGE, PRIMARY_RED, STATUS_VALID,
    SURFACE_1, SURFACE_3, TEXT_INVERSE, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY,
)

from domain.cues import HOT, LABEL_PURPOSE, MEMORY

PIXELS_PER_SECOND = 200
ZOOM_LEVELS = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0)
_DRAG_THRESHOLD_PX = 3
WHEEL_STEP_SECONDS = 0.004
_COLOR_FULL = (92, 98, 106)
MEMORY_COLOR = TEXT_PRIMARY


def _rgb(hex_color: str):
    color = QColor(hex_color)
    return color.red(), color.green(), color.blue()


def _wave_image(full: np.ndarray, lows: np.ndarray, width: int, height: int, low_color) -> QImage:
    """Pinta columnas de onda en un búfer de una vez: dibujarlas una por una, 30 veces
    por segundo, le sacaría tiempo al audio."""
    center = (height - 1) / 2.0
    distance = np.abs(np.arange(height, dtype=np.float32) - center)[:, None]
    pixels = np.zeros((height, width, 4), dtype=np.uint8)
    full_mask = distance <= (full[None, :] * center)
    low_mask = distance <= (lows[None, :] * center)
    pixels[full_mask] = (*_COLOR_FULL, 255)
    pixels[low_mask] = (*low_color, 255)
    image = QImage(pixels.data, width, height, width * 4, QImage.Format_RGBA8888)
    return image.copy()


def _cue_color(cue) -> str:
    return HOT_CUE_COLORS[cue.slot] if cue.kind == HOT else MEMORY_COLOR


def _paint_flag(painter: QPainter, x: float, cue):
    """Una marca arriba de la línea: el número del hot cue, o un triángulo si es memoria."""
    color = QColor(_cue_color(cue))
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    if cue.kind == MEMORY:
        painter.drawPolygon([QPointF(x - 4, 0), QPointF(x + 4, 0), QPointF(x, 6)])
        return
    box = QRectF(x, 0, 13, 13)
    painter.drawRect(box)
    painter.setPen(QColor(TEXT_INVERSE))
    font = painter.font()
    font.setPixelSize(10)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(box, Qt.AlignCenter, str(cue.slot + 1))


class ZoomWave(QWidget):
    """La onda alrededor de lo que está sonando. También recibe temas arrastrados."""
    tracks_dropped = Signal(list)
    shift_requested = Signal(float)    # segundos del tema; positivo, hacia adelante
    point_clicked = Signal(float)      # segundo del tema sobre el que se hizo clic
    zoom_requested = Signal(int)       # +1 acercar, -1 alejar

    def __init__(self, color: str = ACCENT, parent=None, name: str = ""):
        super().__init__(parent)
        self.deck = None
        self.waveform = None
        self.cues: list = []
        self.name = name
        self._color = color
        self._low_color = _rgb(color)
        self._drop_hover = False
        self._press_x: Optional[float] = None
        self._last_x = 0.0
        self._dragging = False
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAcceptDrops(True)
        self.setCursor(Qt.OpenHandCursor)
        self.zoom = 1.0
        self.setToolTip("Arrastrá para correr el tema, como empujando un disco. Parado, un clic "
                        "en un golpe lo lleva a la línea. Rueda: ajuste fino. Ctrl + rueda: zoom.")

    def _scale(self) -> float:
        """Píxeles por segundo del tema: si se toca más rápido, entran más segundos."""
        return PIXELS_PER_SECOND * self.zoom / max(self.deck.rate, 0.01)

    def seconds_at(self, x: float) -> float:
        return self.deck.target_seconds() + (x - self.width() // 2) / self._scale()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.deck is not None and self.deck.loaded:
            self._press_x = self._last_x = event.position().x()
            self._dragging = False
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._press_x is None:
            return
        x = event.position().x()
        if not self._dragging and abs(x - self._press_x) < _DRAG_THRESHOLD_PX:
            return
        self._dragging = True
        # La onda sigue a la mano: llevarla a la derecha es volver atrás en el tema.
        self.shift_requested.emit((self._last_x - x) / self._scale())
        self._last_x = x

    def mouseReleaseEvent(self, event):
        if self._press_x is None or event.button() != Qt.LeftButton:
            return
        self.setCursor(Qt.OpenHandCursor)
        # Sonando, un clic no hace nada: saltar a donde cayó el mouse adelantaba el tema y
        # cortaba el sonido. Para correrlo se arrastra.
        if not self._dragging and not self.deck.playing:
            self.point_clicked.emit(self.seconds_at(event.position().x()))
        self._press_x = None
        self._dragging = False

    def wheelEvent(self, event):
        if self.deck is None or not self.deck.loaded:
            return
        notches = event.angleDelta().y() / 120.0
        if not notches:
            return
        event.accept()
        if event.modifiers() & Qt.ControlModifier:
            self.zoom_requested.emit(1 if notches > 0 else -1)
        else:
            self.shift_requested.emit(notches * WHEEL_STEP_SECONDS)

    def set_track(self, deck, waveform):
        self.deck = deck
        self.waveform = waveform
        self.update()

    def set_cues(self, cues: list):
        self.cues = cues
        self.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(_tracks_mime()):
            self._drop_hover = True
            self.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._drop_hover = False
        self.update()

    def dropEvent(self, event):
        from ui.widgets.console_browser import decode_track_ids  # noqa: PLC0415
        self._drop_hover = False
        self.update()
        ids = decode_track_ids(event.mimeData())
        if ids:
            event.acceptProposedAction()
            self.tracks_dropped.emit(ids)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(SURFACE_1))
        width, height = self.width(), self.height()
        center_x = width // 2
        deck, waveform = self.deck, self.waveform
        if deck is not None and deck.loaded and waveform is not None and width > 0 and height > 0:
            grid = deck.grid
            scale = self._scale()
            # Lo que se está acomodando ya se dibuja en su lugar: la onda queda bajo la mano.
            now = deck.target_seconds()
            seconds = now + (np.arange(width) - center_x) / scale
            indices = (seconds * waveform.rate).astype(np.int64)
            valid = (indices >= 0) & (indices < waveform.full.size)
            full = np.where(valid, waveform.full[np.clip(indices, 0, waveform.full.size - 1)], 0.0)
            lows = np.where(valid, waveform.lows[np.clip(indices, 0, waveform.lows.size - 1)], 0.0)
            painter.drawImage(0, 0, _wave_image(full, lows, width, height, self._low_color))

            first = int(np.floor(grid.beat_at(seconds[0])))
            for beat in range(first, int(np.ceil(grid.beat_at(seconds[-1]))) + 1):
                x = center_x + (grid.time_of(beat) - now) * scale
                strong = beat % 4 == 0
                painter.setPen(QPen(QColor(TEXT_SECONDARY if strong else BORDER_DEFAULT), 1))
                painter.drawLine(QPointF(x, 0), QPointF(x, height if strong else height * 0.25))
            for cue in self.cues:
                x = center_x + (cue.position - now) * scale
                if -14 <= x <= width:
                    painter.setPen(QPen(QColor(_cue_color(cue)), 1))
                    painter.drawLine(QPointF(x, 0), QPointF(x, height))
                    _paint_flag(painter, x, cue)
                    if cue.label:
                        painter.setPen(QColor(_cue_color(cue)))
                        painter.drawText(QPointF(x + 16, 11), cue.label)
        else:
            painter.setPen(QColor(TEXT_MUTED))
            painter.drawText(QRect(0, 0, center_x - 12, height), Qt.AlignRight | Qt.AlignVCenter,
                             f"Arrastrá un tema al deck {self.name}")
        painter.setPen(QPen(QColor(TEXT_PRIMARY), 2))
        painter.drawLine(center_x, 0, center_x, height)
        if self._drop_hover:
            painter.setPen(QPen(QColor(self._color), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.rect().adjusted(1, 1, -1, -1))


def _tracks_mime() -> str:
    from ui.widgets.console_browser import TRACKS_MIME  # noqa: PLC0415
    return TRACKS_MIME


class OverviewWave(QWidget):
    """El tema entero. Clic para saltar."""
    seek_requested = Signal(float)   # 0..1

    def __init__(self, color: str = ACCENT, parent=None):
        super().__init__(parent)
        self.deck = None
        self._waveform = None
        self._cached = None
        self.cues: list = []
        self._low_color = _rgb(color)
        self.setFixedHeight(44)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clic para saltar a ese punto. Con el deck parado, ahí va a entrar.")

    def set_track(self, deck, waveform):
        self.deck = deck
        self._waveform = waveform
        self._cached = None
        self.update()

    def set_cues(self, cues: list):
        self.cues = cues
        self.update()

    def resizeEvent(self, event):
        self._cached = None
        super().resizeEvent(event)

    def _render_cache(self):
        width, height = self.width(), self.height()
        waveform = self._waveform
        if waveform is None or width <= 0 or height <= 0:
            return
        edges = np.linspace(0, waveform.full.size, width + 1).astype(np.int64)
        edges[1:] = np.maximum(edges[1:], edges[:-1] + 1)
        edges = np.minimum(edges, waveform.full.size)
        full = np.maximum.reduceat(waveform.full, np.minimum(edges[:-1], waveform.full.size - 1))
        lows = np.maximum.reduceat(waveform.lows, np.minimum(edges[:-1], waveform.lows.size - 1))
        self._cached = _wave_image(full, lows, width, height, self._low_color)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(SURFACE_1))
        if self._waveform is None or self.deck is None or not self.deck.loaded:
            return
        if self._cached is None:
            self._render_cache()
        if self._cached is not None:
            painter.drawImage(0, 0, self._cached)
        length = max(self.deck.length, 1)
        painter.setPen(QPen(QColor(PRIMARY_ORANGE), 1))
        cue_x = self.deck.cue / length * self.width()
        painter.drawLine(QPointF(cue_x, 0), QPointF(cue_x, self.height()))
        rate = self.deck.sample_rate
        for cue in self.cues:
            x_cue = cue.position * rate / length * self.width()
            painter.setPen(QPen(QColor(_cue_color(cue)), 1))
            painter.drawLine(QPointF(x_cue, 0), QPointF(x_cue, self.height()))
            _paint_flag(painter, x_cue, cue)
        painter.setPen(QPen(QColor(TEXT_PRIMARY), 2))
        x = self.deck.position / length * self.width()
        painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.width() > 0:
            self.seek_requested.emit(min(max(event.position().x() / self.width(), 0.0), 1.0))


class PhaseMeter(QWidget):
    """Una aguja: en el centro los golpes caen juntos; a los costados, zapatean."""
    RANGE_MS = 80.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(22)
        self._offset: Optional[float] = None
        self._state = "idle"

    def show_reading(self, offset_ms: Optional[float], state: str):
        self._offset, self._state = offset_ms, state
        self.update()

    def paintEvent(self, event):
        from services.transition_advisor import PHASE_OK_MS  # noqa: PLC0415
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        track = QRectF(0, height / 2 - 3, width, 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(SURFACE_3))
        painter.drawRoundedRect(track, 3, 3)
        center = width / 2
        zone = PHASE_OK_MS / self.RANGE_MS * (width / 2)
        safe = QColor(STATUS_VALID)
        safe.setAlpha(90)
        painter.setBrush(safe)
        painter.drawRect(QRectF(center - zone, height / 2 - 3, zone * 2, 6))
        painter.setPen(QPen(QColor(TEXT_MUTED), 1))
        painter.drawLine(QPointF(center, 2), QPointF(center, height - 2))
        if self._offset is None:
            return
        clamped = max(-self.RANGE_MS, min(self.RANGE_MS, self._offset))
        x = center + clamped / self.RANGE_MS * (width / 2 - 5)
        colors = {"ok": STATUS_VALID, "warn": PRIMARY_ORANGE, "clash": PRIMARY_RED}
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colors.get(self._state, TEXT_MUTED)))
        painter.drawEllipse(QPointF(x, height / 2), 6, 6)
