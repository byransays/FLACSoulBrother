"""Upgrade an mp3 library to FLAC using Soulseek."""

import sys
from pathlib import Path

__version__ = "0.4.0"


def _build_version() -> str:
    """Release builds carry the tag they were published under (BUILD_VERSION)."""
    if not hasattr(sys, "_MEIPASS"):
        return __version__
    stamp = Path(sys._MEIPASS) / "BUILD_VERSION"
    try:
        text = stamp.read_text(encoding="utf-8").strip().lstrip("v") if stamp.is_file() else ""
    except OSError:
        text = ""
    return text or __version__


__version__ = _build_version()
