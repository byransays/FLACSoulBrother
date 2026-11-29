"""Download the sockseek release for this computer (or --platform) into
vendor/sockseek/, checking it against the SHA-256 pinned in sockseek.json.

    python packaging/fetch_sockseek.py
    python packaging/fetch_sockseek.py --platform windows-x64
"""

import argparse
import hashlib
import io
import json
import platform
import shutil
import stat
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE.parent / "vendor" / "sockseek"


def current_platform() -> str:
    system = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}[platform.system()]
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    return f"{system}-{arch}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", default=current_platform())
    args = parser.parse_args()

    manifest = json.loads((HERE / "sockseek.json").read_text())
    asset = manifest["assets"].get(args.platform)
    if not asset:
        print(f"No sockseek build listed for {args.platform}", file=sys.stderr)
        return 1

    print(f"Downloading sockseek {manifest['version']} for {args.platform} ...")
    with urllib.request.urlopen(asset["url"]) as resp:
        data = resp.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != asset["sha256"]:
        print(f"Checksum mismatch: got {digest}, expected {asset['sha256']}", file=sys.stderr)
        return 1

    if VENDOR.exists():
        shutil.rmtree(VENDOR)
    VENDOR.mkdir(parents=True)
    if asset["url"].endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            _check_names(z.namelist())
            z.extractall(VENDOR)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            _check_names(t.getnames())
            t.extractall(VENDOR)

    exe_name = "sockseek.exe" if args.platform.startswith("windows") else "sockseek"
    found = list(VENDOR.rglob(exe_name))
    if not found:
        print(f"{exe_name} not found in the download", file=sys.stderr)
        return 1
    exe = found[0]
    if exe.parent != VENDOR:  # flatten so the app always finds vendor/sockseek/<exe>
        for item in exe.parent.iterdir():
            shutil.move(str(item), str(VENDOR / item.name))
    exe = VENDOR / exe_name
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    (VENDOR / "VERSION").write_text(
        f"sockseek {manifest['version']} ({manifest['license']})\n"
        f"Home: {manifest['homepage']}\nSource: {manifest['source']}\n"
    )
    print(f"sockseek ready at {exe}")
    return 0


def _check_names(names):
    for name in names:
        p = Path(name)
        if p.is_absolute() or ".." in p.parts:
            raise SystemExit(f"Refusing unsafe path in archive: {name}")


if __name__ == "__main__":
    raise SystemExit(main())
