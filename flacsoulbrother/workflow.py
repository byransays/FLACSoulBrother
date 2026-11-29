"""The upgrade run, shared by the window and the terminal versions of the app.

For each album still to do: download it as FLAC into a staging folder, score
how well it matches the original, then keep it (score at or above the match
threshold) or throw it away and log it to "skipped files.log". Progress is saved
after every album, and the run pauses after every batch until told to continue.
"""

import hashlib
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from flacsoulbrother import progress as prog
from flacsoulbrother.library import DISC_FOLDER, Album, scan_albums
from flacsoulbrother.matching import score_album, track_title
from flacsoulbrother.soulseek import (
    SockseekDownloader, album_dir, describe_quality, find_executable, list_flacs, safe_name,
)

BATCH_CHOICES = list(range(50, 1001, 50))  # albums per batch dropdown: 50 to 1000
DEFAULT_BATCH = 50
THRESHOLD_CHOICES = list(range(10, 101, 10))  # the match threshold dropdown: 10% to 100%
DEFAULT_THRESHOLD = 70
SKIP_LOG = "skipped files.log"
STAGING = ".incoming"


@dataclass
class Settings:
    library: Path
    output: Path
    batch_size: int
    threshold: int = DEFAULT_THRESHOLD
    write_skip_log: bool = True
    recursive: bool = True  # False: the library folder is a single album


def check_threshold(value: int) -> int:
    if value not in THRESHOLD_CHOICES:
        raise ValueError("The match threshold must be 10%, 20%, ... up to 100%.")
    return value


def make_downloader(sockseek: Optional[str] = None, extra_args: str = "", on_output=None,
                    username: str = "", password: str = ""):
    exe = find_executable(sockseek)
    if not exe:
        raise ValueError(
            "Couldn't find the sockseek program (formerly sldl). The desktop app "
            "includes it; when running from source, run packaging/fetch_sockseek.py, "
            "or install it from "
            "https://github.com/fiso64/sockseek/releases and put it on your PATH, "
            "or give its location."
        )
    return SockseekDownloader(exe, extra_args, on_output, username, password)


def album_root(staging: Path, flacs: List[Path]) -> Path:
    """The folder inside the download that actually holds the album.

    sockseek saves an album in its own folder (named after the uploader's
    folder) inside the download folder, which would give Artist/Album/Album/.
    This finds the folder the tracks share, stepping up out of CD1/Disc 2
    folders, so its contents go straight into Artist/Album/.
    """
    common = Path(os.path.commonpath([str(f.parent) for f in flacs]))
    while common != staging and DISC_FOLDER.match(common.name):
        common = common.parent
    return common


class Run:
    def __init__(self, settings: Settings, log: Callable[[str], None] = print):
        check_threshold(settings.threshold)
        if settings.batch_size < 1:
            raise ValueError("The batch size must be 1 or more.")
        self.settings = settings
        self.log = log
        self.albums: Dict[str, Album] = {}
        self.progress: Optional[prog.Progress] = None

    def scan(self) -> List[dict]:
        """Scan the library, merge it into the progress file, return what's left to do."""
        s = self.settings
        what = "root folder and its subfolders" if s.recursive else "single album folder"
        self.log(f"Scanning {what}: {s.library} ...")
        albums = scan_albums(s.library, s.recursive)
        self.albums = {a.key: a for a in albums}
        self.progress = prog.Progress.load(s.output)
        added = self.progress.merge_scan(albums)
        self.progress.save()
        remaining = self.progress.remaining(self.albums.keys())
        self.log(
            f"Found {len(albums)} album{'' if len(albums) == 1 else 's'} ({added} new). "
            f"{len(remaining)} still to do. List saved to {self.progress.path}"
        )
        return remaining

    def download_all(self, remaining: List[dict], downloader,
                     wait_to_continue: Callable[[int], bool],
                     should_stop: Callable[[], bool] = lambda: False,
                     on_album: Callable[[int, int], None] = lambda done, total: None,
                     on_album_start: Callable[[dict], None] = lambda row: None) -> None:
        """Process albums, calling ``wait_to_continue(batch_size)`` after each batch.
        It returns False to stop the run."""
        size = self.settings.batch_size
        for i, row in enumerate(remaining, start=1):
            if should_stop():
                self.log("Stopped. Progress is saved, run again to continue.")
                break
            self.log(f"\n[{i}/{len(remaining)}] {row['album_artist']} - {row['album']}")
            on_album_start(row)
            self.process_album(row, downloader)
            on_album(i, len(remaining))
            if i % size == 0 and i < len(remaining):
                self.log(f"\nBatch of {size} finished.")
                if not wait_to_continue(size):
                    self.log("Stopped. Progress is saved, run again to continue.")
                    break
        self._cleanup_staging()
        counts = self.counts()
        self.log("\nSummary: " + ", ".join(f"{n} {st}" for st, n in sorted(counts.items())))

    def counts(self) -> Dict[str, int]:
        """Status counts for the albums in the folder being upgraded right now."""
        return self.progress.counts(self.albums.keys()) if self.progress else {}

    def process_album(self, row: dict, downloader) -> None:
        s = self.settings
        artist, album = row["album_artist"], row["album"]
        tag = hashlib.sha1(row["source_folder"].encode("utf-8")).hexdigest()[:8]
        staging = s.output / STAGING / safe_name(f"{artist} - {album} {tag}")
        if staging.exists():
            shutil.rmtree(staging)  # leftovers from an interrupted run
        result = downloader.download(artist, album, staging)

        if not result.files:
            shutil.rmtree(staging, ignore_errors=True)
            status = prog.NOT_FOUND if result.error.startswith("no FLAC") else prog.FAILED
            self.progress.record(row, status, 0, result.error)
            self.log(f"  Not upgraded: {result.error}")
            return

        source = self.albums.get(row["source_folder"])
        titles = [track_title(t) for t in source.tracks] if source else []
        score = score_album(artist, album, titles, int(row["mp3_tracks"] or 0), result.files)

        if score < s.threshold:
            shutil.rmtree(staging, ignore_errors=True)
            reason = f"match {score}% is below {s.threshold}%"
            self.progress.record(row, prog.SKIPPED, len(result.files), reason, score)
            if s.write_skip_log:
                self._write_skip_log(row, score, len(result.files))
            self.log(f"  Skipped: {reason}")
            return

        final = album_dir(s.output, artist, album)
        final.mkdir(parents=True, exist_ok=True)
        for item in album_root(staging, result.files).iterdir():
            dest = final / item.name
            if dest.exists():
                shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
            shutil.move(str(item), str(dest))
        shutil.rmtree(staging, ignore_errors=True)
        flacs = list_flacs(final)
        quality = describe_quality(flacs)
        self.progress.record(row, prog.DONE, len(flacs), "", score, quality)
        self.log(f"  Done: {len(flacs)} FLAC files, {score}% match"
                 + (f", {quality}" if quality else ""))

    def _write_skip_log(self, row: dict, score: int, flac_count: int) -> None:
        stamp = datetime.now().isoformat(sep=" ", timespec="seconds")
        line = (
            f"{stamp}\t{score}% (needs {self.settings.threshold}%)\t"
            f"{row['album_artist']} - {row['album']}\t"
            f"{flac_count} FLAC vs {row['mp3_tracks']} mp3\tsource: {row['source_folder']}\n"
        )
        with (self.settings.output / SKIP_LOG).open("a", encoding="utf-8") as f:
            f.write(line)

    def _cleanup_staging(self) -> None:
        root = self.settings.output / STAGING
        if root.exists() and not any(root.iterdir()):
            root.rmdir()
