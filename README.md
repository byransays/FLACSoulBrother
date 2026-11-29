# FLACSoulUpgrade

Upgrade an mp3 library to FLAC using Soulseek. Your mp3 files are only read and
never changed. The FLAC copies are saved to a separate output folder.

## What it does

1. **Scans your mp3 library** and lists every album folder with its album artist
   and album name. It reads these from the tags first and uses the folder names
   (`Artist/Album/`) when tags are missing.
2. **Saves the list as a progress file**, `flacsoulupgrade-progress.csv`, in the
   output folder. Each album's status (`pending`, `done`, `not_found`, `failed`,
   `skipped_low_match`) and match score is saved after every album. If you run
   again, `done` albums are skipped and everything else is tried again, so
   nothing is missed. New albums added to the library are picked up too.
3. **Downloads each album as FLAC** with [sockseek](https://github.com/fiso64/sockseek)
   (formerly `sldl`). It downloads into a temporary `.incoming` folder first.
4. **Scores the match** against your original album, from 0 to 100%. The score
   weighs the artist and album name (30%), the track titles (50%) and the track
   count (20%). Downloads at or above the **match threshold** are kept in
   `Output/Artist/Album/`. Downloads below it are deleted and listed in
   `skipped files.log`, which you can turn off.
5. **Pauses after each batch** of albums until you click **Continue**.

## Setup

1. Install Python 3.9 or newer. Then, in this folder, run:

   ```
   pip install .
   ```

2. Download sockseek from its [releases page](https://github.com/fiso64/sockseek/releases)
   and put it on your PATH. You can also point the app at it with the "Program"
   field, or with `--sockseek`.
3. Put your Soulseek login in sockseek's config file,
   `~/.config/sockseek/sockseek.conf`:

   ```
   username = your-name
   password = your-password
   ```

   Or enter `--user NAME --pass PASS` under "Extra options".

## Run it

```
python -m flacsoulupgrade
```

This opens the app window. In the window:

1. Choose the **mp3 library folder** and an **output folder**. The output folder
   can't be inside the library.
2. Set **Albums per batch**, which is how many albums to process before pausing.
3. Pick the **Match threshold** from the dropdown (10% to 100%, default 70%).
4. Tick or untick **Write skipped albums to "skipped files.log"**.
5. Click **Start**. After each batch, the run pauses until you click
   **Continue**. Click **Stop** to finish the current album and stop. Your
   progress is saved.

**Scan only** builds the album list without downloading anything.

### Terminal version

Add `--cli` or any other option to run in the terminal. Anything you leave out,
you'll be asked for:

```
python -m flacsoulupgrade --cli
python -m flacsoulupgrade ~/Music -o ~/FLAC -b 20 -t 80 --no-skip-log
```

Run `python -m flacsoulupgrade --help` to see every option.

## Tests

```
pip install pytest
python -m pytest
```
