"""Background QThread workers that keep the GUI responsive during the
(up to 60s) port-open retry, the (up to 20s) bootloader sync, and the
firmware upload itself."""

from PySide6.QtCore import QThread, Signal

from .protocol.gui_uploader import CancelledError, GuiFirmwareUploader
from .protocol.uploader import UploadError


class ConnectWorker(QThread):
    log_message = Signal(str)
    connected = Signal(object)  # GuiFirmwareUploader instance
    connect_failed = Signal(str)

    def __init__(self, port_name, cancel_event, parent=None):
        super().__init__(parent)
        self._port_name = port_name
        self._cancel_event = cancel_event

    def run(self):
        # _open_port_with_retry() itself only prints these two bookend lines
        # (it doesn't go through log()), so this worker emits the GUI-visible
        # equivalents around construction instead of touching that method.
        self.log_message.emit(
            f"Waiting for {self._port_name} (reset the board now if you haven't)..."
        )
        try:
            uploader = GuiFirmwareUploader(
                self._port_name,
                on_log=self.log_message.emit,
                cancel_event=self._cancel_event,
            )
        except UploadError as e:
            self.connect_failed.emit(str(e))
        else:
            self.log_message.emit(f"{self._port_name} opened successfully.")
            self.connected.emit(uploader)


class UploadWorker(QThread):
    log_message = Signal(str)
    chunk_sent = Signal(int, int, int, int)  # seq, offset, size, crc32
    progress_changed = Signal(int)  # 0-100
    upload_finished = Signal(bool, str)  # success, message

    def __init__(self, uploader, firmware: bytes, cancel_event, parent=None):
        super().__init__(parent)
        self._uploader = uploader
        self._firmware = firmware
        self._total = len(firmware)
        self._bytes_sent = 0
        # Route the (already-connected) uploader's callbacks through this
        # worker's signals for the duration of the upload.
        uploader._on_log = self.log_message.emit
        uploader._on_chunk_sent = self._handle_chunk_sent
        uploader._cancel_event = cancel_event

    def _handle_chunk_sent(self, seq, offset, size, crc):
        self._bytes_sent += size
        self.chunk_sent.emit(seq, offset, size, crc)
        self.progress_changed.emit(int(self._bytes_sent * 100 / self._total))

    def run(self):
        try:
            self._uploader.upload(self._firmware)
        except CancelledError:
            self.upload_finished.emit(False, "Upload cancelled by user")
        except UploadError as e:
            self.upload_finished.emit(False, f"Upload failed: {e}")
        except Exception as e:
            self.upload_finished.emit(False, f"Unexpected error: {e}")
        else:
            self.upload_finished.emit(True, "Upload completed successfully")
