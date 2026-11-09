"""
ui/widgets/deck_wave.py
=======================
Lo que se ve de un deck: la onda en detalle, que corre bajo una línea fija; el tema
entero, para saltar; y el medidor de cuánto se pisan los golpes.

La onda en detalle se dibuja en beats, no en segundos. Con eso, si dos temas están en
fase, sus marcas quedan una arriba de la otra sin importar el tempo de cada uno.
"""

from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.theme.colors import (
    ACCENT, BORDER_DEFAULT, PRIMARY_ORANGE, PRIMARY_RED, STATUS_VALID, SURFACE_1, SURFACE_3,
    TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY,
)

PIXELS_PER_BEAT = 96
_COLOR_FULL = (92, 98, 106)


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


class ZoomWave(QWidget):
    """La onda alrededor de lo que está sonando."""
    def __init__(self, color: str = ACCENT, parent=None):
        super().__init__(parent)
        self.deck = None
        self.waveform = None
        self._low_color = _rgb(color)
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_track(self, deck, waveform):
        self.deck = deck
        self.waveform = waveform
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(SURFACE_1))
        width, height = self.width(), self.height()
        center_x = width // 2
        deck, waveform = self.deck, self.waveform
        if deck is not None and deck.loaded and waveform is not None and width > 0 and height > 0:
            grid = deck.grid
            spread = PIXELS_PER_BEAT * deck.fold
            now = grid.beat_at(deck.seconds())
            beats = now + (np.arange(width) - center_x) / spread
            indices = ((grid.first_beat + beats * grid.period) * waveform.rate).astype(np.int64)
            valid = (indices >= 0) & (indices < waveform.full.size)
            full = np.where(valid, waveform.full[np.clip(indices, 0, waveform.full.size - 1)], 0.0)
            lows = np.where(valid, waveform.lows[np.clip(indices, 0, waveform.lows.size - 1)], 0.0)
            painter.drawImage(0, 0, _wave_image(full, lows, width, height, self._low_color))

            first = int(np.floor(beats[0]))
            for beat in range(first, int(np.ceil(beats[-1])) + 1):
                x = center_x + (beat - now) * spread
                strong = beat % 4 == 0
                painter.setPen(QPen(QColor(TEXT_SECONDARY if strong else BORDER_DEFAULT), 1))
                painter.drawLine(QPointF(x, 0), QPointF(x, height if strong else height * 0.25))
        painter.setPen(QPen(QColor(TEXT_PRIMARY), 2))
        painter.drawLine(center_x, 0, center_x, height)


class OverviewWave(QWidget):
    """El tema entero. Clic para saltar."""
    seek_requested = Signal(float)   # 0..1

    def __init__(self, color: str = ACCENT, parent=None):
        super().__init__(parent)
        self.deck = None
        self._waveform = None
        self._cached = None
        self._low_color = _rgb(color)
        self.setFixedHeight(44)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clic para saltar a ese punto. Con el deck parado, ahí va a entrar.")

    def set_track(self, deck, waveform):
        self.deck = deck
        self._waveform = waveform
        self._cached = None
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
