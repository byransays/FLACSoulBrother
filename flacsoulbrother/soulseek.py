"""Download albums as FLAC with the sockseek command line app (formerly sldl).

sockseek: https://github.com/fiso64/sockseek (AGPL-3.0)
The packaged desktop app ships its own copy in ``vendor/sockseek``. Otherwise
it is looked for on your PATH. The Soulseek login comes from the app's login
fields, or from sockseek's own config file (``~/.config/sockseek/sockseek.conf``).
"""

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import List, Optional

CANDIDATES = ("sockseek", "sldl")

# Rank the best FLAC first. sockseek's defaults prefer files up to 48 kHz and
# 2500 kbps, which pushes hi-res FLAC down the list. These lift those caps and
# prefer 24-bit and 88.2 kHz+ files, so a 24/96 or 24/192 album wins over a
# 16/44.1 one when both are offered, and 16/44.1 is still taken if that's all
# there is (pref-* options only rank, they never filter anything out).
HIGHEST_QUALITY_PREFS = [
    "--pref-min-bitdepth", "24",
    "--pref-min-samplerate", "88200",
    "--pref-max-samplerate", "768000",
    "--pref-max-bitrate", "50000",
]


# Stop a stuck transfer sooner. sockseek's own defaults retry a file up to 10
# times, and each try may sit for 30 s without progress, so one bad peer can tie
# an album up for a long time. Progress bars are turned off because the app's
# log can't redraw them; plain lines are printed instead.
STALL_OPTIONS = [
    "--max-retries", "3",
    "--max-stale-time", "30000",
    "--no-progress",
]

# The longest one album (or one song, for partial albums) may take before
# sockseek is stopped and the album marked not found, to be tried again next
# run. 0 means no limit.
TIME_LIMIT_CHOICES = [5, 10, 15, 20, 30, 45, 60, 0]  # minutes
DEFAULT_TIME_LIMIT = 10


@dataclass
class Candidate:
    """One search result: a folder (album search) or a file (song search) that
    a Soulseek user shares. Nothing has been downloaded yet."""
    user: str
    files: List[PurePosixPath]  # FLAC paths as the user shares them, "/"-separated
    link: str                   # slsk:// link that downloads exactly this folder or file
    images: List[PurePosixPath] = field(default_factory=list)  # cover art in the folder

    def file_link(self, path: PurePosixPath) -> str:
        return f"slsk://{self.user}/{path}"

    def cover(self) -> Optional[PurePosixPath]:
        """The folder's cover image: one named cover/folder/front, else the first."""
        for image in self.images:
            if re.search(r"cover|folder|front", image.stem, re.I):
                return image
        return self.images[0] if self.images else None


def common_folder(files: List[PurePosixPath]) -> PurePosixPath:
    """The deepest folder all the files share. Done by hand rather than with
    os.path.commonpath, which would use backslashes on Windows."""
    common = files[0].parent.parts
    for f in files[1:]:
        parts = f.parent.parts
        n = 0
        while n < min(len(common), len(parts)) and common[n] == parts[n]:
            n += 1
        common = common[:n]
    return PurePosixPath(*common) if common else PurePosixPath(".")


def parse_search_results(text: str) -> List[Candidate]:
    """Read the JSON that ``sockseek --print json-all`` prints, best result first.
    Album searches give a folder of "Files" per result, song searches one "File"."""
    data = None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("["):
            try:
                data = json.loads(line)
                break
            except ValueError:
                continue
    if not isinstance(data, list):
        raise ValueError("sockseek didn't print any search results")
    found = []
    for item in data:
        if not isinstance(item, dict):
            continue
        user = ((item.get("User") or {}).get("Username") or "").strip()
        entries = item.get("Files") or ([item["File"]] if item.get("File") else [])
        names = [str(e.get("Filename") or "") for e in entries if isinstance(e, dict)]
        paths = [PurePosixPath(n.replace("\\", "/")) for n in names if n]
        files = [p for p in paths if p.suffix.lower() == ".flac"]
        images = [p for p in paths if p.suffix.lower() in (".jpg", ".jpeg", ".png")]
        if not user or not files:
            continue
        if item.get("Files") is not None:  # a folder: link to the folder all files share
            folder = str(common_folder(files))
            link = f"slsk://{user}/{folder}/"
        else:
            link = f"slsk://{user}/{files[0]}"
        found.append(Candidate(user, files, link, images))
    return found


def describe_time_limit(minutes: int) -> str:
    return "No limit" if not minutes else f"{minutes} min"


def parse_time_limit(text) -> int:
    """'10 min', '10' or 'No limit' to minutes (0 for no limit)."""
    raw = str(text).strip().lower().replace("min", "").strip()
    if raw in ("", "no limit", "none", "off", "0"):
        return 0
    if not raw.isdigit():
        raise ValueError("The time limit is a number of minutes, or 0 for no limit.")
    return int(raw)


@dataclass
class Result:
    files: List[Path] = field(default_factory=list)  # FLAC files downloaded
    error: str = ""
    timed_out: bool = False  # sockseek was stopped for taking too long
    no_match: bool = False   # nothing in the search results was worth downloading
    cancelled: bool = False  # sockseek was stopped because the run was stopped


def bundled_dir() -> Path:
    """Where the bundled sockseek lives: inside the packaged app, or in the
    source checkout after running packaging/fetch_sockseek.py."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "vendor" / "sockseek"


def bundled_executable() -> Optional[str]:
    exe = bundled_dir() / ("sockseek.exe" if sys.platform == "win32" else "sockseek")
    return str(exe) if exe.is_file() else None


def find_executable(explicit: Optional[str] = None) -> Optional[str]:
    """An explicit path wins, then the bundled copy, then sockseek/sldl on PATH."""
    if explicit:
        return shutil.which(explicit) or (explicit if Path(explicit).is_file() else None)
    bundled = bundled_executable()
    if bundled:
        return bundled
    for name in CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def safe_name(text: str) -> str:
    """Make a string safe to use as a folder name on Windows, macOS and Linux."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")
    return cleaned or "_"


def album_dir(output: Path, artist: str, album: str) -> Path:
    return output / safe_name(artist) / safe_name(album)


def list_flacs(folder: Path) -> List[Path]:
    if not folder.exists():
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".flac")


def hidden_window_kwargs() -> dict:
    """On Windows, stop sockseek opening its own console window when run from the
    app; its output is shown in the app's log instead. Nothing to do elsewhere."""
    if sys.platform != "win32":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": startupinfo}


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop sockseek and anything it started. On Windows taskkill /T takes the
    whole process tree (run with no console window); elsewhere sockseek was
    started in its own process group, so the group is killed."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, **hidden_window_kwargs())
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


class SockseekDownloader:
    def __init__(self, executable: str, extra_args: str = "", on_output=None,
                 username: str = "", password: str = "",
                 time_limit: float = DEFAULT_TIME_LIMIT * 60):
        self.executable = executable
        self.extra_args = shlex.split(extra_args)
        self.username = username
        self.password = password
        self.on_output = on_output  # if set, sockseek's output lines go here, not the terminal
        self.time_limit = time_limit  # seconds per sockseek run; 0 or None for no limit
        self._cancel = threading.Event()
        self._proc: Optional[subprocess.Popen] = None

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        """Stop the download that's running now (the Stop button), and any after it."""
        self._cancel.set()
        proc = self._proc
        if proc is not None:
            kill_tree(proc)

    def _say(self, text: str) -> None:
        (self.on_output or print)(text)

    def command(self, artist: str, album: str, target: Path, song: bool = False) -> List[str]:
        """``album`` is the album name, or the track title when ``song`` is True."""
        cmd = [
            self.executable,
            f"{artist} - {album}",
            "-p", str(target),
            "--format", "flac",
            "--pref-format", "flac",
            *HIGHEST_QUALITY_PREFS,
        ]
        old_sldl = Path(self.executable).stem.lower() == "sldl"
        if not old_sldl:
            cmd += STALL_OPTIONS  # sockseek 3 options; sldl 2.x may not know them all
        if song and not old_sldl:
            cmd.append("--song")  # sockseek 3 searches whole albums unless told otherwise
        elif not song and old_sldl:
            cmd.append("-a")  # sldl 2.x searches single songs unless told otherwise
        if self.username and self.password:
            cmd += ["--user", self.username, "--pass", self.password]
        return cmd + self.extra_args

    def search(self, artist: str, album: str, song: bool = False) -> List[Candidate]:
        """List what Soulseek offers for an album (or a song) without downloading
        anything. Raises ValueError if sockseek can't list results (e.g. old sldl)."""
        if Path(self.executable).stem.lower() == "sldl":
            raise ValueError("sldl 2.x can't list search results")
        if self._cancel.is_set():
            return []
        lines: List[str] = []
        # --no-browse-folder: score the files the search returned, rather than
        # asking every result's owner for a full folder listing.
        cmd = self.command(artist, album, Path("."), song=song) + [
            "--print", "json-all", "--no-browse-folder"]
        returncode, timed_out = self._run(cmd, capture=lines)
        if timed_out:
            raise ValueError(f"search timed out after {self.time_limit / 60:g} min")
        return parse_search_results("\n".join(lines))

    def download_link(self, link: str, target: Path) -> Result:
        """Download exactly one search result (a folder or a file) into ``target``."""
        cmd = [self.executable, link, "-p", str(target), "--no-write-index", *STALL_OPTIONS]
        if self.username and self.password:
            cmd += ["--user", self.username, "--pass", self.password]
        return self._download(cmd + self.extra_args, target)

    def download_files(self, candidate: Candidate, files: List[PurePosixPath],
                       target: Path) -> Result:
        """Download only some files of a search result (my songs, plus its cover
        image) in a single sockseek run, instead of the whole folder."""
        if len({f.name.lower() for f in files}) < len(files):
            # Same name in two disc folders: they'd overwrite each other, so take the folder.
            return self.download_link(candidate.link, target)
        wanted = list(files) + ([candidate.cover()] if candidate.cover() else [])
        target.mkdir(parents=True, exist_ok=True)
        listing = target.parent / f"{target.name}.links.txt"
        listing.write_text("".join(f'"{candidate.file_link(f)}"\n' for f in wanted),
                           encoding="utf-8")
        cmd = [self.executable, str(listing), "--input-type", "list", "-p", str(target),
               "--no-write-index", *STALL_OPTIONS]
        if self.username and self.password:
            cmd += ["--user", self.username, "--pass", self.password]
        try:
            return self._download(cmd + self.extra_args, target)
        finally:
            try:
                listing.unlink()
            except OSError:
                pass

    def download(self, artist: str, album: str, target: Path) -> Result:
        """Download one album into ``target`` (an empty staging folder). Success is
        judged by FLAC files actually landing there, not by the exit code alone."""
        return self._download(self.command(artist, album, target), target)

    def download_track(self, artist: str, title: str, target: Path) -> Result:
        """Download a single song as FLAC into ``target``."""
        return self._download(self.command(artist, title, target, song=True), target)

    def _download(self, cmd: List[str], target: Path) -> Result:
        target.mkdir(parents=True, exist_ok=True)
        if self._cancel.is_set():
            return Result([], "stopped", cancelled=True)
        try:
            returncode, timed_out = self._run(cmd)
        except OSError as err:
            return Result([], f"Couldn't run {self.executable}: {err}")
        if self._cancel.is_set():
            return Result([], "stopped", cancelled=True)
        if timed_out:
            # Files left behind may be half written, so none are kept.
            minutes = self.time_limit / 60
            return Result([], f"no FLAC found: timed out after {minutes:g} min", timed_out=True)
        flacs = list_flacs(target)
        if flacs:
            return Result(flacs)
        return Result([], f"no FLAC found (exit code {returncode})")

    def _run(self, cmd: List[str], capture: Optional[List[str]] = None):
        """Run sockseek, stopping it once it passes the time limit. Returns
        (exit code, whether it timed out). With ``capture``, every output line is
        also kept there, and search-result JSON isn't echoed to the log."""
        kwargs = dict(stdin=subprocess.DEVNULL)
        if self.on_output is not None or capture is not None:
            kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace", **hidden_window_kwargs())
        if sys.platform != "win32":
            kwargs["start_new_session"] = True  # its own process group, so it can be killed whole
        proc = subprocess.Popen(cmd, **kwargs)
        self._proc = proc
        reader = None
        if proc.stdout is not None:
            reader = threading.Thread(target=self._forward, args=(proc.stdout, capture),
                                      daemon=True)
            reader.start()
        deadline = time.monotonic() + self.time_limit if self.time_limit else None
        timed_out = False
        try:
            while True:
                try:
                    proc.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if self._cancel.is_set():
                    kill_tree(proc)
                elif deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                    self._say(f"  Timed out: still downloading after {self.time_limit / 60:g} "
                              "min, so sockseek was stopped.")
                    kill_tree(proc)
        except BaseException:
            kill_tree(proc)  # e.g. Ctrl+C in the terminal: never leave sockseek running
            raise
        finally:
            self._proc = None
            if reader is not None:
                reader.join(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
        return proc.returncode, timed_out

    def _forward(self, stream, capture: Optional[List[str]] = None) -> None:
        try:
            for line in stream:
                if capture is not None:
                    capture.append(line)
                    if line.lstrip().startswith(("[{", "[]")):
                        continue  # the search results: summarised by the app instead
                if line.strip():
                    (self.on_output or print)("    " + line.rstrip())
        except (OSError, ValueError):
            pass  # the pipe was closed because sockseek was stopped


def describe_quality(files: List[Path]) -> str:
    """Best bit depth / sample rate among the downloaded FLACs, e.g. '24-bit/96kHz'."""
    best = None
    for path in files:
        try:
            from mutagen.flac import FLAC

            info = FLAC(path).info
            q = (info.bits_per_sample, info.sample_rate)
        except Exception:  # unreadable file: skip it
            continue
        best = q if best is None or q > best else best
    if not best:
        return ""
    rate = best[1] / 1000
    return f"{best[0]}-bit/{rate:g}kHz"
