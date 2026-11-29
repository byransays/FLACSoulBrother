"""Download albums as FLAC with the sockseek command line app (formerly sldl).

sockseek: https://github.com/fiso64/sockseek
Put your Soulseek username and password in its config file
(``~/.config/sockseek/sockseek.conf``) or pass them with ``--user``/``--pass``
through ``--sockseek-args``.
"""

import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

CANDIDATES = ("sockseek", "sldl")


@dataclass
class Result:
    files: List[Path] = field(default_factory=list)  # FLAC files downloaded
    error: str = ""


def find_executable(explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        return shutil.which(explicit) or (explicit if Path(explicit).is_file() else None)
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


class SockseekDownloader:
    def __init__(self, executable: str, extra_args: str = "", on_output=None):
        self.executable = executable
        self.extra_args = shlex.split(extra_args)
        self.on_output = on_output  # if set, sockseek's output lines go here, not the terminal

    def command(self, artist: str, album: str, target: Path) -> List[str]:
        cmd = [
            self.executable,
            f"{artist} - {album}",
            "-p", str(target),
            "--format", "flac",
            "--pref-format", "flac",
        ]
        if Path(self.executable).stem.lower() == "sldl":
            cmd.append("-a")  # sldl 2.x needs album mode turned on; sockseek 3 defaults to it
        return cmd + self.extra_args

    def download(self, artist: str, album: str, target: Path) -> Result:
        """Download one album into ``target`` (an empty staging folder). Success is
        judged by FLAC files actually landing there, not by the exit code alone."""
        target.mkdir(parents=True, exist_ok=True)
        try:
            returncode = self._run(self.command(artist, album, target))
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
                              stdin=subprocess.DEVNULL, text=True, errors="replace") as proc:
            for line in proc.stdout:
                if line.strip():
                    self.on_output("    " + line.rstrip())
            return proc.wait()
