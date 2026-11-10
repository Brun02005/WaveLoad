"""
ui/dialogs/metadata_cleanup_dialog.py
=====================================
Muestra lo que cambiaría la limpieza de nombres, una fila por pista, y deja elegir qué
aplicar. Nada se cambia sin pasar por acá.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from ui.components.buttons import WLGhostButton, WLPrimaryButton, WLSecondaryButton
from ui.theme.colors import BORDER_SUBTLE, SURFACE_1, SURFACE_2, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY

COLUMNS = ("", "Artista", "Título", "Queda como", "Por qué")


class MetadataCleanupDialog(QDialog):
    def __init__(self, fixes: list, parent=None):
        super().__init__(parent)
        self.fixes = fixes
        self.setWindowTitle("Limpiar nombres")
        self.resize(1000, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 12)
        root.setSpacing(10)
        intro = QLabel(
            f"Encontré {len(fixes)} pistas con nombres para corregir. Revisá cada una y "
            "destildá las que no te convenzan. Se cambia el nombre en la librería y, en los MP3, "
            "también en el archivo, para que lo vea Rekordbox. El archivo no se renombra."
        )
        intro.setWordWrap(True)
        intro.setObjectName("wl_caption")
        root.addWidget(intro)

        self.table = QTableWidget(len(fixes), len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setStyleSheet(
            f"QTableWidget {{ background-color: {SURFACE_1}; color: {TEXT_SECONDARY};"
            f" border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; }}"
            f"QTableWidget::item {{ padding: 0 8px; border-bottom: 1px solid {BORDER_SUBTLE}; }}"
            f"QHeaderView::section {{ background-color: {SURFACE_2}; color: {TEXT_MUTED};"
            f" border: none; padding: 6px 8px; font-weight: 600; }}"
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Interactive)
        self.table.setColumnWidth(4, 210)
        for row, fix in enumerate(fixes):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Checked)
            self.table.setItem(row, 0, check)
            new_name = f"{fix.new_artist} — {fix.new_title}" if fix.new_artist else fix.new_title
            for column, text in ((1, fix.old_artist), (2, fix.old_title), (3, new_name),
                                 (4, ", ".join(fix.reasons))):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if column == 3:
                    # Lo que va a quedar es lo que hay que leer: resalta.
                    item.setForeground(QColor(TEXT_PRIMARY))
                self.table.setItem(row, column, item)
        root.addWidget(self.table, 1)

        foot = QHBoxLayout()
        none = WLGhostButton("Destildar todas")
        none.clicked.connect(lambda: self._check_all(False))
        every = WLGhostButton("Tildar todas")
        every.clicked.connect(lambda: self._check_all(True))
        foot.addWidget(every)
        foot.addWidget(none)
        foot.addStretch()
        cancel = WLSecondaryButton("Cancelar")
        cancel.clicked.connect(self.reject)
        self.apply = WLPrimaryButton("Aplicar")
        self.apply.clicked.connect(self.accept)
        foot.addWidget(cancel)
        foot.addWidget(self.apply)
        root.addLayout(foot)
        self.table.itemChanged.connect(self._update_button)
        self._update_button()

    def _check_all(self, on: bool):
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _update_button(self, *_):
        count = len(self.selected())
        self.apply.setText(f"Aplicar a {count}" if count != len(self.fixes) else "Aplicar a todas")
        self.apply.setEnabled(bool(count))

    def selected(self) -> list:
        return [fix for row, fix in enumerate(self.fixes)
                if self.table.item(row, 0) and self.table.item(row, 0).checkState() == Qt.Checked]
