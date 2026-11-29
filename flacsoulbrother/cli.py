"""Entry point. With no options it opens the app window; ``--cli`` runs it in
the terminal instead, asking each question in turn."""

import argparse
import sys
from pathlib import Path

from flacsoulbrother.library import resolve_folder, resolve_output_folder
from flacsoulbrother.soulseek import DEFAULT_TIME_LIMIT
from flacsoulbrother.workflow import (
    BATCH_CHOICES, DEFAULT_BATCH, DEFAULT_THRESHOLD, RETRY_THRESHOLD, SKIP_LOG, THRESHOLD_CHOICES, Run, Settings, check_threshold,
    make_downloader,
)


def ask_until_valid(prompt, convert, input_fn):
    while True:
        try:
            return convert(input_fn(prompt))
        except ValueError as err:
            print(err, file=sys.stderr)


def parse_batch_size(raw: str) -> int:
    raw = str(raw).strip()
    if raw == "":
        return DEFAULT_BATCH
    if not raw.isdigit() or int(raw) not in BATCH_CHOICES:
        raise ValueError("Pick 50, 100, 150, ... up to 1000 albums.")
    return int(raw)


def parse_threshold(raw: str) -> int:
    raw = str(raw).strip().rstrip("%").strip()
    if raw == "":
        return DEFAULT_THRESHOLD
    if not raw.isdigit():
        raise ValueError("Pick one of: " + ", ".join(f"{t}" for t in THRESHOLD_CHOICES))
    try:
        return check_threshold(int(raw))
    except ValueError:
        raise ValueError("Pick one of: " + ", ".join(f"{t}" for t in THRESHOLD_CHOICES))


def parse_mode(raw: str) -> bool:
    """Returns True for a single album folder, False for a root folder."""
    raw = raw.strip().lower()
    if raw in ("", "r", "root"):
        return False
    if raw in ("s", "single"):
        return True
    raise ValueError("Type s for a single album folder or r for a root folder.")


def parse_yes_no(raw: str) -> bool:
    raw = raw.strip().lower()
    if raw in ("", "y", "yes"):
        return True
    if raw in ("n", "no"):
        return False
    raise ValueError("Answer y or n.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="flacsoulbrother",
        description="Upgrade an mp3 library to FLAC using Soulseek. With no options, "
        "opens the app window. With --cli, anything you leave out is asked for.",
    )
    p.add_argument("folder", nargs="?", help="mp3 folder to upgrade (only read, never changed)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--root", dest="single", action="store_false", default=None,
                      help="the folder is a root: scan its subfolders for albums")
    mode.add_argument("--single", dest="single", action="store_true",
                      help="the folder is one album")
    p.add_argument("--cli", action="store_true", help="run in the terminal instead of a window")
    p.add_argument("-o", "--output", help="folder for the FLAC downloads, progress file and log")
    p.add_argument("-b", "--batch-size", help="albums to process before pausing: 50, 100, ... 1000 (default 50)")
    p.add_argument(
        "-t", "--threshold", type=parse_threshold, metavar="PERCENT",
        help=f"minimum match score to keep a download: 10, 20, ... 100 (default {DEFAULT_THRESHOLD})",
    )
    p.add_argument(
        "--skip-log", action=argparse.BooleanOptionalAction, default=None,
        help=f'write skipped albums to "{SKIP_LOG}" in the output folder (on by default)',
    )
    p.add_argument(
        "--retry-skipped", nargs="?", const="", metavar="LOG",
        help=f'retry only the albums in a "{SKIP_LOG}" (default: the one in the output '
        "folder), usually with a lower --threshold. No mp3 folder is needed.",
    )
    p.add_argument("--scan-only", action="store_true", help="build the album list only, download nothing")
    p.add_argument(
        "--time-limit", type=int, default=DEFAULT_TIME_LIMIT, metavar="MINUTES",
        help="stop a download that takes longer than this and mark the album not found, "
        f"to be tried again next run; 0 for no limit (default {DEFAULT_TIME_LIMIT})",
    )
    p.add_argument("--sockseek", help="path to the sockseek (or sldl) program, if not on your PATH")
    p.add_argument("--sockseek-args", default="",
                   help='extra options for sockseek, e.g. "--user NAME --pass PASS"')
    return p


def main(argv=None, input_fn=input, downloader=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    if not argv:
        from flacsoulbrother.gui import launch
        return launch()
    try:
        return run_cli(args, input_fn, downloader)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Progress is saved, run again to continue.", file=sys.stderr)
        return 1


def run_cli(args, input_fn, downloader) -> int:
    if args.retry_skipped is not None:
        return retry_cli(args, input_fn, downloader)
    library = resolve_folder(args.folder) if args.folder else ask_until_valid(
        "Path to your mp3 folder (a single album, or a root folder of albums): ",
        resolve_folder, input_fn)
    if args.single is None:
        args.single = ask_until_valid(
            "Is this a single album folder (s) or a root folder to scan for albums (r)? [r]: ",
            parse_mode, input_fn)
    out_conv = lambda raw: resolve_output_folder(raw, library)
    output = out_conv(args.output) if args.output else ask_until_valid(
        "Path to the output folder for FLAC downloads: ", out_conv, input_fn)

    # Settings are checked after scanning; use placeholders until then.
    run = Run(Settings(library, output, batch_size=1, recursive=not args.single))
    remaining = run.scan()
    if args.scan_only or not remaining:
        return 0
    return download_cli(run, remaining, args, input_fn, downloader)


def retry_cli(args, input_fn, downloader) -> int:
    """Retry the albums listed in a skipped files log, usually at a lower threshold."""
    out_conv = lambda raw: resolve_output_folder(raw, None)
    output = out_conv(args.output) if args.output else ask_until_valid(
        "Path to the output folder (where the FLACs and the progress list are): ",
        out_conv, input_fn)
    log = Path(args.retry_skipped.strip().strip("'\"")).expanduser() if args.retry_skipped.strip() \
        else output / SKIP_LOG
    threshold = args.threshold if args.threshold is not None else ask_until_valid(
        f"Match threshold for the retry, one of {', '.join(map(str, THRESHOLD_CHOICES))} "
        f"(Enter for {RETRY_THRESHOLD}): ",
        lambda raw: parse_threshold(raw) if raw.strip() else RETRY_THRESHOLD, input_fn)
    run = Run(Settings(output, output, batch_size=1, threshold=threshold))
    remaining = run.scan_skipped(log)
    if args.scan_only or not remaining:
        run.prune_skip_log(log)
        return 0
    download_cli(run, remaining, args, input_fn, downloader, ask_threshold=False)
    run.prune_skip_log(log)
    return 0


def download_cli(run, remaining, args, input_fn, downloader, ask_threshold=True) -> int:
    if downloader is None:
        if args.time_limit < 0:
            raise ValueError("The time limit is a number of minutes, or 0 for no limit.")
        downloader = make_downloader(args.sockseek, args.sockseek_args,
                                     time_limit_minutes=args.time_limit)

    s = run.settings
    s.batch_size = parse_batch_size(args.batch_size) if args.batch_size else ask_until_valid(
        f"Albums to process before pausing: 50, 100, ... 1000 (Enter for {DEFAULT_BATCH}): ",
        parse_batch_size, input_fn)
    if ask_threshold:
        s.threshold = args.threshold if args.threshold is not None else ask_until_valid(
            f"Match threshold, one of {', '.join(map(str, THRESHOLD_CHOICES))} "
            f"(Enter for {DEFAULT_THRESHOLD}): ", parse_threshold, input_fn)
    s.write_skip_log = args.skip_log if args.skip_log is not None else ask_until_valid(
        f'Log skipped albums to "{SKIP_LOG}"? [Y/n]: ', parse_yes_no, input_fn)

    def wait(_size):
        answer = input_fn("Press Enter to continue, or type q to stop: ")
        return answer.strip().lower() not in ("q", "quit", "stop")

    run.download_all(remaining, downloader, wait)
    return 0
