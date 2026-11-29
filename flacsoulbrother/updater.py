"""Check GitHub Releases for a newer version and install it in place.

The app tells you a new version is out. One click downloads the build for
your computer, unpacks it next to the installed copy and checks it. When you
restart (or close the app), a small helper waits for the app to exit, swaps
the new copy in where the old one was, puts the old one back if anything goes
wrong, and opens the new version. Settings and progress live elsewhere, so
they're kept.

When running from source, or when the app's folder can't be written to, the
build is downloaded to your Downloads folder instead, to swap in by hand.
"""

import json
import os
import platform
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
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


# ------------------------------------------------------------ install in place

STAGING_PREFIX = ".flacsoulbrother-update-"


@dataclass
class Prepared:
    """A downloaded and unpacked update, ready to swap in once the app exits."""
    version: str
    install_root: Path  # the installed copy: the app folder, or the .app on macOS
    new_root: Path      # the unpacked new copy, beside it on the same drive
    staging: Path       # temporary folder holding new_root; removed afterwards
    relaunch: Path      # what to open afterwards (the .exe, the .app, or the program)


def install_root(executable: Optional[str] = None) -> Optional[Path]:
    """The installed copy to replace, or None when running from source."""
    if executable is None:
        if not getattr(sys, "frozen", False):
            return None
        executable = sys.executable
    exe = Path(executable).resolve()
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent  # macOS: the whole app bundle
    return exe.parent  # Windows/Linux: the folder holding the program and _internal


def can_install_in_place(root: Optional[Path]) -> bool:
    """True when the old copy can be swapped for the new one without admin rights."""
    if root is None or not root.exists():
        return False
    try:
        probe = tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root.parent)
        os.rmdir(probe)
        probe = tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root)
        os.rmdir(probe)
        return True
    except OSError:
        return False


def clean_leftovers(root: Optional[Path]) -> None:
    """Remove staging folders and the old copy left by an earlier update."""
    if root is None:
        return
    try:
        for item in root.parent.iterdir():
            if item.name.startswith(STAGING_PREFIX) or item.name == root.name + ".old":
                shutil.rmtree(item, ignore_errors=True)
    except OSError:
        pass


def unpack(archive: Path, into: Path) -> None:
    """Unpack a release file. macOS zips go through ditto, which keeps the app
    bundle's symlinks and permissions; Python's zipfile would lose them."""
    into.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for member in z.namelist():  # checked before either way of unpacking
                _check_inside(into, member)
            if not (sys.platform == "darwin" and shutil.which("ditto")):
                z.extractall(into)
                return
        subprocess.run(["ditto", "-x", "-k", str(archive), str(into)], check=True,
                       stdin=subprocess.DEVNULL, capture_output=True)
    elif name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive) as t:
            for member in t.getmembers():
                _check_inside(into, member.name)
                if member.issym() or member.islnk():
                    _check_inside(into, str(Path(member.name).parent / member.linkname))
            if hasattr(tarfile, "tar_filter"):
                t.extractall(into, filter="tar")  # keeps permissions, refuses unsafe links
            else:
                t.extractall(into)
    else:
        raise ValueError(f"Don't know how to unpack {archive.name}")


def _check_inside(root: Path, member: str) -> None:
    target = (root / member).resolve()
    if target != root.resolve() and root.resolve() not in target.parents:
        raise ValueError(f"Unsafe path in the update: {member}")


def prepare(update: Update, root: Path, executable: Optional[str] = None,
            on_progress: Callable[[int, int], None] = lambda done, total: None,
            opener: Callable = _open) -> Prepared:
    """Download and unpack the update beside the installed copy, and check that
    it contains the same program. Nothing installed is touched yet."""
    clean_leftovers(root)
    staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root.parent))
    try:
        archive = download(update, staging, on_progress=on_progress, opener=opener)
        unpacked = staging / "new"
        unpack(archive, unpacked)
        archive.unlink()
        exe = Path(executable or sys.executable).resolve()
        inside = exe.relative_to(root.resolve())  # e.g. "FLAC Soul Brother.exe"
        candidates = [p for p in unpacked.iterdir() if p.is_dir()]
        new_root = next((p for p in candidates if (p / inside).is_file()), None)
        if new_root is None:
            raise ValueError("The downloaded update doesn't look like this app.")
        relaunch = root if root.suffix == ".app" else root / inside
        return Prepared(update.version, root, new_root, staging, relaunch)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _ps(text) -> str:
    """Quote for PowerShell single-quoted strings."""
    return "'" + str(text).replace("'", "''") + "'"


def log_path() -> Path:
    """Where the swap helper writes what it did, beside the settings file."""
    from .settings_store import settings_path
    return settings_path().parent / "update.log"


FAILED = "FAILED:"


def last_update_problem(log: Optional[Path] = None) -> Optional[str]:
    """Why the last update didn't install, or None if it did (or none was tried).
    The log is removed once read, so this is shown once."""
    log = log or log_path()
    try:
        lines = log.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return None
    try:
        log.unlink()
    except OSError:
        pass
    for line in reversed(lines):
        if FAILED in line:
            return line.split(FAILED, 1)[1].strip() or "unknown error"
    return None


def helper_script(prepared: Prepared, pid: int, relaunch: bool, windows: bool,
                  log: Optional[Path] = None) -> str:
    """The script that swaps the copies once the app (``pid``) has exited. It
    logs each step, never leaves the app missing, and always reopens it (the
    new copy, or the old one if the swap failed) when ``relaunch`` is set."""
    old, new = prepared.install_root, prepared.new_root
    bak = old.with_name(old.name + ".old")
    log = log or log_path()
    if windows:
        start = (f"Start-Process -FilePath $relaunch -WorkingDirectory "
                 f"(Split-Path -LiteralPath $relaunch)" if relaunch else "")
        return f"""$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$log = {_ps(log)}
function Log([string]$m) {{
  try {{
    New-Item -ItemType Directory -Force -Path (Split-Path -LiteralPath $log) | Out-Null
    Add-Content -LiteralPath $log -Value ((Get-Date -Format s) + ' ' + $m) -Encoding UTF8
  }} catch {{}}
}}
$old = {_ps(old)}; $new = {_ps(new)}; $bak = {_ps(bak)}
$relaunch = {_ps(prepared.relaunch)}
try {{
  Log 'Installing {prepared.version}: waiting for the app (pid {pid}) to close'
  for ($i = 0; $i -lt 240 -and (Get-Process -Id {pid} -ErrorAction SilentlyContinue); $i++) {{
    Start-Sleep -Milliseconds 500
  }}
  Start-Sleep -Milliseconds 500
  if (Test-Path -LiteralPath $bak) {{ Remove-Item -LiteralPath $bak -Recurse -Force -ErrorAction SilentlyContinue }}
  $moved = $false; $why = ''
  for ($i = 0; $i -lt 120 -and -not $moved; $i++) {{
    try {{ [System.IO.Directory]::Move($old, $bak); $moved = $true }}
    catch {{ $why = $_.Exception.Message; Start-Sleep -Milliseconds 500 }}
  }}
  if (-not $moved) {{
    Log ('{FAILED} the app folder is in use and could not be replaced (' + $why + ')')
  }} else {{
    try {{ [System.IO.Directory]::Move($new, $old); Log 'Installed {prepared.version}' }}
    catch {{
      Log ('{FAILED} could not move the new version into place (' + $_.Exception.Message + ')')
      [System.IO.Directory]::Move($bak, $old)
    }}
  }}
}} catch {{
  Log ('{FAILED} ' + $_.Exception.Message)
}} finally {{
  try {{ {start} }} catch {{ Log ('Could not reopen the app: ' + $_.Exception.Message) }}
}}
Start-Sleep -Seconds 2
Remove-Item -LiteralPath $bak -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath {_ps(prepared.staging)} -Recurse -Force -ErrorAction SilentlyContinue
"""
    q = shlex.quote
    if relaunch:
        start = (f"open {q(str(prepared.relaunch))}" if prepared.relaunch.suffix == ".app"
                 else f"nohup {q(str(prepared.relaunch))} >/dev/null 2>&1 &")
    else:
        start = ":"
    return f"""#!/bin/sh
LOG={q(str(log))}
log() {{ mkdir -p "$(dirname "$LOG")" 2>/dev/null; echo "$(date '+%Y-%m-%dT%H:%M:%S') $1" >> "$LOG" 2>/dev/null; }}
log 'Installing {prepared.version}: waiting for the app (pid {pid}) to close'
i=0
while kill -0 {pid} 2>/dev/null && [ $i -lt 240 ]; do sleep 0.5; i=$((i+1)); done
rm -rf {q(str(bak))}
if mv {q(str(old))} {q(str(bak))}; then
  if mv {q(str(new))} {q(str(old))}; then
    log 'Installed {prepared.version}'
  else
    log '{FAILED} could not move the new version into place'
    mv {q(str(bak))} {q(str(old))}
  fi
else
  log '{FAILED} could not move the old version aside'
fi
{start}
sleep 2
rm -rf {q(str(bak))} {q(str(prepared.staging))}
"""


def _powershell() -> str:
    """The built-in Windows PowerShell, by full path so PATH can't hide it."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    exe = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(exe) if exe.is_file() else "powershell"


def launch_helper(prepared: Prepared, relaunch: bool = True) -> None:
    """Start the swap helper in the background. The app should exit right after."""
    windows = sys.platform == "win32"
    script = prepared.staging / ("apply-update.ps1" if windows else "apply-update.sh")
    # Windows PowerShell 5.1 reads a script without a BOM in the old ANSI code
    # page, which would mangle any non-English letters in the folder paths.
    script.write_text(helper_script(prepared, os.getpid(), relaunch, windows),
                      encoding="utf-8-sig" if windows else "utf-8")
    if windows:
        cmd = [_powershell(), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
               "-ExecutionPolicy", "Bypass", "-File", str(script)]
        # A hidden console of its own (PowerShell misbehaves with none at all, as
        # DETACHED_PROCESS gives it), and out of the app's job if it's in one, so
        # it isn't killed when the app exits.
        base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        for flags in (base | subprocess.CREATE_BREAKAWAY_FROM_JOB, base):
            try:
                subprocess.Popen(cmd, cwd=str(prepared.staging.parent), creationflags=flags,
                                 startupinfo=startupinfo, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True)
                return
            except OSError:
                if not flags & subprocess.CREATE_BREAKAWAY_FROM_JOB:
                    raise  # breakaway refused is retried without it; this is real
    else:
        script.chmod(0o700)
        subprocess.Popen(["/bin/sh", str(script)], cwd=str(prepared.staging.parent),
                         start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
