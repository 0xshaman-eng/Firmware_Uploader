"""Scrolling timestamped log console shared by both worker threads."""

import time

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QPlainTextEdit


class LogConsole(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(5000)
        self.setFont(QFont("Consolas", 9))

    def append_log(self, message: str):
        timestamp = time.strftime("%H:%M:%S")
        self.appendPlainText(f"[{timestamp}] {message}")
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
