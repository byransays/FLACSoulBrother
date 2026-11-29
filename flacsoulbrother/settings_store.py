"""Remember the window's settings between runs.

Saved as JSON in the usual per-user settings folder:
  Windows  %APPDATA%\\FLACSoulBrother\\settings.json
  macOS    ~/Library/Application Support/FLACSoulBrother/settings.json
  Linux    ~/.config/flacsoulbrother/settings.json
The Soulseek password is only saved when "Remember password" is ticked, and is
stored as plain text in that file (readable only by you on macOS/Linux).
"""

import json
import os
import sys
from pathlib import Path


def settings_path(win_name="FLACSoulBrother", linux_name="flacsoulbrother") -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / win_name / "settings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / win_name / "settings.json"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / linux_name / "settings.json"


def old_settings_path() -> Path:
    """Where settings were saved before the app was renamed to FLAC Soul Brother."""
    return settings_path("FLACSoulUpgrade", "flacsoulupgrade")


def load(path: Path = None) -> dict:
    if path is None:
        path = settings_path()
        if not path.exists() and old_settings_path().exists():
            path = old_settings_path()  # carried over; saved to the new place next time
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(values: dict, path: Path = None) -> None:
    path = path or settings_path()
    values = dict(values)
    if not values.get("remember_password"):
        values.pop("password", None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(values, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            tmp.chmod(0o600)
        os.replace(tmp, path)
    except OSError:
        pass  # remembering settings is a convenience; never block a run over it
