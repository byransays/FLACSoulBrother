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
    DEFAULT_TIME_LIMIT, Result, SockseekDownloader, album_dir, describe_quality, find_executable,
    list_flacs, safe_name,
)

BATCH_CHOICES = list(range(50, 1001, 50))  # albums per batch dropdown: 50 to 1000
DEFAULT_BATCH = 50
THRESHOLD_CHOICES = list(range(10, 101, 10))  # the match threshold dropdown: 10% to 100%
DEFAULT_THRESHOLD = 70
RETRY_THRESHOLD = 50  # default when retrying skipped albums: a step or two lower
SKIP_LOG = "skipped files.log"
STAGING = ".incoming"
SOURCE_PREFIX = "source: "  # the last column of each "skipped files.log" line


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
                    username: str = "", password: str = "",
                    time_limit_minutes: int = DEFAULT_TIME_LIMIT):
    """``time_limit_minutes`` caps each sockseek run (one album, or one song of a
    partial album); 0 means no limit."""
    exe = find_executable(sockseek)
    if not exe:
        raise ValueError(
            "Couldn't find the sockseek program (formerly sldl). The desktop app "
            "includes it; when running from source, run packaging/fetch_sockseek.py, "
            "or install it from "
            "https://github.com/fiso64/sockseek/releases and put it on your PATH, "
            "or give its location."
        )
    return SockseekDownloader(exe, extra_args, on_output, username, password,
                              time_limit=time_limit_minutes * 60)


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


def read_skip_log(path: Path) -> List[str]:
    """The album folders listed in a "skipped files.log", oldest first, each once."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Skipped files log not found: {path}")
    keys = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        for column in line.split("\t"):
            if column.startswith(SOURCE_PREFIX):
                key = column[len(SOURCE_PREFIX):].strip()
                if key and key not in keys:
                    keys.append(key)
    if not keys:
        raise ValueError(f"No skipped albums found in {path.name}. Pick the "
                         f'"{SKIP_LOG}" file from your output folder.')
    return keys


def prune_skip_log(path: Path, upgraded: set) -> int:
    """Drop the lines for albums that have since been upgraded. Returns how many."""
    path = Path(path)
    if not upgraded or not path.is_file():
        return 0
    kept, dropped = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True):
        source = next((c[len(SOURCE_PREFIX):].strip() for c in line.split("\t")
                       if c.startswith(SOURCE_PREFIX)), None)
        if source in upgraded:
            dropped += 1
        else:
            kept.append(line)
    if dropped:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(kept), encoding="utf-8")
        os.replace(tmp, path)
    return dropped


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

    def scan_skipped(self, skip_log: Path) -> List[dict]:
        """Load only the albums listed in a "skipped files.log", to retry them
        (usually at a lower match threshold). Each album folder is read again
        from its original place, so the mp3 folder setting isn't needed."""
        s = self.settings
        keys = read_skip_log(skip_log)
        self.log(f"Reading {len(keys)} skipped album{'' if len(keys) == 1 else 's'} "
                 f"from {skip_log} ...")
        albums, gone = [], 0
        for key in keys:
            folder = Path(key)
            found = [a for a in scan_albums(folder, recursive=True) if a.key == key] \
                if folder.is_dir() else []
            if found:
                albums += found
            else:
                gone += 1
                self.log(f"  Can't find the mp3s any more, not retried: {key}")
        self.albums = {a.key: a for a in albums}
        self.progress = prog.Progress.load(s.output)
        self.progress.merge_scan(albums)
        self.progress.save()
        remaining = self.progress.remaining(self.albums.keys())
        already = len(albums) - len(remaining)
        self.log(f"{len(remaining)} to retry at a {s.threshold}% match threshold"
                 + (f", {already} already upgraded" if already else "")
                 + (f", {gone} missing" if gone else "") + ".")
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

    def prune_skip_log(self, skip_log: Path) -> int:
        """Remove albums that were upgraded (fully or partly) from a skipped log."""
        upgraded = {key for key, row in self.progress.rows.items()
                    if key in self.albums and row["status"] in (prog.DONE, prog.PARTIAL)}
        dropped = prune_skip_log(skip_log, upgraded)
        if dropped:
            self.log(f"Removed {dropped} upgraded album{'' if dropped == 1 else 's'} "
                     f"from {Path(skip_log).name}.")
        return dropped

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
            files, error, cancelled = [], "", False
            for i, track in enumerate(mine, start=1):
                got = downloader.download_track(artist, track.title, staging / f"song {i:02}")
                if got.cancelled:
                    cancelled = True
                    break
                files += got.files
                error = error or got.error
            result = Result(files, "" if files else (error or "no FLAC found"),
                            cancelled=cancelled)
        else:
            result = downloader.download(artist, album, staging)

        if getattr(result, "cancelled", False):
            # Stopped mid-download: leave the album as it was, to be done next run.
            shutil.rmtree(staging, ignore_errors=True)
            self.log("  Stopped while downloading; this album will be tried again next run.")
            return

        if not result.files:
            shutil.rmtree(staging, ignore_errors=True)
            timed_out = getattr(result, "timed_out", False)
            status = (prog.NOT_FOUND if timed_out or result.error.startswith("no FLAC")
                      else prog.FAILED)
            self.progress.record(row, status, 0, result.error)
            self.log(f"  Not upgraded: {result.error}"
                     + ("; will be tried again next run" if timed_out else ""))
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
        path = self.settings.output / SKIP_LOG
        prune_skip_log(path, {row["source_folder"]})  # one line per album: the latest try
        with path.open("a", encoding="utf-8") as f:
            f.write(line)

    def _cleanup_staging(self) -> None:
        root = self.settings.output / STAGING
        if root.exists() and not any(root.iterdir()):
            root.rmdir()
