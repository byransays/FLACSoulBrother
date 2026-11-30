<p align="center"><img src="assets/icon.png" width="160" alt="FLAC Soul Brother icon: black sunglasses on a dark blue squircle"></p>

# FLAC Soul Brother

*Formerly FLAC Soul Upgrade.*

Upgrade an mp3 library to FLAC using Soulseek. Your mp3 files are only read and
never changed. The FLAC copies are saved to a separate output folder.

## What it does

1. **Scans your mp3s** and lists every album with its album artist and album
   name. Point it at either:
   - a **root folder**, which it scans recursively, treating every subfolder of
     mp3s as an album. Disc folders such as `CD1` and `Disc 2` are counted as
     part of their album.
   - a **single album folder**.

   It reads names from the tags first and uses the folder names
   (`Artist/Album/`) when tags are missing.
2. **Saves the list as a progress file**, `flacsoulbrother-progress.csv`, in the
   output folder. Each album's status (`pending`, `done`, `not_found`, `failed`,
   `skipped_low_match`) and match score is saved after every album. If you run
   again, `done` albums are skipped and everything else is tried again, so
   nothing is missed. New albums added to the library are picked up too.
3. **Checks the search results before downloading.** For each album it runs
   one Soulseek search with [sockseek](https://github.com/fiso64/sockseek)
   (formerly `sldl`) and scores every FLAC result against your album, from 0
   to 100%, using the file and folder names. The score weighs the artist and
   album name (30%), the track titles (50%) and the track count (20%). If no
   result reaches the **match threshold**, nothing is downloaded: the album is
   listed in `skipped files.log` (which you can turn off) and tried again next
   run. Among the results that pass, a standard album always comes before a
   live, acoustic, unplugged, demo or similar version, even when that version
   is better quality; such a version is only used when no standard one passes
   (unless your own album or song is itself live or acoustic, then it's a
   normal match). Next, the one with the most of your songs wins, and
   sockseek's quality ranking breaks ties: 24-bit and 88.2 kHz+ (hi-res)
   above 16-bit/44.1 kHz, with CD-quality FLAC still used when that's all
   there is. The same goes for songs: a studio take beats a "(Live)" one.
   This needs no extra searches; it only changes the order results are tried.
4. **Downloads only your songs.** From the chosen folder, only the FLACs that
   match one of your mp3s are fetched, plus its cover image, all in one go.
   Songs on the album that you don't have aren't downloaded at all, and songs
   upgraded on an earlier run aren't fetched again. Files land in a temporary
   `.incoming` folder and are checked again (tags and all) before they're
   kept, as a safety net. The quality you got (e.g. `24-bit/96kHz`) is
   recorded in the progress file.
5. **Replaces your songs 1:1.** Each of your mp3s is paired with one FLAC,
   which is saved in `Output/Artist/Album/` under the mp3's own file name
   (for example `03 Song.flac`), along with the cover art. If a folder holds
   only part of an album and no album folder has those songs, each song is
   searched for on its own, and only a file whose title matches is fetched.
   Songs that weren't found leave the album marked `partial`, and they're
   tried again on the next run.
6. **Pauses after each batch** of albums until you click **Continue**.
   **Never hangs on a stuck download.** Stalled transfers are dropped sooner,
   and an album that takes longer than the **Time limit per album** (default
   10 minutes) is stopped, logged as timed out and marked `not_found`, so it's
   tried again on the next run.
7. **Retries skipped albums at a lower threshold.** Import a `skipped files.log`
   and pick a lower **Retry at** threshold, and only the albums in that log are
   tried again. Albums that get upgraded are taken out of the log, and ones
   that are skipped again keep a single, updated line.

## Download (desktop app)

Download the file for your computer from the
[Releases page](https://github.com/byransays/FLACSoulBrother/releases). The
Soulseek downloader (sockseek) is built in, so there's nothing else to install.

| Computer | File |
| --- | --- |
| Windows | `FLAC-Soul-Brother-windows-x64.zip`. Unzip it and run `FLAC Soul Brother.exe`. |
| Mac (Apple Silicon) | `FLAC-Soul-Brother-macos-arm64.zip`. Unzip it and open `FLAC Soul Brother.app`. |
| Mac (Intel) | `FLAC-Soul-Brother-macos-x64.zip` |
| Linux | `FLAC-Soul-Brother-linux-x64.tar.gz`. Extract it and run `FLAC Soul Brother`. |

The app isn't code-signed yet, so the first launch shows a warning:

- **Windows:** on the "Windows protected your PC" screen, click **More info**, then **Run anyway**.
- **Mac:** right-click the app and choose **Open**, then click **Open** again.
  If macOS says the app is damaged, run
  `xattr -dr com.apple.quarantine "/path/to/FLAC Soul Brother.app"` in Terminal.

### Updates

When the app opens, it checks the Releases page for a newer version. If one is
out, a bar at the top of the window offers **Update now**. That downloads the
build for your computer and unpacks it next to the installed copy, without
touching the copy you're running. Click **Restart now** (or just close the
app) and a small helper waits for the app to exit, swaps the new copy into the
same folder, and opens it. If the swap fails, the old copy is put back. Your
settings and progress are kept, because they're stored elsewhere.

If the app's folder can't be changed without admin rights (for example
`C:\Program Files`), the button says **Download** instead and saves the build to
your Downloads folder to swap in by hand. You can turn the check off, or run it
by hand, from the **Help** menu.

Enter your Soulseek username and password in the app. If you don't have an
account, any new username and password creates one on first login.

The app logs in to Soulseek once per run and stays logged in: it starts
sockseek's background service (`sockseek daemon`, listening only on this
computer) and hands every search and download to it, rather than logging in
again for each album. The service is stopped when the run ends or pauses. If
the Soulseek server doesn't answer the login, the app waits 30 seconds, then 2
minutes, then 5 minutes before trying again, and then stops the run with a
message. Progress is saved, and the album it was on is tried again next run. A
server that keeps ignoring logins is often limiting your IP address for a while;
waiting, or connecting from another network, usually fixes it.

To publish a new release, go to **Actions > Build desktop app > Run workflow**,
enter a tag such as `v0.3.0` under "release_tag", and click **Run workflow**.
(Pushing a `v*` tag works too.) GitHub Actions builds all four downloads and
publishes them with the sockseek source code.

## Running from source

1. Install Python 3.9 or newer (with Tk). Then, in this folder, run:

   ```
   pip install .
   python packaging/fetch_sockseek.py
   ```

   The second command downloads sockseek for your computer into `vendor/` and
   checks it against a pinned checksum. If you prefer, you can install sockseek
   yourself and put it on your PATH instead.

2. To build the desktop app yourself:

   ```
   pip install pyinstaller
   pyinstaller packaging/flacsoulbrother.spec
   ```

   The app is written to `dist/`.

## Run it

```
python -m flacsoulbrother
```

This opens the app window. In the window:

1. Choose the **mp3 folder**, and pick **Root folder** or **Single album
   folder**. Then choose an **output folder**, which can't be inside the mp3
   folder.
2. Pick **Albums per batch** from the dropdown (50 to 1000 in steps of 50,
   default 50). This is how many albums to process before pausing.
3. Pick the **Match threshold** from the dropdown (10% to 100%, default 70%).
4. Pick the **Time limit per album** (5 to 60 minutes, or No limit; default
   10 minutes). A download still going after this is stopped and retried next
   run. Raise it if large hi-res albums on a slow connection get cut off.
5. Tick or untick **Write skipped albums to "skipped files.log"**.
6. Click **Start**. After each batch, the run pauses until you click
   **Continue**. Click **Stop** to stop straight away, even mid-download; the
   album being downloaded is left to do next run. Your progress is saved.

**Scan only** builds the album list without downloading anything.

Click **Options and login** to fold those two sections into a one-line
summary, so the log gets more room. The app remembers whether it's open.

To retry the albums that were skipped for a low match, open **Advanced** and
use **Retry skipped albums**: choose the `skipped files.log` (or leave it blank to use the one in
the output folder), pick a lower threshold under **Retry at** (default 50%),
and click **Retry**. The mp3 folder isn't needed for this.

### Terminal version

Add `--cli` or any other option to run in the terminal. Anything you leave out,
you'll be asked for:

```
python -m flacsoulbrother --cli
python -m flacsoulbrother ~/Music --root -o ~/FLAC -b 100 -t 80 --no-skip-log
python -m flacsoulbrother ~/Music/Artist/Album --single -o ~/FLAC -b 50 --time-limit 20
python -m flacsoulbrother --retry-skipped -o ~/FLAC -t 50
python -m flacsoulbrother --retry-skipped "~/FLAC/skipped files.log" -o ~/FLAC -t 40
```

Run `python -m flacsoulbrother --help` to see every option.

## Icon

The icon is drawn in code by `packaging/make_icon.py`. To change it, edit that
script and run `python packaging/make_icon.py`. It rewrites `assets/icon.png`,
`icon.ico` (Windows) and `icon.icns` (macOS).

## Licenses

The app bundles sockseek, which is licensed under the AGPL-3.0. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Tests

```
pip install pytest
python -m pytest
```
