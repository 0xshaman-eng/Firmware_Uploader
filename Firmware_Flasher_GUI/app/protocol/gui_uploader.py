"""
GUI-facing wrapper around the tested FirmwareUploader protocol logic.

FirmwareUploader (uploader.py) is never edited -- this subclass only adds
callback hooks so a background QThread can forward log lines and per-chunk
progress to the GUI without touching the underlying protocol code.
"""

from .uploader import FirmwareUploader, crc32_mpeg2, DATA_CHUNK_SIZE


class CancelledError(Exception):
    """Raised to unwind FirmwareUploader.upload() when the user disconnects
    mid-transfer. Checked once per data chunk -- see send_data_chunk() below."""


class GuiFirmwareUploader(FirmwareUploader):
    def __init__(self, port, *, on_log=None, on_chunk_sent=None, cancel_event=None, **kwargs):
        self._on_log = on_log
        self._on_chunk_sent = on_chunk_sent
        self._cancel_event = cancel_event
        super().__init__(port, **kwargs)  # opens the port via _open_port_with_retry

    def log(self, message):
        super().log(message)
        if self._on_log:
            self._on_log(message)

    def send_data_chunk(self, seq_number, chunk):
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise CancelledError("Upload cancelled by user")
        super().send_data_chunk(seq_number, chunk)
        if self._on_chunk_sent:
            # Relative offset within the firmware image -- the host script
            # never learns the device's real flash base address, so this is
            # what the chunk table shows (not an absolute 0x0800xxxx address).
            offset = seq_number * DATA_CHUNK_SIZE
            self._on_chunk_sent(seq_number, offset, len(chunk), crc32_mpeg2(chunk))
