"""Command line entry point: ask for the mp3 library folder, then scan it."""

import argparse
import sys
from pathlib import Path

from flacsoulupgrade.library import find_mp3s, resolve_folder


def pick_folder_dialog() -> str:
    """Open the system folder picker and return the chosen path ('' if cancelled)."""
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    try:
        return filedialog.askdirectory(title="Choose your mp3 library folder") or ""
    finally:
        root.destroy()


def ask_for_folder(input_fn=input) -> Path:
    """Keep asking in the terminal until the user gives an existing folder."""
    while True:
        raw = input_fn("Path to your mp3 library folder: ")
        try:
            return resolve_folder(raw)
        except ValueError as err:
            print(err, file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flacsoulupgrade",
        description="Upgrade an mp3 library to FLAC using Soulseek.",
    )
    parser.add_argument(
        "folder",
        nargs="?",
        help="mp3 library folder to scan. If left out, you'll be asked for it.",
    )
    parser.add_argument(
        "--pick",
        action="store_true",
        help="choose the folder with a system folder picker instead of typing it",
    )
    return parser


def main(argv=None, input_fn=input) -> int:
    args = build_parser().parse_args(argv)

    try:
        if args.folder:
            folder = resolve_folder(args.folder)
        elif args.pick:
            chosen = pick_folder_dialog()
            if not chosen:
                print("No folder chosen.", file=sys.stderr)
                return 1
            folder = resolve_folder(chosen)
        else:
            folder = ask_for_folder(input_fn)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        return 1

    mp3s = find_mp3s(folder)
    print(f"Library: {folder}")
    print(f"Found {len(mp3s)} mp3 file{'s' if len(mp3s) != 1 else ''}.")
    for path in mp3s[:10]:
        print(f"  {path.relative_to(folder)}")
    if len(mp3s) > 10:
        print(f"  ... and {len(mp3s) - 10} more")
    return 0
