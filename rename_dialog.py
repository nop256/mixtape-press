"""Preview and apply filename cleanup rules to an MP3 folder."""

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QTableView, QVBoxLayout,
)

from rename import RenameItem, apply_renames, preview_renames


class RenameTable(QAbstractTableModel):
    headers = ("Original filename", "Proposed filename", "Status")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []

    def replace(self, items):
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.headers[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.items[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return (item.source, item.target, item.status)[index.column()]
        if index.column() == 2 and role == Qt.ItemDataRole.ForegroundRole:
            if item.status in {"Ready", "Renamed"}:
                return QColor("#286246")
            if item.status != "Unchanged":
                return QColor("#9b411b")
        return None


class RenameJob(QThread):
    def __init__(self, operation, *args):
        super().__init__()
        self.operation = operation
        self.args = args
        self.result: list[RenameItem] = []
        self.error = ""

    def run(self):
        try:
            self.result = self.operation(*self.args)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class RenameDialog(QDialog):
    def __init__(self, folder: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Batch rename MP3s")
        self.resize(860, 475)
        self.setMinimumSize(550, 330)
        self.folder = folder
        self.job = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Batch rename MP3s", objectName="section"))
        folder_label = QLabel(str(folder), objectName="fieldValue")
        folder_label.setTextFormat(Qt.TextFormat.PlainText)
        folder_label.setWordWrap(True)
        folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(folder_label)

        rule = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("Square brackets and their contents  [ … ]", "brackets")
        self.mode.addItem("Parentheses and their contents  ( … )", "parentheses")
        self.mode.addItem("Exact text", "text")
        rule_label = QLabel("&Remove")
        rule_label.setBuddy(self.mode)
        rule.addWidget(rule_label)
        rule.addWidget(self.mode)
        self.literal = QLineEdit()
        self.literal.setPlaceholderText("Text to remove")
        self.literal.setAccessibleName("Exact text to remove")
        rule.addWidget(self.literal, 1)
        rule.addStretch()
        self.preview = QPushButton("Preview")
        self.preview.setDefault(True)
        self.preview.clicked.connect(self._preview)
        rule.addWidget(self.preview)
        layout.addLayout(rule)

        self.model = RenameTable(self)
        table = QTableView()
        table.setModel(self.model)
        table.setAccessibleName("Filename preview and results")
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table, 1)

        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        footer = QHBoxLayout()
        footer.addStretch()
        self.close_button = QPushButton("Close")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        footer.addWidget(self.close_button)
        self.apply = QPushButton("Apply renames", objectName="start")
        self.apply.setAutoDefault(False)
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self._apply)
        footer.addWidget(self.apply)
        layout.addLayout(footer)

        self.mode.currentIndexChanged.connect(self._rule_changed)
        self.literal.textChanged.connect(self._rule_changed)
        self._rule_changed()
        self._preview()

    def _rule_changed(self):
        custom = self.mode.currentData() == "text"
        self.literal.setVisible(custom)
        self.model.replace([])
        self.apply.setEnabled(False)
        self.apply.setText("Apply renames")
        self.preview.setEnabled(not custom or bool(self.literal.text()))
        if custom and not self.literal.text():
            self.summary.setText("Enter the exact text to remove from each filename.")
        else:
            self.summary.setText("Preview this rule to see which filenames will change.")

    def _preview(self):
        if self.job is None and self.preview.isEnabled():
            self.summary.setText("Reading filenames…")
            self._start(preview_renames, self.folder, self.mode.currentData(), self.literal.text())

    def _apply(self):
        if self.job is None and self.apply.isEnabled():
            self.summary.setText("Renaming files…")
            self._start(apply_renames, self.folder, self.model.items)

    def _start(self, operation, *args):
        self.job = RenameJob(operation, *args)
        self.job.finished.connect(self._finished)
        for control in (self.mode, self.literal, self.preview, self.apply, self.close_button):
            control.setEnabled(False)
        self.job.start()

    def _finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        for control in (self.mode, self.literal, self.preview, self.close_button):
            control.setEnabled(True)
        self.model.replace(job.result)
        self.apply.setText("Apply renames")
        if job.error:
            self.summary.setText(job.error)
            return
        if not job.result:
            self.summary.setText("This folder contains no MP3 files.")
            return

        previewing = job.operation is preview_renames
        action = "Ready" if previewing else "Renamed"
        count = sum(item.status == action for item in job.result)
        unchanged = sum(item.status == "Unchanged" for item in job.result)
        issues = len(job.result) - count - unchanged
        if previewing and unchanged == len(job.result):
            self.summary.setText("No filenames match this rule.")
        else:
            self.summary.setText(
                f"{count} {action.lower()}  ·  {unchanged} unchanged  ·  {issues} need attention"
            )
        if previewing and count:
            self.apply.setText(f"Rename {count} {'file' if count == 1 else 'files'}")
            self.apply.setEnabled(True)

    def reject(self):
        if self.job is None:
            super().reject()

    def closeEvent(self, event):
        if self.job is None:
            super().closeEvent(event)
        else:
            event.ignore()
