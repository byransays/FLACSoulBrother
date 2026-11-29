"""Read the mp3 library: find album folders and their album artist / album name.

Nothing in here writes to the library. The originals are only ever read.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class Album:
    key: str  # full path of the album folder, used as the stable id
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


def resolve_output_folder(raw: str, library: Optional[Path]) -> Path:
    """Resolve the output folder, creating it if needed.

    Refuses the library itself or any folder inside it, so the originals are
    never mixed with or overwritten by downloads. ``library`` is None when
    retrying skipped albums, which doesn't need the mp3 folder.
    """
    path = _clean_path(raw).resolve()
    library = library.resolve() if library else None
    if library and (path == library or library in path.parents):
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
    """Return every .mp3 file under ``folder``, sorted, searching subfolders.

    Folders that can't be read (permissions, broken links, Windows system
    folders like "My Music" junctions) are skipped instead of stopping the scan.
    """
    found = []
    for root, _dirs, files in os.walk(folder, onerror=lambda err: None):
        for name in files:
            if name.lower().endswith(".mp3"):
                found.append(Path(root) / name)
    return sorted(found)


DISC_FOLDER = re.compile(r"^(cd|disc|disk)\s*[-_.]?\s*\d+\b", re.IGNORECASE)


def scan_albums(folder: Path, recursive: bool = True) -> List[Album]:
    """Work out the albums to upgrade and each one's album artist and album name.

    ``recursive=True`` (root folder): every subfolder holding mp3s is an album.
    Disc subfolders such as ``CD1``/``Disc 2`` are folded into their album.
    ``recursive=False`` (single album folder): all mp3s in the folder, including
    any disc subfolders, are one album.

    Names come from the first tagged track (album artist, falling back to
    artist, and album). Without tags the folder names are used: ``Artist/Album``.
    """
    folder = folder.resolve()
    by_folder = {}
    for mp3 in find_mp3s(folder):
        album_folder = folder if not recursive else mp3.parent
        while recursive and album_folder != folder and DISC_FOLDER.match(album_folder.name):
            album_folder = album_folder.parent
        by_folder.setdefault(album_folder, []).append(mp3)

    albums = []
    for album_folder, tracks in sorted(by_folder.items()):
        tag_artist, tag_album = _read_tags(tracks)
        artist = tag_artist or album_folder.parent.name or "Unknown Artist"
        album = tag_album or album_folder.name or "Unknown Album"
        albums.append(Album(album_folder.as_posix(), artist, album, album_folder,
                            len(tracks), tracks))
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
