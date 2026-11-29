"""Read the mp3 library: find album folders and their album artist / album name.

Nothing in here writes to the library. The originals are only ever read.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class Album:
    key: str  # album folder relative to the library root, used as the stable id
    artist: str
    album: str
    source: Path
    track_count: int
    tracks: List[Path] = field(default_factory=list)


def resolve_folder(raw: str) -> Path:
    """Turn what the user typed into an absolute path to an existing folder.

    Strips surrounding whitespace and quotes (dragging a folder into a terminal
    often adds them) and expands ``~``. Raises ValueError otherwise.
    """
    path = _clean_path(raw)
    if not path.exists():
        raise ValueError(f"Folder not found: {path}")
    if not path.is_dir():
        raise ValueError(f"Not a folder: {path}")
    return path.resolve()


def resolve_output_folder(raw: str, library: Path) -> Path:
    """Resolve the output folder, creating it if needed.

    Refuses the library itself or any folder inside it, so the originals are
    never mixed with or overwritten by downloads.
    """
    path = _clean_path(raw).resolve()
    library = library.resolve()
    if path == library or library in path.parents:
        raise ValueError(
            "The output folder can't be the mp3 library or inside it. "
            "Pick a separate folder so the originals stay untouched."
        )
    if path.exists() and not path.is_dir():
        raise ValueError(f"Not a folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _clean_path(raw: str) -> Path:
    cleaned = raw.strip().strip("'\"").strip()
    if not cleaned:
        raise ValueError("No folder given.")
    return Path(cleaned).expanduser()


def find_mp3s(folder: Path) -> List[Path]:
    """Return every .mp3 file under ``folder``, sorted, searching subfolders."""
    return sorted(
        p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".mp3"
    )


def scan_albums(library: Path) -> List[Album]:
    """Group the library's mp3s by folder and work out each album's name.

    The album artist and album come from the first track's tags (album artist,
    falling back to artist). If tags are missing, the folder names are used:
    ``.../Artist/Album/track.mp3``.
    """
    by_folder = {}
    for mp3 in find_mp3s(library):
        by_folder.setdefault(mp3.parent, []).append(mp3)

    albums = []
    for folder, tracks in sorted(by_folder.items()):
        tag_artist, tag_album = _read_tags(tracks)
        parts = folder.relative_to(library).parts
        folder_album = parts[-1] if parts else ""
        folder_artist = parts[-2] if len(parts) >= 2 else ""
        artist = tag_artist or folder_artist or "Unknown Artist"
        album = tag_album or folder_album or "Unknown Album"
        key = folder.relative_to(library).as_posix() or "."
        albums.append(Album(key, artist, album, folder, len(tracks), tracks))
    return albums


def _read_tags(tracks: List[Path]):
    """Return (album artist, album) from the first track that has them."""
    try:
        from mutagen.easyid3 import EasyID3
    except ImportError:  # tags are optional; fall back to folder names
        return "", ""

    for track in tracks:
        try:
            tags = EasyID3(track)
        except Exception:  # untagged or unreadable file
            continue
        artist = _first(tags.get("albumartist")) or _first(tags.get("artist"))
        album = _first(tags.get("album"))
        if album:
            return artist, album
    return "", ""


def _first(values: Optional[list]) -> str:
    return values[0].strip() if values else ""
