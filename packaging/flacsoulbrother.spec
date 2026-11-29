# PyInstaller spec for the desktop app. Build from the repo root:
#   python packaging/fetch_sockseek.py
#   pyinstaller packaging/flacsoulbrother.spec
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
VENDOR = ROOT / "vendor" / "sockseek"
exe_name = "sockseek.exe" if sys.platform == "win32" else "sockseek"
if not (VENDOR / exe_name).is_file():
    raise SystemExit("Run packaging/fetch_sockseek.py first to download sockseek.")

APP = "FLAC Soul Brother"

# Release builds are stamped with their tag so the app knows its version for
# update checks; the workflow writes packaging/BUILD_VERSION before building.
BUILD_VERSION = ROOT / "packaging" / "BUILD_VERSION"
extra_datas = [(str(BUILD_VERSION), ".")] if BUILD_VERSION.is_file() else []

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    binaries=[(str(VENDOR / exe_name), "vendor/sockseek")],
    datas=[
        (str(VENDOR / "LICENSE"), "vendor/sockseek"),
        (str(VENDOR / "VERSION"), "vendor/sockseek"),
        (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
        (str(ROOT / "assets" / "icon.png"), "assets"),
    ] + extra_datas,
    hiddenimports=["mutagen.easyid3", "mutagen.mp3", "mutagen.flac", "certifi"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name=APP,
    console=False,
    upx=False,
    icon=str(ROOT / "assets" / ("icon.icns" if sys.platform == "darwin" else "icon.ico")),
)
coll = COLLECT(exe, a.binaries, a.datas, name=APP, upx=False)
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP}.app",
        bundle_identifier="com.byransays.flacsoulbrother",
        icon=str(ROOT / "assets" / "icon.icns"),
        info_plist={"NSHighResolutionCapable": True},
    )
