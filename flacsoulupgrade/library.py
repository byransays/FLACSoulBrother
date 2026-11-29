"""Find the mp3 files in a music library folder."""

from pathlib import Path


def resolve_folder(raw: str) -> Path:
    """Turn what the user typed into an absolute folder path.

    Strips surrounding whitespace and quotes (drag-and-drop into a terminal
    often adds them) and expands ``~``. Raises ValueError if the path is not
    an existing folder.
    """
    cleaned = raw.strip().strip("'\"").strip()
    if not cleaned:
        raise ValueError("No folder given.")
    path = Path(cleaned).expanduser()
    if not path.exists():
        raise ValueError(f"Folder not found: {path}")
    if not path.is_dir():
        raise ValueError(f"Not a folder: {path}")
    return path.resolve()


def find_mp3s(folder: Path) -> list[Path]:
    """Return every .mp3 file under ``folder``, sorted, searching subfolders."""
    return sorted(
        p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".mp3"
    )
