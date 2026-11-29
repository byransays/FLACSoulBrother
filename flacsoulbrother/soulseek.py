"""Download albums as FLAC with the sockseek command line app (formerly sldl).

sockseek: https://github.com/fiso64/sockseek (AGPL-3.0)
The packaged desktop app ships its own copy in ``vendor/sockseek``. Otherwise
it is looked for on your PATH. The Soulseek login comes from the app's login
fields, or from sockseek's own config file (``~/.config/sockseek/sockseek.conf``).
"""

import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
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


@dataclass
class Result:
    files: List[Path] = field(default_factory=list)  # FLAC files downloaded
    error: str = ""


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


class SockseekDownloader:
    def __init__(self, executable: str, extra_args: str = "", on_output=None,
                 username: str = "", password: str = ""):
        self.executable = executable
        self.extra_args = shlex.split(extra_args)
        self.username = username
        self.password = password
        self.on_output = on_output  # if set, sockseek's output lines go here, not the terminal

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
        if song and not old_sldl:
            cmd.append("--song")  # sockseek 3 searches whole albums unless told otherwise
        elif not song and old_sldl:
            cmd.append("-a")  # sldl 2.x searches single songs unless told otherwise
        if self.username and self.password:
            cmd += ["--user", self.username, "--pass", self.password]
        return cmd + self.extra_args

    def download(self, artist: str, album: str, target: Path) -> Result:
        """Download one album into ``target`` (an empty staging folder). Success is
        judged by FLAC files actually landing there, not by the exit code alone."""
        return self._download(self.command(artist, album, target), target)

    def download_track(self, artist: str, title: str, target: Path) -> Result:
        """Download a single song as FLAC into ``target``."""
        return self._download(self.command(artist, title, target, song=True), target)

    def _download(self, cmd: List[str], target: Path) -> Result:
        target.mkdir(parents=True, exist_ok=True)
        try:
            returncode = self._run(cmd)
        except OSError as err:
            return Result([], f"Couldn't run {self.executable}: {err}")
        flacs = list_flacs(target)
        if flacs:
            return Result(flacs)
        return Result([], f"no FLAC found (exit code {returncode})")

    def _run(self, cmd: List[str]) -> int:
        if self.on_output is None:
            return subprocess.run(cmd).returncode
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, text=True, errors="replace",
                              **hidden_window_kwargs()) as proc:
            refused = 0
            for line in proc.stdout:
                if is_refused_file_noise(line):
                    refused += 1  # a peer said no; sockseek tries the next one
                elif line.strip():
                    self.on_output("    " + line.rstrip())
            if refused:
                self.on_output(f"    ({refused} peer(s) refused a file; sockseek moved on to others)")
            return proc.wait()


def is_refused_file_noise(line: str) -> bool:
    """sockseek logs a full "[error] Unobserved task exception" every time a peer
    refuses a file. It's harmless (another peer is tried), so the app hides it and
    shows one count instead. Any other error still gets through."""
    return "Unobserved task exception" in line and "File not shared" in line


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
