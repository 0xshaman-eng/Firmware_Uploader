"""Live-updating table of data chunks actually sent to the bootloader.

Uses QAbstractTableModel + QTableView rather than QTableWidget: a 2MB image
is ~8000 chunks, and per-cell QTableWidgetItems would be needlessly slow to
append to at chunk-send rate.
"""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import QAbstractItemView, QTableView

_HEADERS = ["Chunk ID", "Offset", "Size (B)", "CRC32"]


class ChunkTableModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []  # list[tuple[seq, offset, size, crc]]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return _HEADERS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if role != Qt.DisplayRole or not index.isValid():
            return None
        seq, offset, size, crc = self._rows[index.row()]
        col = index.column()
        if col == 0:
            return str(seq)
        if col == 1:
            return f"0x{offset:08X}"
        if col == 2:
            return str(size)
        if col == 3:
            return f"0x{crc:08X}"
        return None

    def add_chunk(self, seq: int, offset: int, size: int, crc: int):
        row = len(self._rows)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rows.append((seq, offset, size, crc))
        self.endInsertRows()

    def clear(self):
        self.beginResetModel()
        self._rows = []
        self.endResetModel()


class ChunkTableView(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = ChunkTableModel(self)
        self.setModel(self._model)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setStretchLastSection(True)

    def add_chunk(self, seq: int, offset: int, size: int, crc: int):
        self._model.add_chunk(seq, offset, size, crc)
        self.scrollToBottom()

    def clear(self):
        self._model.clear()
