"""Desktop interface for Mixtape Press."""

import math
import queue
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPalette
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit,
    QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from engine import run_batch
from rename_dialog import RenameDialog


ICON_PATH = Path(__file__).resolve().parent / "assets" / "mixtape-press.svg"
DEFAULT_OUTPUT = Path.home() / "Music" / "Mixtape Press"
STARTER_PLAYLIST = Path.home() / "Documents" / "Mixtape Press" / "playlist.txt"
LOG_LIMIT = 500

STYLE = """
QWidget#window { background-color: #f6f6f0; }
QFrame#masthead { background-color: #183e33; border-radius: 14px; }
QLabel#title { color: #ffffff; font-size: 32px; font-weight: bold; }
QLabel#format { color: #d2e4d2; font-size: 14px; }
QFrame#paths { background-color: #ffffff; border: 1px solid #d2d9d0; border-radius: 12px; }
QFrame#divider { background: #e2e6df; max-height: 1px; }
QLabel#fieldTitle { font-size: 15px; font-weight: bold; }
QLabel#fieldValue { color: #526358; font-size: 13px; }
QLabel#section { color: #21342c; font-size: 18px; font-weight: bold; }
QLabel#count { color: #506357; font-size: 13px; }
QLabel#status { color: #344a3f; font-size: 13px; }
QPushButton {
    background: #ffffff; border: 1px solid #b9c4ba; border-radius: 7px;
    color: #264737; font-weight: 600; min-height: 32px; padding: 0 12px;
}
QPushButton:hover { background: #eaf1e8; border-color: #7e9786; }
QPushButton:pressed { background: #dce8da; }
QPushButton#start { background: #286246; border-color: #286246; color: white; min-height: 38px; }
QPushButton#start:hover { background: #1c5139; }
QPushButton#start:pressed { background: #143f2c; }
QPushButton:disabled, QPushButton#start:disabled {
    background: #e5e9e1; color: #657267; border-color: #d7ddd4;
}
QPushButton:focus { border: 2px solid #4188cb; }
QProgressBar { border: none; border-radius: 3px; background: #dfe6dd; max-height: 6px; }
QProgressBar::chunk { border-radius: 3px; background: #408360; }
QPlainTextEdit {
    background: #ffffff; color: #35473b; border: 1px solid #d2d9d0;
    border-radius: 9px; padding: 8px; selection-background-color: #285c46; selection-color: white;
}
"""


class RecordArt(QWidget):
    """The grooves of a record, cropped by the edge of the masthead."""

    def __init__(self):
        super().__init__()
        self.record = QSvgRenderer(str(ICON_PATH), self)
        self.setFixedSize(134, 80)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        # Keep the record center at (77, 59) in the cropped header.
        self.record.render(painter, QRectF(-3, -21, 160, 160))


class ElidedLabel(QLabel):
    def __init__(self, object_name):
        super().__init__(objectName=object_name)
        self.full_text = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_value(self, text):
        self.full_text = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        self.setText(self.fontMetrics().elidedText(
            self.full_text, Qt.TextElideMode.ElideMiddle, max(0, self.width())
        ))


class Window(QWidget):
    def __init__(self):
        super().__init__(objectName="window")
        self.setWindowTitle("Mixtape Press")
        self.resize(710, 626)
        self.setMinimumSize(515, 490)
        self.settings = QSettings("Mixtape Press", "Mixtape Press")
        previous = self.settings.value("playlist", "", type=str)
        self.playlist = Path(previous) if previous else None
        if self.playlist is None and STARTER_PLAYLIST.is_file():
            self.playlist = STARTER_PLAYLIST
        self.output = Path(self.settings.value("output", str(DEFAULT_OUTPUT), type=str))
        self.stop = threading.Event()
        self.events = queue.Queue(maxsize=512)
        self.worker = None
        self.closing = False
        self.totals = {}
        self.current_track = ""
        self.last_detail = ""
        self.failure_report = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        masthead = QFrame(objectName="masthead")
        hero = QHBoxLayout(masthead)
        hero.setContentsMargins(24, 0, 16, 0)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addStretch()
        titles.addWidget(QLabel("Mixtape Press", objectName="title"))
        titles.addWidget(QLabel("Best available audio  /  MP3 V0", objectName="format"))
        titles.addStretch()
        hero.addLayout(titles, 1)
        hero.addWidget(RecordArt())
        layout.addWidget(masthead)

        paths = QFrame(objectName="paths")
        rows = QVBoxLayout(paths)
        rows.setContentsMargins(16, 11, 16, 11)
        rows.setSpacing(10)
        self.edit_playlist = QPushButton("Edit playlist")
        self.edit_playlist.clicked.connect(lambda: self._open_text_file(self.playlist))
        self.playlist_value, self.choose_playlist = self._path_row(
            rows, "Playlist file", "Choose file…", self._browse_playlist, self.edit_playlist
        )
        divider = QFrame(objectName="divider")
        divider.setFixedHeight(1)
        rows.addWidget(divider)
        self.output_value, self.choose_output = self._path_row(
            rows, "Save MP3s to", "Choose folder…", self._browse_output
        )
        layout.addWidget(paths)

        actions = QHBoxLayout()
        self.start = QPushButton("Download MP3s", objectName="start")
        self.start.clicked.connect(self._toggle)
        self.open_folder = QPushButton("Open output folder")
        self.open_folder.clicked.connect(self._open_output)
        self.rename_files = QPushButton("Batch rename…")
        self.rename_files.clicked.connect(self._rename_files)
        actions.addWidget(self.start)
        actions.addStretch()
        actions.addWidget(self.rename_files)
        actions.addWidget(self.open_folder)
        layout.addLayout(actions)
        layout.addSpacing(4)

        activity_head = QHBoxLayout()
        activity_head.addWidget(QLabel("Activity", objectName="section"))
        activity_head.addStretch()
        self.count = QLabel(objectName="count")
        activity_head.addWidget(self.count)
        self.open_report = QPushButton("Open failure report")
        self.open_report.clicked.connect(lambda: self._open_text_file(self.failure_report))
        self.open_report.hide()
        activity_head.addWidget(self.open_report)
        layout.addLayout(activity_head)
        self.status = ElidedLabel("status")
        self.status.set_value("Ready")
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Current track progress")
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        self.progress.setFixedHeight(6)
        layout.addWidget(self.progress)
        self.log = QPlainTextEdit()
        self.log.setAccessibleName("Recent results")
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(LOG_LIMIT)
        self.log.setPlaceholderText("Track results will appear here.")
        self.log.setToolTip(f"Shows the {LOG_LIMIT} most recent lines.")
        layout.addWidget(self.log, 1)

        self.setStyleSheet(STYLE)
        self.timer = QTimer(self, interval=70)
        self.timer.timeout.connect(self._drain_events)
        self._refresh()

    @staticmethod
    def _path_row(parent, name, button_text, callback, extra_button=None):
        row = QHBoxLayout()
        labels = QVBoxLayout()
        labels.setSpacing(2)
        heading = QLabel(name, objectName="fieldTitle")
        value = ElidedLabel("fieldValue")
        labels.addWidget(heading)
        labels.addWidget(value)
        row.addLayout(labels, 1)
        if extra_button is not None:
            row.addWidget(extra_button)
        button = QPushButton(button_text)
        button.setAccessibleName(f"{name} — {button_text}")
        button.clicked.connect(callback)
        row.addWidget(button)
        parent.addLayout(row)
        return value, button

    def _refresh(self):
        self.playlist_value.set_value(str(self.playlist) if self.playlist else
                                      "Choose a text file with one YouTube link per line.")
        self.output_value.set_value(str(self.output))
        self.start.setEnabled(self.worker is not None or self.playlist is not None)
        self.open_folder.setEnabled(self.output.is_dir())
        self.rename_files.setEnabled(self.worker is None and self.output.is_dir())
        self.edit_playlist.setEnabled(self.worker is None and self.playlist is not None and self.playlist.is_file())

    def _browse_playlist(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "Choose playlist file", str(self.playlist or Path.home()),
            "Text playlists (*.txt);;All files (*)",
        )
        if name:
            self.playlist = Path(name)
            self.settings.setValue("playlist", name)
            self._refresh()

    def _browse_output(self):
        directory = QFileDialog.getExistingDirectory(self, "Choose output folder", str(self.output))
        if directory:
            self.output = Path(directory)
            self.settings.setValue("output", directory)
            self._refresh()

    def _open_text_file(self, path):
        if path is None:
            return
        if not path.is_file():
            self.status.set_value(f"File no longer available at {path}")
            return
        # Ask for a text editor explicitly regardless of the file's extension.
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            if path.suffix.lower() == ".txt":
                if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                    return
            self.status.set_value(f"Open {path} with a text editor.")
            return

        editor = Gio.AppInfo.get_default_for_type("text/plain", False)
        try:
            if editor and editor.launch([Gio.File.new_for_path(str(path))], None):
                return
        except GLib.Error as exc:
            self.status.set_value(f"Could not open the text editor. {exc.message}")
            return
        self.status.set_value(f"Open {path} with a text editor.")

    def _open_output(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))):
            self.status.set_value(f"Could not open the folder. Its path is {self.output}")

    def _rename_files(self):
        if self.worker is None:
            dialog = RenameDialog(self.output, self)
            dialog.exec()
            dialog.deleteLater()

    def _toggle(self):
        if self.worker is not None:
            self._request_stop()
            return
        if self.playlist is None:
            return
        if not self.playlist.is_file():
            self.status.set_value("The playlist file is missing. Choose a file to continue.")
            return
        self.log.clear()
        self.failure_report = None
        self.open_report.hide()
        self.totals = {"saved": 0, "skipped": 0, "error": 0}
        self.count.clear()
        self.current_track = ""
        self.last_detail = ""
        self.stop.clear()
        self.progress.setRange(0, 0)
        self.status.set_value("Reading playlist…")
        self.choose_playlist.setEnabled(False)
        self.edit_playlist.setEnabled(False)
        self.choose_output.setEnabled(False)
        self.rename_files.setEnabled(False)
        self.start.setText("Stop download")
        self.worker = threading.Thread(target=self._run, args=(self.playlist, self.output))
        self.worker.start()
        self.timer.start()

    def _run(self, playlist, output):
        def emit(kind, detail):
            self.events.put((kind, detail))

        try:
            run_batch(playlist, output, emit, self.stop)
        except Exception as exc:
            emit("fatal", str(exc) or type(exc).__name__)

    def _request_stop(self):
        self.stop.set()
        self.start.setEnabled(False)
        self.start.setText("Stopping…")
        self.status.set_value("Stopping download…")

    def _drain_events(self):
        lines = []
        for _ in range(256):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "track":
                self.current_track = value
                self.last_detail = ""
                self.progress.setRange(0, 0)
            elif kind == "status":
                self.last_detail = value
            elif kind == "progress":
                try:
                    percent = float(value)
                except ValueError:
                    continue
                if math.isfinite(percent):
                    self.progress.setRange(0, 100)
                    self.progress.setValue(max(0, min(100, round(percent))))
            elif kind in self.totals:
                self.totals[kind] += 1
                label = {"saved": "Saved", "skipped": "Skipped", "error": "Failed"}[kind]
                lines.append(f"{label}   {value}")
                self.count.setText(
                    f"{self.totals['saved']} saved  ·  {self.totals['skipped']} skipped  ·  "
                    f"{self.totals['error']} failed"
                )
            elif kind == "failure_report":
                self.failure_report = Path(value)
                self.open_report.show()
                lines.append(f"Failure report   {value}")
            elif kind in {"summary", "fatal"}:
                self.current_track = ""
                self.last_detail = value
                if kind == "fatal":
                    lines.append(f"Error   {value}")
                elif value:
                    lines.append(value)
            if kind in {"track", "status", "summary", "fatal"}:
                if not self.stop.is_set() or kind in {"summary", "fatal"}:
                    self.status.set_value("  ·  ".join(filter(None, (self.current_track, self.last_detail))))
        if lines:
            self.log.appendPlainText("\n".join(lines))
        if not self.open_folder.isEnabled() and self.output.is_dir():
            self.open_folder.setEnabled(True)
        if self.worker.is_alive() or not self.events.empty():
            return
        self.worker.join()
        self.worker = None
        self.timer.stop()
        self.choose_playlist.setEnabled(True)
        self.choose_output.setEnabled(True)
        self.start.setText("Download MP3s")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._refresh()
        if self.closing:
            self.close()

    def closeEvent(self, event):
        if self.worker is None:
            event.accept()
            return
        self.closing = True
        self._request_stop()
        event.ignore()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Mixtape Press")
    app.setDesktopFileName("mixtape-press")
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setStyle("Fusion")
    # The stylesheet uses light surfaces. Give Fusion controls the same base
    # palette, including table rows, headers, selections and combo box popups.
    palette = QPalette(QColor("#f6f6f0"))
    role = QPalette.ColorRole
    for text_role in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(text_role, QColor("#21342c"))
        palette.setColor(QPalette.ColorGroup.Disabled, text_role, QColor("#5d6c60"))
    palette.setColor(role.AlternateBase, QColor("#edf2ec"))
    palette.setColor(role.Highlight, QColor("#285c46"))
    palette.setColor(role.HighlightedText, QColor("#ffffff"))
    palette.setColor(role.Accent, QColor("#285c46"))
    palette.setColor(role.PlaceholderText, QColor("#5d6c60"))
    app.setPalette(palette)
    font = QFont()
    font.setFamilies(["Inter", "Adwaita Sans", "Noto Sans"])
    font.setPointSize(10)
    app.setFont(font)
    window = Window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
