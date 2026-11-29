"""The progress file: one row per album, saved after every album.

It lives in the output folder as ``flacsoulbrother-progress.csv`` so it can be
opened in a spreadsheet. On the next run, albums marked ``done`` are skipped and
everything else (not found, failed, or skipped for a low match score) is
tried again, so nothing is missed.
"""

import csv
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List

from flacsoulbrother.library import Album

FILENAME = "flacsoulbrother-progress.csv"
OLD_FILENAMES = ("flacsoulupgrade-progress.csv",)  # from before the rename
FIELDS = [
    "status",
    "album_artist",
    "album",
    "source_folder",
    "mp3_tracks",
    "flac_files",
    "match_score",
    "quality",
    "attempts",
    "last_error",
    "updated",
]

PENDING = "pending"
DONE = "done"
NOT_FOUND = "not_found"
FAILED = "failed"
SKIPPED = "skipped_low_match"
PARTIAL = "partial"  # some of my songs were upgraded, the rest are retried next run


class Progress:
    def __init__(self, path: Path, rows: Dict[str, dict]):
        self.path = path
        self.rows = rows  # keyed by source_folder, kept in insertion order

    @classmethod
    def load(cls, output: Path) -> "Progress":
        path = output / FILENAME
        if not path.exists():
            for old in OLD_FILENAMES:
                if (output / old).exists():
                    (output / old).rename(path)  # keep progress from before the rename
                    break
        rows = {}
        if path.exists():
            with path.open(newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    rows[row["source_folder"]] = {k: row.get(k, "") for k in FIELDS}
        return cls(path, rows)

    def merge_scan(self, albums: Iterable[Album]) -> int:
        """Add newly found albums as pending. Returns how many were new."""
        added = 0
        for album in albums:
            if album.key in self.rows:
                row = self.rows[album.key]
                row["mp3_tracks"] = str(album.track_count)
                continue
            self.rows[album.key] = {
                "status": PENDING,
                "album_artist": album.artist,
                "album": album.album,
                "source_folder": album.key,
                "mp3_tracks": str(album.track_count),
                "flac_files": "0",
                "match_score": "",
                "quality": "",
                "attempts": "0",
                "last_error": "",
                "updated": "",
            }
            added += 1
        return added

    def _rows(self, keys=None) -> List[dict]:
        if keys is None:
            return list(self.rows.values())
        return [row for key, row in self.rows.items() if key in keys]

    def remaining(self, keys=None) -> List[dict]:
        """Albums not done yet. ``keys`` limits it to the albums from this scan, so
        albums left over from a different folder in the same output aren't picked up."""
        return [row for row in self._rows(keys) if row["status"] != DONE]

    def counts(self, keys=None) -> Dict[str, int]:
        counts = {}
        for row in self._rows(keys):
            counts[row["status"]] = counts.get(row["status"], 0) + 1
        return counts

    def record(self, row: dict, status: str, flac_files: int = 0, error: str = "",
               score=None, quality: str = "") -> None:
        row["status"] = status
        row["flac_files"] = str(flac_files)
        row["match_score"] = "" if score is None else str(score)
        row["quality"] = quality
        row["attempts"] = str(int(row.get("attempts") or 0) + 1)
        row["last_error"] = error
        row["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.save()

    def save(self) -> None:
        """Write atomically so a crash or Ctrl+C never leaves a half-written file."""
        tmp = self.path.with_suffix(".csv.tmp")
        with tmp.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(self.rows.values())
        os.replace(tmp, self.path)
