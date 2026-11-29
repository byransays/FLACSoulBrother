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
from flacsoulbrother.matching import is_partial_album, match_tracks, score_album, track_info
from flacsoulbrother.soulseek import (
    Result, SockseekDownloader, album_dir, describe_quality, find_executable, list_flacs, safe_name,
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
        """Upgrade one album folder, replacing my mp3s 1:1 with FLACs.

        If the folder holds the whole album, the album is downloaded in one go;
        if it only holds some songs, each song is fetched on its own. Either way
        only FLACs that match one of my mp3s are kept, each named after the mp3
        it replaces, so no extra songs end up in the output.
        """
        s = self.settings
        artist, album = row["album_artist"], row["album"]
        tag = hashlib.sha1(row["source_folder"].encode("utf-8")).hexdigest()[:8]
        staging = s.output / STAGING / safe_name(f"{artist} - {album} {tag}")
        if staging.exists():
            shutil.rmtree(staging)  # leftovers from an interrupted run

        source = self.albums.get(row["source_folder"])
        mine = [track_info(t) for t in source.tracks] if source else []
        per_song = bool(mine) and is_partial_album(mine) and hasattr(downloader, "download_track")
        if per_song:
            self.log(f"  You have {len(mine)} song{'' if len(mine) == 1 else 's'} from this "
                     "album, fetching them one by one")
            files, error = [], ""
            for i, track in enumerate(mine, start=1):
                got = downloader.download_track(artist, track.title, staging / f"song {i:02}")
                files += got.files
                error = error or got.error
            result = Result(files, "" if files else (error or "no FLAC found"))
        else:
            result = downloader.download(artist, album, staging)

        if not result.files:
            shutil.rmtree(staging, ignore_errors=True)
            status = prog.NOT_FOUND if result.error.startswith("no FLAC") else prog.FAILED
            self.progress.record(row, status, 0, result.error)
            self.log(f"  Not upgraded: {result.error}")
            return

        titles = [t.title for t in mine]
        score = score_album(artist, album, titles, int(row["mp3_tracks"] or 0), result.files)
        matches = match_tracks(mine, result.files) if mine else {}

        if score < s.threshold or not matches:
            shutil.rmtree(staging, ignore_errors=True)
            reason = (f"match {score}% is below {s.threshold}%" if score < s.threshold
                      else "none of your songs were in the download")
            self.progress.record(row, prog.SKIPPED, len(result.files), reason, score)
            if s.write_skip_log:
                self._write_skip_log(row, score, len(result.files))
            self.log(f"  Skipped: {reason}")
            return

        final = album_dir(s.output, artist, album)
        final.mkdir(parents=True, exist_ok=True)
        kept = []
        for mp3, flac in matches.items():
            dest = final / mp3.relative_to(source.source).with_suffix(".flac")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest.unlink()
            shutil.move(str(flac), str(dest))
            kept.append(dest)
        self._copy_cover_art(album_root(staging, result.files), final)
        shutil.rmtree(staging, ignore_errors=True)

        quality = describe_quality(kept)
        extra = len(result.files) - len(kept)
        missing = len(mine) - len(kept)
        status = prog.DONE if missing == 0 else prog.PARTIAL
        note = f"{missing} of your songs not found" if missing else ""
        self.progress.record(row, status, len(kept), note, score, quality)
        self.log(f"  Done: {len(kept)} of {len(mine)} songs upgraded, {score}% match"
                 + (f", {quality}" if quality else "")
                 + (f" ({extra} extra song{'' if extra == 1 else 's'} not kept)" if extra else "")
                 + (f"; {missing} not found, will retry next run" if missing else ""))

    @staticmethod
    def _copy_cover_art(folder: Path, final: Path) -> None:
        for item in folder.iterdir():
            if item.is_file() and item.suffix.lower() in (".jpg", ".jpeg", ".png"):
                if not (final / item.name).exists():
                    shutil.copy2(item, final / item.name)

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
