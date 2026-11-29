"""Check GitHub Releases for a newer version and download the right build.

Nothing is replaced automatically: the app tells you a new version is out,
and with one click downloads the file for your computer to your Downloads
folder and shows it, ready to unzip and use in place of the old copy.
"""

import json
import os
import platform
import re
import ssl
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

REPO = "byransays/FLACSoulBrother"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
USER_AGENT = "FLACSoulBrother-update-check"
TIMEOUT = 8


@dataclass
class Update:
    version: str        # e.g. "0.4.0"
    page_url: str       # the release page, for the notes
    asset_name: str     # the file for this computer, "" if there isn't one
    asset_url: str
    asset_size: int = 0


def parse_version(text: str) -> Tuple[int, ...]:
    """"v0.3.2" -> (0, 3, 2). Anything after the numbers (e.g. "-beta") is ignored."""
    match = re.match(r"\s*v?(\d+(?:\.\d+)*)", text or "")
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if not a or not b:
        return False
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def platform_name(system: Optional[str] = None, machine: Optional[str] = None) -> str:
    """The name used in the release files, e.g. "windows-x64" or "macos-arm64"."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    arm = machine in ("arm64", "aarch64")
    if system == "windows":
        return "windows-x64"
    if system == "darwin":
        return "macos-arm64" if arm else "macos-x64"
    return "linux-x64"


def _ssl_context():
    try:
        import certifi  # the desktop app bundles it; system certificates otherwise
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _open(url: str, timeout: float = TIMEOUT):
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(request, timeout=timeout, context=_ssl_context())


def fetch_latest() -> dict:
    with _open(LATEST_URL) as response:
        return json.loads(response.read().decode("utf-8"))


def check_for_update(current: str, fetch: Callable[[], dict] = fetch_latest,
                     name: Optional[str] = None) -> Optional[Update]:
    """Return the newer release, or None if this is the latest (or the check failed)."""
    try:
        release = fetch()
    except Exception:  # offline, rate limited, GitHub down: try again next launch
        return None
    if release.get("draft") or release.get("prerelease"):
        return None
    tag = release.get("tag_name", "")
    if not is_newer(tag, current):
        return None
    name = name or platform_name()
    asset = next((a for a in release.get("assets", [])
                  if a.get("name", "").startswith(f"FLAC-Soul-Brother-{name}.")), {})
    return Update(
        version=".".join(map(str, parse_version(tag))),
        page_url=release.get("html_url") or RELEASES_PAGE,
        asset_name=asset.get("name", ""),
        asset_url=asset.get("browser_download_url", ""),
        asset_size=int(asset.get("size") or 0),
    )


def downloads_folder() -> Path:
    folder = Path.home() / "Downloads"
    return folder if folder.is_dir() else Path.home()


def download(update: Update, folder: Optional[Path] = None,
             on_progress: Callable[[int, int], None] = lambda done, total: None,
             opener: Callable = _open) -> Path:
    """Download the new build into ``folder`` (Downloads by default). Returns its path."""
    if not update.asset_url:
        raise ValueError("This release has no download for your computer.")
    folder = folder or downloads_folder()
    target = folder / update.asset_name
    partial = target.with_name(target.name + ".part")
    with opener(update.asset_url, timeout=60) as response, partial.open("wb") as out:
        total = int(response.headers.get("Content-Length") or update.asset_size or 0)
        done = 0
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            on_progress(done, total)
    if total and done != total:
        partial.unlink()
        raise OSError("The download was cut off. Please try again.")
    os.replace(partial, target)
    return target


def show_in_folder(path: Path) -> None:
    """Open the file manager with the downloaded file selected."""
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except OSError:
        pass  # the message in the app still says where the file is
