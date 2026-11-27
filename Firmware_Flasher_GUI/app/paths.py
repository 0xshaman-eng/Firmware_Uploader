"""Resolves bundled resource paths for both a normal source checkout and a
PyInstaller --onefile executable, which extracts data files into a
temporary sys._MEIPASS directory at runtime."""

import os
import sys


def resource_path(*parts: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "app", "resources", *parts)
