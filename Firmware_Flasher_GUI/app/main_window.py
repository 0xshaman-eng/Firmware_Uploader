"""Main application window: dual-pane STM32CubeProgrammer-style layout.

Only exposes what the real protocol actually supports -- file select, port
select, Connect/Disconnect, Start Programming, live chunk table + log,
and an overall progress bar. No VERIFY/ERASE CHIP buttons and no Target
Information panel: the protocol has no standalone opcodes for those (the
FOOTER's SHA-256 check *is* the verify step), and USB CDC has no
baud/parity/flow-control to configure.
"""

import math
import os
import threading
from enum import Enum, auto

import serial.tools.list_ports
from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .paths import resource_path
from .protocol.uploader import DATA_CHUNK_SIZE, load_firmware
from .widgets.chunk_table import ChunkTableView
from .widgets.log_console import LogConsole
from .worker import ConnectWorker, UploadWorker

MAX_FILE_HISTORY = 5


class ConnectionState(Enum):
    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    UPLOADING = auto()
    DISCONNECTING = auto()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Custom Firmware Programmer Utility")
        self.setWindowIcon(QIcon(resource_path("icon.png")))
        self.resize(1100, 700)

        self._uploader = None
        self._firmware = None
        self._connect_worker = None
        self._upload_worker = None
        self._cancel_event = None
        self._state = ConnectionState.DISCONNECTED
        self._settings = QSettings("FirmwareFlasherGUI", "FirmwareFlasherGUI")

        self._build_ui()
        self._scan_ports()
        self._set_state(ConnectionState.DISCONNECTED)
        self.log_console.append_log("System ready. Select a firmware image and a COM port.")
        self._restore_last_file()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        panes = QHBoxLayout()
        root.addLayout(panes, stretch=1)

        panes.addLayout(self._build_left_pane(), stretch=3)
        panes.addLayout(self._build_right_pane(), stretch=1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        root.addWidget(self.progress_bar)

    def _build_left_pane(self):
        layout = QVBoxLayout()

        file_box = QGroupBox("Memory & File Management")
        file_layout = QVBoxLayout(file_box)

        path_row = QHBoxLayout()
        self.file_history_combo = QComboBox()
        self.file_history_combo.setEditable(False)
        self.file_history_combo.setInsertPolicy(QComboBox.NoInsert)
        self.file_history_combo.setPlaceholderText("No firmware image loaded (*.bin, *.hex)")
        self.file_history_combo.activated.connect(self._on_history_activated)
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self._on_browse_clicked)
        path_row.addWidget(self.file_history_combo, stretch=1)
        path_row.addWidget(browse_btn)
        file_layout.addLayout(path_row)

        meta_row = QHBoxLayout()
        self.format_label = QLabel("Format: --")
        self.size_label = QLabel("Size: --")
        self.chunks_label = QLabel("Chunks: --")
        meta_row.addWidget(self.format_label)
        meta_row.addWidget(self.size_label)
        meta_row.addWidget(self.chunks_label)
        file_layout.addLayout(meta_row)

        self.browse_btn = browse_btn
        layout.addWidget(file_box)

        chunk_box = QGroupBox("Data / Chunk Transmission Console")
        chunk_layout = QVBoxLayout(chunk_box)
        self.chunk_table = ChunkTableView()
        chunk_layout.addWidget(self.chunk_table)
        layout.addWidget(chunk_box, stretch=1)

        log_box = QGroupBox("System Log")
        log_layout = QVBoxLayout(log_box)
        self.log_console = LogConsole()
        log_layout.addWidget(self.log_console)
        layout.addWidget(log_box, stretch=1)

        return layout

    def _build_right_pane(self):
        layout = QVBoxLayout()

        iface_box = QGroupBox("Interface Configuration")
        iface_layout = QVBoxLayout(iface_box)

        port_row = QHBoxLayout()
        self.port_combo = QComboBox()
        refresh_btn = QPushButton("⟳")
        refresh_btn.setFixedWidth(32)
        refresh_btn.clicked.connect(self._scan_ports)
        port_row.addWidget(self.port_combo, stretch=1)
        port_row.addWidget(refresh_btn)
        iface_layout.addLayout(port_row)

        self.refresh_btn = refresh_btn

        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        iface_layout.addWidget(self.connect_btn)

        layout.addWidget(iface_box)

        action_box = QGroupBox("Action Controls")
        action_layout = QVBoxLayout(action_box)
        self.start_btn = QPushButton("START PROGRAMMING")
        self.start_btn.setMinimumHeight(40)
        self.start_btn.clicked.connect(self._on_start_clicked)
        action_layout.addWidget(self.start_btn)
        layout.addWidget(action_box)

        layout.addStretch(1)
        return layout

    # ------------------------------------------------------------------
    # State machine
    # ------------------------------------------------------------------
    def _set_state(self, state: ConnectionState):
        self._state = state

        controls_enabled = state == ConnectionState.DISCONNECTED
        self.browse_btn.setEnabled(controls_enabled)
        self.file_history_combo.setEnabled(controls_enabled)
        self.port_combo.setEnabled(controls_enabled)
        self.refresh_btn.setEnabled(controls_enabled)

        if state == ConnectionState.DISCONNECTED:
            self.connect_btn.setText("Connect")
            self.connect_btn.setEnabled(True)
        elif state == ConnectionState.CONNECTING:
            self.connect_btn.setText("Connect")
            self.connect_btn.setEnabled(False)
        elif state == ConnectionState.CONNECTED:
            self.connect_btn.setText("Disconnect")
            self.connect_btn.setEnabled(True)
        elif state == ConnectionState.UPLOADING:
            self.connect_btn.setText("Disconnect")
            self.connect_btn.setEnabled(True)
        elif state == ConnectionState.DISCONNECTING:
            self.connect_btn.setText("Disconnect")
            self.connect_btn.setEnabled(False)

        self.start_btn.setEnabled(
            state == ConnectionState.CONNECTED and self._firmware is not None
        )

    # ------------------------------------------------------------------
    # File selection
    # ------------------------------------------------------------------
    def _on_browse_clicked(self):
        start_dir = self._settings.value("last_file_dir", "")
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Firmware Image", start_dir, "Firmware Images (*.bin *.hex);;All Files (*)"
        )
        if not path:
            return
        self._load_firmware_file(path)

    def _on_history_activated(self, index: int):
        path = self.file_history_combo.itemText(index)
        if path:
            self._load_firmware_file(path)

    def _restore_last_file(self):
        history = self._get_file_history()
        self._refresh_history_combo(history)
        if history and os.path.isfile(history[0]):
            self.log_console.append_log("Restoring previously used firmware image...")
            self._load_firmware_file(history[0])

    def _get_file_history(self) -> list:
        history = self._settings.value("file_history", [])
        # QSettings collapses a single-item list back to a plain string on
        # some platforms/backends -- normalize back to a list either way.
        if isinstance(history, str):
            history = [history] if history else []
        return list(history)

    def _remember_file_path(self, path: str):
        history = self._get_file_history()
        if path in history:
            history.remove(path)
        history.insert(0, path)
        history = history[:MAX_FILE_HISTORY]
        self._settings.setValue("file_history", history)
        self._settings.setValue("last_file_dir", os.path.dirname(path))
        self._refresh_history_combo(history, current=path)

    def _refresh_history_combo(self, history: list, current: str = None):
        combo = self.file_history_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(history)
        if current is not None:
            combo.setCurrentText(current)
        combo.blockSignals(False)

    def _load_firmware_file(self, path: str):
        try:
            firmware = load_firmware(path)
        except Exception as e:
            QMessageBox.critical(self, "Load Failed", f"Could not load firmware:\n{e}")
            return

        self._firmware = firmware
        fmt = "HEX File (Intel Format)" if path.lower().endswith(".hex") else "Raw Binary (BIN)"
        self.format_label.setText(f"Format: {fmt}")
        self.size_label.setText(f"Size: {len(firmware):,} bytes")
        chunks = math.ceil(len(firmware) / DATA_CHUNK_SIZE)
        self.chunks_label.setText(f"Chunks: {chunks:,}")
        self.log_console.append_log(f"Loaded firmware image: {path} ({len(firmware):,} bytes)")

        self._remember_file_path(path)
        self._set_state(self._state)

    # ------------------------------------------------------------------
    # Port scanning
    # ------------------------------------------------------------------
    def _scan_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        current = self.port_combo.currentText()
        self.port_combo.clear()
        self.port_combo.addItems(ports)
        if current in ports:
            self.port_combo.setCurrentText(current)
        if ports:
            self.log_console.append_log(f"Auto-scanned {len(ports)} active COM port(s).")
        else:
            self.log_console.append_log("No COM ports detected.")

    # ------------------------------------------------------------------
    # Connect / Disconnect
    # ------------------------------------------------------------------
    def _on_connect_clicked(self):
        if self._state == ConnectionState.DISCONNECTED:
            self._start_connect()
        elif self._state in (ConnectionState.CONNECTED, ConnectionState.UPLOADING):
            self._start_disconnect()

    def _start_connect(self):
        port = self.port_combo.currentText()
        if not port:
            QMessageBox.warning(self, "No Port Selected", "Select a COM port first.")
            return

        self._cancel_event = threading.Event()
        self._set_state(ConnectionState.CONNECTING)

        self._connect_worker = ConnectWorker(port, self._cancel_event)
        self._connect_worker.log_message.connect(self.log_console.append_log)
        self._connect_worker.connected.connect(self._on_connected)
        self._connect_worker.connect_failed.connect(self._on_connect_failed)
        self._connect_worker.finished.connect(self._connect_worker.deleteLater)
        self._connect_worker.start()

    def _on_connected(self, uploader):
        self._uploader = uploader
        self._set_state(ConnectionState.CONNECTED)

    def _on_connect_failed(self, message):
        self.log_console.append_log(f"Connect failed: {message}")
        self._set_state(ConnectionState.DISCONNECTED)

    def _start_disconnect(self):
        if self._state == ConnectionState.UPLOADING:
            # Cooperative cancel only -- takes effect at the next
            # send_data_chunk() call. If cancellation lands during
            # send_header()/send_footer() (30s/60s blocking waits), it won't
            # take effect until that call returns; this is a known
            # limitation of reusing the protocol logic unmodified.
            self._cancel_event.set()
            self.connect_btn.setText("Stopping...")
            self.connect_btn.setEnabled(False)
            self.log_console.append_log(
                "Disconnect requested -- stopping after current operation."
            )
            return

        self._set_state(ConnectionState.DISCONNECTING)
        if self._uploader is not None:
            self._uploader.close()
            self._uploader = None
        self.log_console.append_log("Disconnected.")
        self._set_state(ConnectionState.DISCONNECTED)

    # ------------------------------------------------------------------
    # Upload
    # ------------------------------------------------------------------
    def _on_start_clicked(self):
        if self._uploader is None or self._firmware is None:
            return

        self.chunk_table.clear()
        self.progress_bar.setValue(0)
        self._set_state(ConnectionState.UPLOADING)

        self._upload_worker = UploadWorker(self._uploader, self._firmware, self._cancel_event)
        self._upload_worker.log_message.connect(self.log_console.append_log)
        self._upload_worker.chunk_sent.connect(self.chunk_table.add_chunk)
        self._upload_worker.progress_changed.connect(self.progress_bar.setValue)
        self._upload_worker.upload_finished.connect(self._on_upload_finished)
        self._upload_worker.finished.connect(self._on_upload_thread_finished)
        self._upload_worker.start()

    def _on_upload_finished(self, success, message):
        self.log_console.append_log(message)

    def _on_upload_thread_finished(self):
        # Real cleanup (port close, state transition) is deliberately
        # deferred to here -- QThread's built-in `finished` signal, emitted
        # after run() actually returns -- rather than done from
        # upload_finished, so the port is never closed while the worker
        # thread might still be mid-cleanup.
        if self._uploader is not None:
            self._uploader.close()
            self._uploader = None
        self._upload_worker.deleteLater()
        self._upload_worker = None
        self._set_state(ConnectionState.DISCONNECTED)

    # ------------------------------------------------------------------
    # Window close
    # ------------------------------------------------------------------
    def closeEvent(self, event):
        if self._state == ConnectionState.UPLOADING:
            reply = QMessageBox.question(
                self,
                "Upload In Progress",
                "An upload is in progress. Closing now may leave the device "
                "partially flashed. Quit anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return

            self._cancel_event.set()
            if self._upload_worker is not None:
                if not self._upload_worker.wait(5000):
                    self._upload_worker.terminate()
                    self._upload_worker.wait()

        if self._uploader is not None:
            self._uploader.close()
            self._uploader = None

        event.accept()
