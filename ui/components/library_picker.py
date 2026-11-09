"""
ui/components/library_picker.py
===============================
Elegir una canción de la librería escribiendo cualquier parte de su nombre, y una
etiqueta que se acorta sola. Las usan Descubrir y la Consola.
"""

from typing import Optional

from PySide6.QtCore import QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QCompleter, QLabel, QLineEdit, QSizePolicy

from ui.theme.colors import (
    ACCENT, BORDER_DEFAULT, HOVER_SOFT, SURFACE_BASE, TEXT_MUTED, TEXT_PRIMARY,
)
from ui.theme.icons import Icons, icon


class ElidedLabel(QLabel):
    """Etiqueta que se acorta con puntos suspensivos en vez de ensanchar la columna."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text: str):
        self._full = text
        self.setToolTip(text)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def _elide(self):
        self.setText(QFontMetrics(self.font()).elidedText(self._full, Qt.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()


class LibraryPicker(QLineEdit):
    picked = Signal(dict)

    def __init__(self, placeholder: str = "Elegí una canción de tu librería", parent=None):
        super().__init__(parent)
        self.setObjectName("wl_searchInput")
        self.setPlaceholderText(placeholder)
        self.setFixedHeight(40)
        self.setClearButtonEnabled(True)
        self.addAction(icon(Icons.SEARCH, TEXT_MUTED, 16), QLineEdit.LeadingPosition)
        self.setTextMargins(4, 0, 0, 0)
        self._by_label: dict = {}
        self._current: Optional[dict] = None
        self._model = QStringListModel(self)
        completer = QCompleter(self._model, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setMaxVisibleItems(10)
        completer.popup().setStyleSheet(
            f"QListView {{ background-color: {SURFACE_BASE}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_DEFAULT}; padding: 4px; outline: 0; }}"
            f"QListView::item {{ padding: 6px 8px; }}"
            f"QListView::item:selected {{ background-color: {HOVER_SOFT}; color: {ACCENT}; }}"
        )
        self.setCompleter(completer)
        completer.activated[str].connect(self._on_picked)
        self.returnPressed.connect(self._on_return)

    def refresh(self, rows: list):
        self._by_label = {}
        for row in rows:
            artist = row.get("artist") or ""
            label = f"{artist} — {row.get('title')}" if artist and artist != "—" else str(row.get("title"))
            self._by_label.setdefault(label, row)
        self._model.setStringList(sorted(self._by_label, key=str.casefold))

    def set_current(self, row: Optional[dict]):
        """Para no volver a avisar de la misma canción (Enter después del autocompletado)."""
        self._current = row
        # Diferido: el autocompletado escribe su texto después de avisar.
        QTimer.singleShot(0, self.clear)

    def _on_picked(self, label: str):
        row = self._by_label.get(label)
        # Por valor: lo que viaja por una señal de Qt llega como copia.
        if row and row != self._current:
            self.picked.emit(row)

    def _on_return(self):
        text = self.text().strip()
        if not text:
            return
        completer = self.completer()
        completer.setCompletionPrefix(text)
        self._on_picked(text if text in self._by_label else completer.currentCompletion())
