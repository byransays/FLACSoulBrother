import csv

import pytest

from flacsoulbrother import progress as prog
from flacsoulbrother.cli import main
from flacsoulbrother.library import (
    find_mp3s,
    resolve_folder,
    resolve_output_folder,
    scan_albums,
)
from flacsoulbrother.soulseek import Result, SockseekDownloader, album_dir


@pytest.fixture
def library(tmp_path):
    lib = tmp_path / "Music"
    for artist, album in [("Artist A", "First"), ("Artist A", "Second"), ("Artist B", "Third")]:
        (lib / artist / album).mkdir(parents=True)
        (lib / artist / album / "01 Song.mp3").write_bytes(b"")
        (lib / artist / album / "02 Song.MP3").write_bytes(b"")
        (lib / artist / album / "cover.jpg").write_bytes(b"")
    return lib


def snapshot(folder):
    return sorted((p.relative_to(folder), p.stat().st_mtime_ns) for p in folder.rglob("*"))


class FakeDownloader:
    """Pretends to download: writes .flac files unless the album is in `missing`."""

    def __init__(self, missing=(), tracks=None):
        self.missing = set(missing)
        self.tracks = tracks or {}
        self.calls = []

    def download(self, artist, album, target):
        self.calls.append((artist, album))
        if album in self.missing:
            return Result(0, "no FLAC found (exit code 1)")
        target.mkdir(parents=True, exist_ok=True)
        files = []
        for name in self.tracks.get(album, ["01 Song", "02 Song"]):
            f = target / f"{name}.flac"
            f.write_bytes(b"")
            files.append(f)
        return Result(files)


def read_progress(output):
    with (output / prog.FILENAME).open(newline="") as f:
        return {row["album"]: row for row in csv.DictReader(f)}


# Folder input


def test_resolve_folder_strips_quotes_and_rejects_bad_paths(library):
    assert resolve_folder(f'  "{library}" ') == library.resolve()
    with pytest.raises(ValueError, match="not found"):
        resolve_folder(str(library / "nope"))
    with pytest.raises(ValueError, match="No folder"):
        resolve_folder("   ")


def test_output_folder_cannot_be_inside_library(library, tmp_path):
    with pytest.raises(ValueError, match="originals"):
        resolve_output_folder(str(library), library)
    with pytest.raises(ValueError, match="originals"):
        resolve_output_folder(str(library / "flac"), library)
    out = resolve_output_folder(str(tmp_path / "new" / "out"), library)
    assert out.is_dir()


# Scanning


def test_scan_uses_folder_names_when_untagged(library):
    albums = scan_albums(library)
    assert [(a.artist, a.album, a.track_count) for a in albums] == [
        ("Artist A", "First", 2),
        ("Artist A", "Second", 2),
        ("Artist B", "Third", 2),
    ]
    assert len(find_mp3s(library)) == 6


def test_scan_prefers_album_artist_tag(tmp_path):
    from mutagen.easyid3 import EasyID3

    folder = tmp_path / "lib" / "random folder"
    folder.mkdir(parents=True)
    track = folder / "x.mp3"
    track.write_bytes(b"")
    tags = EasyID3()
    tags["albumartist"] = "Real Artist"
    tags["artist"] = "Featured Guest"
    tags["album"] = "Real Album"
    tags.save(track)
    [album] = scan_albums(tmp_path / "lib")
    assert (album.artist, album.album) == ("Real Artist", "Real Album")


# Full run


def test_run_downloads_pauses_and_resumes(library, tmp_path, capsys):
    out = tmp_path / "out"
    for n in range(1, 50):  # 3 + 49 = 52 albums, so a batch of 50 pauses once
        folder = library / "Artist Z" / f"Album {n:02}"
        folder.mkdir(parents=True)
        (folder / "01 Song.mp3").write_bytes(b"")
    before = snapshot(library)

    # Batch size 50, then stop at the pause: 50 of 52 albums are processed.
    answers = iter([str(library), "", str(out), "50", "", "", "q"])
    fake = FakeDownloader(missing={"Second"}, tracks={f"Album {n:02}": ["01 Song"] for n in range(1, 50)})
    assert main(["--cli"], input_fn=lambda _p: next(answers), downloader=fake) == 0
    assert len(fake.calls) == 50
    rows = read_progress(out)
    assert rows["First"]["status"] == "done"
    assert rows["Second"]["status"] == "not_found"
    assert rows["Album 47"]["status"] == "done"
    assert [r["album"] for r in rows.values() if r["status"] == "pending"] == ["Album 48", "Album 49"]
    assert (album_dir(out, "Artist A", "First") / "01 Song.flac").exists()

    # Second run resumes: skips done albums, retries the missing one, does the rest.
    fake2 = FakeDownloader(tracks=fake.tracks)
    assert main([str(library), "--root", "-o", str(out), "-b", "50", "-t", "70", "--skip-log"],
                downloader=fake2) == 0
    assert fake2.calls == [("Artist A", "Second"), ("Artist Z", "Album 48"), ("Artist Z", "Album 49")]
    rows = read_progress(out)
    assert {r["status"] for r in rows.values()} == {"done"}
    assert rows["Second"]["attempts"] == "2"

    # The originals were never touched.
    assert snapshot(library) == before


def test_batch_size_choices():
    from flacsoulbrother.cli import parse_batch_size
    assert parse_batch_size("") == 50
    assert parse_batch_size("1000") == 1000
    for bad in ["0", "10", "75", "1050", "x"]:
        with pytest.raises(ValueError):
            parse_batch_size(bad)


def test_new_albums_added_on_rescan(library, tmp_path):
    out = tmp_path / "out"
    assert main([str(library), "--root", "-o", str(out), "--scan-only"]) == 0
    (library / "Artist C" / "Fourth").mkdir(parents=True)
    (library / "Artist C" / "Fourth" / "a.mp3").write_bytes(b"")
    assert main([str(library), "--root", "-o", str(out), "--scan-only"]) == 0
    rows = read_progress(out)
    assert set(rows) == {"First", "Second", "Third", "Fourth"}


def test_missing_sockseek_is_explained(library, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr("flacsoulbrother.soulseek.bundled_executable", lambda: None)
    assert main([str(library), "--root", "-o", str(tmp_path / "out"), "-b", "50"]) == 1
    assert "sockseek" in capsys.readouterr().err


def test_sockseek_command(tmp_path):
    from flacsoulbrother.soulseek import HIGHEST_QUALITY_PREFS, STALL_OPTIONS
    cmd = SockseekDownloader("sockseek", "--user me --pass secret").command("A", "B", tmp_path)
    assert cmd == ["sockseek", "A - B", "-p", str(tmp_path), "--format", "flac",
                   "--pref-format", "flac", *HIGHEST_QUALITY_PREFS, *STALL_OPTIONS,
                   "--user", "me", "--pass", "secret"]
    # hi-res is preferred, not penalised by sockseek's 48 kHz / 2500 kbps defaults
    assert cmd[cmd.index("--pref-min-bitdepth") + 1] == "24"
    assert int(cmd[cmd.index("--pref-max-samplerate") + 1]) > 192000
    assert "-a" in SockseekDownloader("/bin/sldl").command("A", "B", tmp_path)


def test_low_match_is_skipped_and_logged(library, tmp_path):
    out = tmp_path / "out"
    fake = FakeDownloader(tracks={"Third": ["Completely Different", "Nothing Alike", "Extra"]})
    args = [str(library), "--root", "-o", str(out), "-b", "50", "-t", "70"]
    assert main(args + ["--skip-log"], downloader=fake) == 0
    rows = read_progress(out)
    assert rows["First"]["status"] == "done"
    assert int(rows["First"]["match_score"]) >= 70
    assert rows["Third"]["status"] == "skipped_low_match"
    assert int(rows["Third"]["match_score"]) < 70
    assert not album_dir(out, "Artist B", "Third").exists()  # low match not kept
    assert not (out / ".incoming").exists()
    log = (out / "skipped files.log").read_text()
    assert "Artist B - Third" in log and "needs 70%" in log
    assert "First" not in log


def test_skip_log_can_be_turned_off(library, tmp_path):
    out = tmp_path / "out"
    fake = FakeDownloader(tracks={"Third": ["Completely Different"]})
    assert main([str(library), "--root", "-o", str(out), "-b", "50", "-t", "70", "--no-skip-log"],
                downloader=fake) == 0
    assert read_progress(out)["Third"]["status"] == "skipped_low_match"
    assert not (out / "skipped files.log").exists()


def test_threshold_must_be_a_10_percent_step(library, tmp_path, capsys):
    from flacsoulbrother.cli import parse_threshold
    assert parse_threshold("") == 70
    assert parse_threshold("80%") == 80
    for bad in ["0", "75", "110", "off"]:
        with pytest.raises(ValueError):
            parse_threshold(bad)


def test_scoring():
    from pathlib import Path
    from flacsoulbrother.matching import score_album
    good = [Path("/x/Artist - Album [FLAC]/01 - Intro.flac"), Path("/x/Artist - Album [FLAC]/02 - Song Two.flac")]
    assert score_album("Artist", "Album", ["Intro", "Song Two (Remastered)"], 2, good) >= 90
    bad = [Path("/x/Other Band - Live/01 Thing.flac")]
    assert score_album("Artist", "Album", ["Intro", "Song Two"], 2, bad) < 40


def test_single_album_folder(library, tmp_path):
    album = library / "Artist A" / "First"
    (album / "CD2").mkdir()
    (album / "CD2" / "03 Song.mp3").write_bytes(b"")
    [only] = scan_albums(album, recursive=False)
    assert (only.artist, only.album, only.track_count) == ("Artist A", "First", 3)

    out = tmp_path / "out"
    fake = FakeDownloader()
    assert main([str(album), "--single", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=fake) == 0
    assert fake.calls == [("Artist A", "First")]


def test_root_folder_folds_disc_subfolders(library):
    album = library / "Artist B" / "Double"
    for disc in ("CD1", "Disc 2"):
        (album / disc).mkdir(parents=True)
        (album / disc / "01 Song.mp3").write_bytes(b"")
    albums = {a.album: a.track_count for a in scan_albums(library)}
    assert albums == {"First": 2, "Second": 2, "Third": 2, "Double": 2}


def test_cli_asks_single_or_root(library, tmp_path):
    album = library / "Artist B" / "Third"
    answers = iter([str(album), "s", str(tmp_path / "out")])
    assert main(["--cli", "--scan-only"], input_fn=lambda _p: next(answers)) == 0
    rows = read_progress(tmp_path / "out")
    assert list(rows) == ["Third"]


def test_login_is_passed_to_sockseek(tmp_path):
    cmd = SockseekDownloader("sockseek", "", username="me", password="pw").command("A", "B", tmp_path)
    assert cmd[-4:] == ["--user", "me", "--pass", "pw"]
    assert "--user" not in SockseekDownloader("sockseek").command("A", "B", tmp_path)


def test_bundled_sockseek_is_preferred(tmp_path, monkeypatch):
    import sys
    from flacsoulbrother import soulseek
    exe = tmp_path / "vendor" / "sockseek" / ("sockseek.exe" if sys.platform == "win32" else "sockseek")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert soulseek.find_executable() == str(exe)


def test_settings_store_keeps_password_only_when_asked(tmp_path):
    from flacsoulbrother import settings_store
    path = tmp_path / "s.json"
    settings_store.save({"username": "me", "password": "pw", "remember_password": False}, path)
    assert settings_store.load(path) == {"username": "me", "remember_password": False}
    settings_store.save({"username": "me", "password": "pw", "remember_password": True}, path)
    assert settings_store.load(path)["password"] == "pw"


def test_describe_quality_reports_best_file(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import mutagen.flac
    from flacsoulbrother.soulseek import describe_quality
    infos = {"a.flac": (16, 44100), "b.flac": (24, 96000)}
    monkeypatch.setattr(mutagen.flac, "FLAC", lambda p: SimpleNamespace(
        info=SimpleNamespace(bits_per_sample=infos[p.name][0], sample_rate=infos[p.name][1])))
    assert describe_quality([tmp_path / "a.flac", tmp_path / "b.flac"]) == "24-bit/96kHz"
    assert describe_quality([]) == ""


def test_progress_from_before_rename_is_kept(library, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "flacsoulupgrade-progress.csv").write_text(
        "status,album_artist,album,source_folder\n"
        f"done,Artist A,First,{(library / 'Artist A' / 'First').resolve().as_posix()}\n")
    assert main([str(library), "--root", "-o", str(out), "--scan-only"]) == 0
    assert not (out / "flacsoulupgrade-progress.csv").exists()
    rows = read_progress(out)
    assert rows["First"]["status"] == "done"
    assert rows["Second"]["status"] == "pending"


def test_settings_from_before_rename_are_loaded(tmp_path, monkeypatch):
    import sys
    from flacsoulbrother import settings_store
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    old = tmp_path / "flacsoulupgrade" / "settings.json"
    old.parent.mkdir()
    old.write_text('{"username": "me"}')
    assert settings_store.load() == {"username": "me"}
    settings_store.save({"username": "me2"})
    assert (tmp_path / "flacsoulbrother" / "settings.json").exists()
    assert settings_store.load() == {"username": "me2"}


def test_other_folder_albums_in_same_output_are_left_alone(library, tmp_path):
    """Choosing a different mp3 folder with the same output folder must only
    process the new folder's albums, not ones left over from the earlier one."""
    out = tmp_path / "out"
    assert main([str(library / "Artist A"), "--root", "-o", str(out), "--scan-only"]) == 0
    other = tmp_path / "Other"
    (other / "New Artist" / "New Album").mkdir(parents=True)
    (other / "New Artist" / "New Album" / "01 Song.mp3").write_bytes(b"")
    fake = FakeDownloader()
    assert main([str(other), "--root", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=fake) == 0
    assert fake.calls == [("New Artist", "New Album")]
    rows = read_progress(out)
    assert rows["First"]["status"] == "pending"  # kept for when that folder is chosen again


def test_scan_skips_unreadable_folders(library, monkeypatch):
    import os
    real_walk = os.walk

    def walk(top, onerror=None, **kw):
        if onerror:
            onerror(PermissionError("Access is denied"))
        yield from real_walk(top, onerror=onerror, **kw)

    monkeypatch.setattr(os, "walk", walk)
    assert len(find_mp3s(library)) == 6


class NestedDownloader(FakeDownloader):
    """Like sockseek: puts the album in its own folder inside the target, next to
    an index file, and optionally splits it into disc folders."""

    def __init__(self, discs=False):
        super().__init__()
        self.discs = discs

    def download(self, artist, album, target):
        self.calls.append((artist, album))
        folder = target / f"{artist} - {album} [FLAC 24-96]"
        files = []
        for i, name in enumerate(["01 Song", "02 Song"]):
            sub = folder / f"CD{i + 1}" if self.discs else folder
            sub.mkdir(parents=True, exist_ok=True)
            (sub / f"{name}.flac").write_bytes(b"")
            files.append(sub / f"{name}.flac")
        (folder / "cover.jpg").write_bytes(b"")
        (target / "_index.csv").write_text("x")
        return Result(files)


def test_album_is_saved_directly_in_artist_album_folder(library, tmp_path):
    out = tmp_path / "out"
    album = library / "Artist A" / "First"
    assert main([str(album), "--single", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=NestedDownloader()) == 0
    final = album_dir(out, "Artist A", "First")
    assert sorted(p.name for p in final.iterdir()) == ["01 Song.flac", "02 Song.flac", "cover.jpg"]


def test_disc_folders_mirror_my_mp3_layout(library, tmp_path):
    out = tmp_path / "out"
    album = library / "Artist A" / "First"
    (album / "CD2").mkdir()
    (album / "02 Song.MP3").rename(album / "CD2" / "02 Song.MP3")
    assert main([str(album), "--single", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=NestedDownloader(discs=True)) == 0
    final = album_dir(out, "Artist A", "First")
    assert (final / "01 Song.flac").exists()
    assert (final / "CD2" / "02 Song.flac").exists()
    assert (final / "cover.jpg").exists()


def tag(path, title, number):
    from mutagen.easyid3 import EasyID3
    path.write_bytes(b"")
    t = EasyID3()
    t["title"], t["tracknumber"] = title, number
    t["artist"], t["album"] = "Band", "Record"
    t.save(path)


class SongAwareDownloader(FakeDownloader):
    """Album downloads return the whole 4-song album; song downloads return one."""

    album_songs = ["Opening", "Second Song", "Third Song", "Closer"]

    def __init__(self):
        super().__init__()
        self.song_calls = []

    def download(self, artist, album, target):
        self.calls.append((artist, album))
        target.mkdir(parents=True, exist_ok=True)
        files = []
        for i, name in enumerate(self.album_songs, start=1):
            f = target / f"{i:02} - {name}.flac"
            f.write_bytes(b"")
            files.append(f)
        return Result(files)

    def download_track(self, artist, title, target):
        self.song_calls.append((artist, title))
        target.mkdir(parents=True, exist_ok=True)
        f = target / f"{artist} - {title}.flac"
        f.write_bytes(b"")
        return Result([f])


def test_only_my_songs_are_kept_from_an_album_download(tmp_path):
    lib = tmp_path / "lib" / "Band" / "Record"
    lib.mkdir(parents=True)
    for i, name in enumerate(SongAwareDownloader.album_songs, start=1):
        if name != "Third Song":  # I have 3 of the 4 songs, but the tags don't say how many exist
            tag(lib / f"{i:02} {name}.mp3", name, str(i))
    out = tmp_path / "out"
    fake = SongAwareDownloader()
    assert main([str(lib), "--single", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=FakeAlbumOnly(fake)) == 0
    final = album_dir(out, "Band", "Record")
    assert sorted(p.name for p in final.iterdir()) == ["01 Opening.flac", "02 Second Song.flac", "04 Closer.flac"]
    assert read_progress(out)["Record"]["status"] == "done"


class FakeAlbumOnly:
    """Wraps a downloader but only offers whole-album downloads."""

    def __init__(self, inner):
        self.inner = inner

    def download(self, *a):
        return self.inner.download(*a)


def test_partial_album_is_fetched_song_by_song(tmp_path):
    lib = tmp_path / "lib" / "Band" / "Record"
    lib.mkdir(parents=True)
    tag(lib / "03 Third Song.mp3", "Third Song", "3/4")  # 1 of 4 songs
    out = tmp_path / "out"
    fake = SongAwareDownloader()
    assert main([str(lib), "--single", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=fake) == 0
    assert fake.calls == []  # never downloaded the whole album
    assert fake.song_calls == [("Band", "Third Song")]
    final = album_dir(out, "Band", "Record")
    assert [p.name for p in final.iterdir()] == ["03 Third Song.flac"]


def test_whole_album_uses_one_album_download(tmp_path):
    lib = tmp_path / "lib" / "Band" / "Record"
    lib.mkdir(parents=True)
    for i, name in enumerate(SongAwareDownloader.album_songs, start=1):
        tag(lib / f"{i:02} {name}.mp3", name, f"{i}/4")
    out = tmp_path / "out"
    fake = SongAwareDownloader()
    assert main([str(lib), "--single", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=fake) == 0
    assert fake.calls == [("Band", "Record")] and fake.song_calls == []
    assert len(list(album_dir(out, "Band", "Record").iterdir())) == 4


def test_song_mode_command(tmp_path):
    cmd = SockseekDownloader("sockseek").command("A", "Title", tmp_path, song=True)
    assert "--song" in cmd and "-a" not in cmd
    old = SockseekDownloader("/bin/sldl").command("A", "Title", tmp_path, song=True)
    assert "--song" not in old and "-a" not in old


# Retrying skipped albums


def test_skipped_albums_can_be_retried_at_a_lower_threshold(library, tmp_path):
    out = tmp_path / "out"
    # "Third" only offers 1 of 2 songs... and a wrong extra, so it scores low
    fake = FakeDownloader(tracks={"Third": ["01 Song", "Bonus", "Extra", "Live"]})
    assert main([str(library), "--root", "-o", str(out), "-b", "50", "-t", "100", "--skip-log"],
                downloader=fake) == 0
    log = out / "skipped files.log"
    from flacsoulbrother.workflow import read_skip_log
    skipped = read_skip_log(log)
    assert skipped == [(library / "Artist B" / "Third").resolve().as_posix()]

    fake.calls.clear()
    assert main(["--retry-skipped", "-o", str(out), "-b", "50", "-t", "10", "--skip-log"],
                downloader=fake) == 0
    assert fake.calls == [("Artist B", "Third")]  # only the skipped album, no mp3 folder needed
    assert read_progress(out)["Third"]["status"] in ("done", "partial")
    assert log.read_text() == ""  # upgraded albums are taken out of the log


def test_retry_skips_again_keeps_one_line_per_album(library, tmp_path):
    out = tmp_path / "out"
    fake = FakeDownloader(tracks={"Third": ["Nope", "Wrong", "Other", "Live"]})
    args = ["-o", str(out), "-b", "50", "-t", "100", "--skip-log"]
    assert main([str(library), "--root", *args], downloader=fake) == 0
    assert main(["--retry-skipped", str(out / "skipped files.log"), *args], downloader=fake) == 0
    lines = (out / "skipped files.log").read_text().splitlines()
    assert len(lines) == 1 and "Third" in lines[0]
    assert read_progress(out)["Third"]["status"] == "skipped_low_match"


def test_retry_rejects_a_file_that_is_not_a_skipped_log(tmp_path):
    bad = tmp_path / "notes.log"
    bad.write_text("hello\n")
    assert main(["--retry-skipped", str(bad), "-o", str(tmp_path / "out"), "-t", "50"],
                downloader=FakeDownloader()) == 1


# Update checks


def fake_release(tag="v9.1.0", draft=False):
    names = ["windows-x64.zip", "macos-arm64.zip", "macos-x64.zip", "linux-x64.tar.gz"]
    return {
        "tag_name": tag, "draft": draft, "prerelease": False,
        "html_url": f"https://github.com/x/y/releases/tag/{tag}",
        "assets": [{"name": f"FLAC-Soul-Brother-{n}", "size": 5,
                    "browser_download_url": f"https://example.invalid/{n}"} for n in names]
        + [{"name": "sockseek-3.0.6-source.tar.gz", "browser_download_url": "x"}],
    }


def test_versions_compare_numerically():
    from flacsoulbrother.updater import is_newer, parse_version
    assert parse_version("v0.10.2") == (0, 10, 2)
    assert is_newer("v0.10.0", "0.9.9") and is_newer("v1.0", "0.9")
    assert not is_newer("v0.3.2", "0.3.2") and not is_newer("v0.3", "0.3.0")
    assert not is_newer("nonsense", "0.3.2")


def test_update_picks_the_build_for_this_computer():
    from flacsoulbrother.updater import check_for_update, platform_name
    assert platform_name("Windows", "AMD64") == "windows-x64"
    assert platform_name("Darwin", "arm64") == "macos-arm64"
    assert platform_name("Darwin", "x86_64") == "macos-x64"
    assert platform_name("Linux", "x86_64") == "linux-x64"
    update = check_for_update("0.4.0", fetch=fake_release, name="macos-arm64")
    assert update.version == "9.1.0" and update.asset_name == "FLAC-Soul-Brother-macos-arm64.zip"
    assert check_for_update("9.1.0", fetch=fake_release) is None
    assert check_for_update("0.4.0", fetch=lambda: fake_release(draft=True)) is None

    def offline():
        raise OSError("no network")
    assert check_for_update("0.4.0", fetch=offline) is None


def test_update_download_saves_the_file(tmp_path):
    import io
    from flacsoulbrother.updater import Update, download

    class Response(io.BytesIO):
        headers = {"Content-Length": "5"}

    update = Update("9.1.0", "page", "FLAC-Soul-Brother-linux-x64.tar.gz", "https://example.invalid/f", 5)
    seen = []
    path = download(update, tmp_path, on_progress=lambda d, t: seen.append((d, t)),
                    opener=lambda url, timeout: Response(b"hello"))
    assert path.read_bytes() == b"hello" and path.name == update.asset_name
    assert seen[-1] == (5, 5) and not list(tmp_path.glob("*.part"))


# Stalled downloads

def fake_sockseek(tmp_path, body):
    """A stand-in sockseek: a Python script that ignores its arguments."""
    import sys
    script = tmp_path / "fake_sockseek.py"
    script.write_text(body)
    return [sys.executable, str(script)]


class ScriptDownloader(SockseekDownloader):
    def __init__(self, cmd, **kwargs):
        super().__init__("sockseek", **kwargs)
        self.cmd = cmd

    def command(self, artist, album, target, song=False):
        return self.cmd + [str(target)]


def test_stall_options_are_passed_to_sockseek(tmp_path):
    cmd = SockseekDownloader("sockseek").command("A", "B", tmp_path)
    assert cmd[cmd.index("--max-retries") + 1] == "3"
    assert "--max-stale-time" in cmd and "--no-progress" in cmd
    assert "--no-progress" not in SockseekDownloader("/bin/sldl").command("A", "B", tmp_path)


def test_hung_download_is_stopped_at_the_time_limit(tmp_path):
    import time
    lines = []
    cmd = fake_sockseek(tmp_path, "import sys, time\nprint('searching', flush=True)\n"
                                  "open(sys.argv[1] + '/half.flac', 'w').write('x')\ntime.sleep(60)\n")
    d = ScriptDownloader(cmd, on_output=lines.append, time_limit=1.5)
    start = time.monotonic()
    result = d.download("A", "B", tmp_path / "staging")
    assert time.monotonic() - start < 10
    assert result.timed_out and result.files == []  # half-written files aren't kept
    assert result.error.startswith("no FLAC found: timed out")
    assert any("Timed out" in line for line in lines)
    assert any("searching" in line for line in lines)


def test_finished_download_within_the_limit_is_kept(tmp_path):
    cmd = fake_sockseek(tmp_path, "import sys\nopen(sys.argv[1] + '/01 Song.flac', 'w').write('x')\n")
    result = ScriptDownloader(cmd, on_output=lambda line: None, time_limit=30).download(
        "A", "B", tmp_path / "staging")
    assert not result.timed_out and [f.name for f in result.files] == ["01 Song.flac"]


def test_terminal_run_also_has_a_time_limit(tmp_path):
    cmd = fake_sockseek(tmp_path, "import time\ntime.sleep(60)\n")
    result = ScriptDownloader(cmd, time_limit=1).download("A", "B", tmp_path / "staging")
    assert result.timed_out


def test_stop_ends_a_running_download(tmp_path):
    import threading
    import time
    cmd = fake_sockseek(tmp_path, "import time\ntime.sleep(60)\n")
    d = ScriptDownloader(cmd, on_output=lambda line: None, time_limit=0)
    threading.Timer(1, d.cancel).start()
    start = time.monotonic()
    result = d.download("A", "B", tmp_path / "staging")
    assert result.cancelled and time.monotonic() - start < 10


class TimingOutDownloader(FakeDownloader):
    def download(self, artist, album, target):
        self.calls.append((artist, album))
        return Result([], "no FLAC found: timed out after 10 min", timed_out=True)


def test_timed_out_album_is_marked_not_found_and_retried(library, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    lines = []
    from flacsoulbrother.workflow import Run, Settings
    run = Run(Settings(library, out, batch_size=50), log=lines.append)
    run.download_all(run.scan(), TimingOutDownloader(), lambda n: True)
    rows = read_progress(out)
    assert {r["status"] for r in rows.values()} == {prog.NOT_FOUND}
    assert "timed out" in rows["First"]["last_error"]
    assert any("tried again next run" in line for line in lines)
    again = Run(Settings(library, out, batch_size=50), log=lambda t: None)
    assert len(again.scan()) == 3


class CancelledDownloader(FakeDownloader):
    def download(self, artist, album, target):
        self.calls.append((artist, album))
        return Result([], "stopped", cancelled=True)


def test_stopped_album_is_left_as_it_was(library, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    from flacsoulbrother.workflow import Run, Settings
    run = Run(Settings(library, out, batch_size=50), log=lambda t: None)
    d = CancelledDownloader()
    run.download_all(run.scan(), d, lambda n: True, should_stop=lambda: bool(d.calls))
    rows = read_progress(out)
    assert len(d.calls) == 1
    assert {r["status"] for r in rows.values()} == {prog.PENDING}


def test_time_limit_text():
    from flacsoulbrother.soulseek import describe_time_limit, parse_time_limit
    assert parse_time_limit(describe_time_limit(15)) == 15
    assert parse_time_limit("No limit") == 0
    with pytest.raises(ValueError):
        parse_time_limit("soon")


# Checking matches before downloading

from pathlib import PurePosixPath

from flacsoulbrother.soulseek import Candidate, parse_search_results


def test_search_results_are_read_from_sockseek_json():
    text = ("[cli] Logging in\n[002] Searching\n"
            '[{"User":{"Username":"bob"},"Files":['
            '{"Filename":"@@x\\\\Music\\\\A - B\\\\01 One.flac"},'
            '{"Filename":"@@x\\\\Music\\\\A - B\\\\cover.jpg"},'
            '{"Filename":"@@x\\\\Music\\\\A - B\\\\02 Two.flac"}]},'
            '{"User":{"Username":"amy"},"File":{"Filename":"Songs\\\\03 Three.flac"}}]\n')
    album, song = parse_search_results(text)
    assert album.user == "bob" and [f.name for f in album.files] == ["01 One.flac", "02 Two.flac"]
    assert album.link == "slsk://bob/@@x/Music/A - B/"
    assert album.cover().name == "cover.jpg"
    from flacsoulbrother.soulseek import common_folder
    assert str(common_folder([PurePosixPath("a/b/CD1/1.flac"), PurePosixPath("a/b/CD2/1.flac")])) == "a/b"
    assert song.link == "slsk://amy/Songs/03 Three.flac"
    with pytest.raises(ValueError):
        parse_search_results("[cli] Login failed")


class SearchingDownloader:
    """Offers search results; records what gets downloaded."""

    def __init__(self, results):
        self.results = results
        self.searches, self.downloads = [], []

    def search(self, artist, album, song=False):
        self.searches.append((artist, album, song))
        return self.results.get(album, [])

    def _write(self, files, target):
        target.mkdir(parents=True, exist_ok=True)
        out = []
        for f in files:
            (target / f.name).write_bytes(b"")
            out.append(target / f.name)
        return Result(out)

    def download_link(self, link, target):
        c = next(c for cs in self.results.values() for c in cs if c.link == link)
        self.downloads.append([f.name for f in c.files])
        return self._write(c.files, target)

    def download_files(self, candidate, files, target):
        self.downloads.append([f.name for f in files])
        return self._write(files, target)

    def download(self, *a):
        raise AssertionError("should not fall back to a blind download")

    download_track = download


def folder(user, name, songs):
    files = [PurePosixPath(f"Music/{name}/{s}.flac") for s in songs]
    return Candidate(user, files, f"slsk://{user}/Music/{name}/")


def test_poor_matches_are_skipped_without_downloading(tmp_path):
    from flacsoulbrother.workflow import Run, Settings, SKIP_LOG
    library = tmp_path / "Music"
    (library / "Artist A" / "First").mkdir(parents=True)
    for i in range(1, 6):  # a whole album, not a few songs
        (library / "Artist A" / "First" / f"0{i} Song {i}.mp3").write_bytes(b"")
    out = tmp_path / "out"
    out.mkdir()
    d = SearchingDownloader({"First": [folder("u", "Somebody - Other", ["01 Intro", "02 Outro"])]})
    run = Run(Settings(library, out, batch_size=50), log=lambda t: None)
    run.download_all(run.scan(), d, lambda n: True)
    assert d.downloads == [] and len(d.searches) == 1
    row = read_progress(out)["First"]
    assert row["status"] == prog.SKIPPED and "search result" in row["last_error"]
    assert "Artist A - First" in (out / SKIP_LOG).read_text()


def test_only_my_songs_are_downloaded_from_the_best_match(library, tmp_path):
    from flacsoulbrother.workflow import Run, Settings
    out = tmp_path / "out"
    out.mkdir()
    d = SearchingDownloader({"First": [
        folder("bad", "Nope - Nothing", ["01 Zzz", "02 Yyy"]),
        folder("good", "Artist A - First", ["01 Song", "02 Song", "03 Bonus", "04 Remix"]),
    ]})
    run = Run(Settings(library, out, batch_size=50, threshold=50), log=lambda t: None)
    run.download_all([r for r in run.scan() if r["album"] == "First"], d, lambda n: True)
    assert len(d.searches) == 1
    assert len(d.downloads) == 1 and "03 Bonus.flac" not in d.downloads[0]
    assert read_progress(out)["First"]["status"] == prog.DONE


def whole_album(tmp_path, artist, album, songs):
    folder_ = tmp_path / "Music" / artist / album
    folder_.mkdir(parents=True)
    for i, song in enumerate(songs, start=1):
        (folder_ / f"{i:02} {song}.mp3").write_bytes(b"")
    out = tmp_path / "out"
    out.mkdir()
    return tmp_path / "Music", out


SONGS = ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]


def test_standard_album_beats_a_better_quality_live_one(tmp_path):
    from flacsoulbrother.workflow import Run, Settings
    library, out = whole_album(tmp_path, "Band", "Studio LP", SONGS)
    tracks = [f"{i:02} {s}" for i, s in enumerate(SONGS, start=1)]
    d = SearchingDownloader({"Studio LP": [  # sockseek's order: best quality first
        folder("hires", "Band - Studio LP (Live at Leeds) [24-96]", tracks),
        folder("unplug", "Band - Studio LP Acoustic", tracks),
        folder("cd", "Band - Studio LP [16-44]", tracks),
    ]})
    logs = []
    run = Run(Settings(library, out, batch_size=50), log=logs.append)
    run.download_all(run.scan(), d, lambda n: True)
    assert len(d.searches) == 1 and len(d.downloads) == 1
    assert read_progress(out)["Studio LP"]["status"] == prog.DONE
    assert any("from cd:" in line for line in logs)
    assert any("2 live/acoustic" in line for line in logs)


def test_live_album_is_used_when_no_standard_one_is_found(tmp_path):
    from flacsoulbrother.workflow import Run, Settings
    library, out = whole_album(tmp_path, "Band", "Studio LP", SONGS)
    tracks = [f"{i:02} {s}" for i, s in enumerate(SONGS, start=1)]
    d = SearchingDownloader({"Studio LP": [folder("u", "Band - Studio LP (Live)", tracks)]})
    logs = []
    run = Run(Settings(library, out, batch_size=50), log=logs.append)
    run.download_all(run.scan(), d, lambda n: True)
    assert len(d.downloads) == 1
    assert read_progress(out)["Studio LP"]["status"] == prog.DONE
    assert any("a live version as no standard one was found" in line for line in logs)


def test_my_own_live_album_is_not_treated_as_a_variant(tmp_path):
    from flacsoulbrother.workflow import Run, Settings
    library, out = whole_album(tmp_path, "Band", "Live at Leeds", SONGS)
    tracks = [f"{i:02} {s}" for i, s in enumerate(SONGS, start=1)]
    d = SearchingDownloader({"Live at Leeds": [
        folder("hires", "Band - Live at Leeds [24-96]", tracks),
        folder("cd", "Band - Live at Leeds", tracks),
    ]})
    logs = []
    run = Run(Settings(library, out, batch_size=50), log=logs.append)
    run.download_all(run.scan(), d, lambda n: True)
    assert any("from hires:" in line for line in logs)
    assert not any("live/acoustic" in line for line in logs)


def test_variant_words():
    from flacsoulbrother.matching import variant_kind
    # A song called "Live Forever" is not a live recording.
    assert variant_kind(["Oasis", "Definitely Maybe"], ["08 Live Forever.flac"],
                        ["Oasis", "Definitely Maybe", "Live Forever"]) == ""
    # Nor is the band Live.
    assert variant_kind(["Live", "Throwing Copper"], ["01 Selling the Drama.flac"],
                        ["Live", "Throwing Copper"]) == ""
    assert variant_kind(["Nirvana", "MTV Unplugged in New York"], ["01 About a Girl.flac"],
                        ["Nirvana", "Nevermind", "About a Girl"]) == "unplugged"
    assert variant_kind(["X", "Album"], ["03 - Song (Acoustic).flac"],
                        ["X", "Album", "Song"]) == "acoustic"
    assert variant_kind(["X", "Album"], ["03 - Song - Live at Wembley.flac"],
                        ["X", "Album", "Song"]) == "live"


def test_studio_take_of_a_song_beats_a_live_bonus_track(tmp_path):
    from flacsoulbrother.matching import Track, match_tracks
    mine = [Track(tmp_path / "Song.mp3", "Song")]
    live, studio = tmp_path / "12 Song (Live).flac", tmp_path / "Song.flac"
    for p in (live, studio):
        p.write_bytes(b"")
    assert match_tracks(mine, [live, studio]) == {mine[0].path: studio}


def test_song_search_prefers_a_studio_take(tmp_path):
    from flacsoulbrother.matching import Track
    from flacsoulbrother.workflow import Run, Settings
    out = tmp_path / "out"
    out.mkdir()
    live = Candidate("a", [PurePosixPath("Music/Band - Live/03 Song (Live).flac")],
                     "slsk://a/live.flac")
    studio = Candidate("b", [PurePosixPath("Music/Band - LP/03 Song.flac")],
                       "slsk://b/studio.flac")
    d = SearchingDownloader({"Song": [live, studio]})
    run = Run(Settings(tmp_path, out, batch_size=50), log=lambda t: None)
    run._fetch_song(d, "Band", Track(tmp_path / "03 Song.mp3", "Song", 3), tmp_path / "s")
    assert d.downloads == [["03 Song.flac"]]


def test_songs_upgraded_earlier_are_not_fetched_again(library, tmp_path):
    from flacsoulbrother.workflow import Run, Settings
    out = tmp_path / "out"
    (out / "Artist A" / "First").mkdir(parents=True)
    (out / "Artist A" / "First" / "01 Song.flac").write_bytes(b"")
    (out / "Artist A" / "First" / "02 Song.flac").write_bytes(b"")
    d = SearchingDownloader({})
    run = Run(Settings(library, out, batch_size=50), log=lambda t: None)
    run.download_all([r for r in run.scan() if r["album"] == "First"], d, lambda n: True)
    assert d.searches == [] and d.downloads == []
    assert read_progress(out)["First"]["status"] == prog.DONE


@pytest.fixture
def real_sockseek():
    from flacsoulbrother.soulseek import bundled_executable
    exe = bundled_executable()
    if not exe:
        pytest.skip("sockseek isn't in vendor/ (run packaging/fetch_sockseek.py)")
    return exe


def test_real_sockseek_downloads_only_matching_songs(real_sockseek, tmp_path):
    """End to end with sockseek's offline mock mode: search, score, then fetch
    only my two songs and the cover from a four-song folder."""
    from flacsoulbrother.workflow import Run, Settings
    import os
    mock = tmp_path / "mock"
    good = mock / "Artist A - First (2001) [FLAC]"
    good.mkdir(parents=True)
    for name in ["01 Song One", "02 Song Two", "03 Bonus", "04 Remix"]:
        (good / f"{name}.flac").write_bytes(os.urandom(2000))
    (good / "cover.jpg").write_bytes(os.urandom(500))
    lib = tmp_path / "Music" / "Artist A" / "First"
    lib.mkdir(parents=True)
    for name in ["01 Song One", "02 Song Two"]:
        (lib / f"{name}.mp3").write_bytes(b"")
    out = tmp_path / "out"
    out.mkdir()
    lines = []
    d = SockseekDownloader(real_sockseek, f'--mock-files-dir "{mock}" --mock-files-no-read-tags',
                           on_output=lines.append, username="x", password="y", time_limit=60)
    run = Run(Settings(tmp_path / "Music", out, batch_size=50, threshold=50), log=lines.append)
    run.download_all(run.scan(), d, lambda n: True)
    got = sorted(p.name for p in (out / "Artist A" / "First").iterdir())
    assert got == ["01 Song One.flac", "02 Song Two.flac", "cover.jpg"], "\n".join(lines)
    assert any("leaving 2 songs you don't have" in line for line in lines)


def test_failed_search_falls_back_to_a_normal_download(library, tmp_path):
    from flacsoulbrother.workflow import Run, Settings
    out = tmp_path / "out"
    out.mkdir()

    class NoSearch(FakeDownloader):
        def search(self, *a, **k):
            raise ValueError("sldl 2.x can't list search results")

    d = NoSearch()
    run = Run(Settings(library, out, batch_size=50), log=lambda t: None)
    run.download_all([r for r in run.scan() if r["album"] == "First"], d, lambda n: True)
    assert d.calls == [("Artist A", "First")]


# Installing updates in place

def make_install(tmp_path, version):
    """A fake installed app: 'FLAC Soul Brother/FLAC Soul Brother' + _internal."""
    root = tmp_path / "Apps" / "FLAC Soul Brother"
    (root / "_internal").mkdir(parents=True)
    exe = root / "FLAC Soul Brother"
    exe.write_text(version)
    (root / "_internal" / "lib.txt").write_text(version)
    return root, exe


def release_tarball(tmp_path, version):
    import io
    import tarfile
    src = tmp_path / "build" / "FLAC Soul Brother"
    (src / "_internal").mkdir(parents=True)
    (src / "FLAC Soul Brother").write_text(version)
    (src / "_internal" / "lib.txt").write_text(version)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(src, arcname="FLAC Soul Brother")
    return buf.getvalue()


def test_install_root_is_the_app_folder_or_bundle():
    from pathlib import Path
    from flacsoulbrother.updater import install_root
    assert install_root("/opt/FSB/FLAC Soul Brother") == Path("/opt/FSB").resolve()
    assert install_root("/Applications/FSB.app/Contents/MacOS/FSB").name == "FSB.app"


def test_update_is_prepared_beside_the_install_and_swapped_in(tmp_path):
    import io
    import subprocess
    import sys
    from flacsoulbrother.updater import (
        Update, can_install_in_place, helper_script, install_root, prepare)
    if sys.platform == "win32":
        pytest.skip("the swap script tested here is the macOS/Linux one")
    root, exe = make_install(tmp_path, "old")
    data = release_tarball(tmp_path, "new")

    class Response(io.BytesIO):
        headers = {"Content-Length": str(len(data))}

    assert install_root(str(exe)) == root.resolve() and can_install_in_place(root)
    update = Update("9.1.0", "page", "FLAC-Soul-Brother-linux-x64.tar.gz", "https://x.invalid/f")
    prepared = prepare(update, root.resolve(), executable=str(exe),
                       opener=lambda url, timeout: Response(data))
    assert exe.read_text() == "old"  # nothing installed is touched until the app exits
    assert prepared.staging.parent == root.resolve().parent

    script = tmp_path / "apply.sh"
    log = tmp_path / "settings" / "update.log"
    script.write_text(helper_script(prepared, pid=999999999, relaunch=False, windows=False,
                                    log=log))
    subprocess.run(["/bin/sh", str(script)], check=True, timeout=30)
    assert exe.read_text() == "new" and (root / "_internal" / "lib.txt").read_text() == "new"
    assert sorted(p.name for p in root.parent.iterdir()) == ["FLAC Soul Brother"]
    assert "Installed 9.1.0" in log.read_text()
    from flacsoulbrother.updater import last_update_problem
    assert last_update_problem(log) is None and not log.exists()


def test_failed_swap_is_logged_and_reported_once(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    from flacsoulbrother.updater import Prepared, helper_script, last_update_problem
    if sys.platform == "win32":
        pytest.skip("the swap script tested here is the macOS/Linux one")
    root, exe = make_install(tmp_path, "old")
    staging = tmp_path / ".stage"
    staging.mkdir()
    p = Prepared("9.1.0", root, staging / "new" / "missing", staging, exe)
    log = tmp_path / "update.log"
    script = tmp_path / "apply.sh"
    script.write_text(helper_script(p, pid=999999999, relaunch=False, windows=False, log=log))
    subprocess.run(["/bin/sh", str(script)], check=True, timeout=30)
    assert exe.read_text() == "old"  # the old copy is put back
    assert "could not move the new version" in last_update_problem(log)
    assert last_update_problem(log) is None  # shown once


def test_update_that_is_not_this_app_is_rejected(tmp_path):
    import io
    import tarfile
    from flacsoulbrother.updater import Update, prepare
    root, exe = make_install(tmp_path, "old")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("Something Else/readme.txt")
        info.size = 2
        t.addfile(info, io.BytesIO(b"hi"))
    data = buf.getvalue()

    class Response(io.BytesIO):
        headers = {"Content-Length": str(len(data))}

    update = Update("9.1.0", "page", "FLAC-Soul-Brother-linux-x64.tar.gz", "https://x.invalid/f")
    with pytest.raises(ValueError):
        prepare(update, root.resolve(), executable=str(exe),
                opener=lambda url, timeout: Response(data))
    assert exe.read_text() == "old"
    assert sorted(p.name for p in root.parent.iterdir()) == ["FLAC Soul Brother"]  # cleaned up


def test_zip_with_paths_outside_the_folder_is_refused(tmp_path):
    import zipfile
    from flacsoulbrother.updater import unpack
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(ValueError):
        unpack(bad, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_windows_swap_script_quotes_paths(tmp_path):
    from pathlib import Path
    from flacsoulbrother.updater import Prepared, helper_script
    p = Prepared("9.1.0", Path("C:/Apps/Bryan's FSB"), Path("C:/Apps/.stage/new/FSB"),
                 Path("C:/Apps/.stage"), Path("C:/Apps/Bryan's FSB/FLAC Soul Brother.exe"))
    log = Path("C:/Users/Bryan/AppData/Roaming/FLACSoulBrother/update.log")
    text = helper_script(p, pid=42, relaunch=True, windows=True, log=log)
    assert "Get-Process -Id 42" in text and "Bryan''s FSB" in text
    assert "Start-Process" in text and "finally" in text  # reopened even if the swap fails
    assert "FAILED:" in text and "update.log" in text
    assert "Start-Process" not in helper_script(p, pid=42, relaunch=False, windows=True, log=log)


def test_windows_helper_is_written_with_a_bom_and_started_hidden(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path
    from flacsoulbrother import updater
    calls = []

    class FakePopen:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))

    class FakeStartupInfo:
        dwFlags = 0
        wShowWindow = 1

    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    for name, value in [("CREATE_NO_WINDOW", 0x08000000), ("CREATE_NEW_PROCESS_GROUP", 0x200),
                        ("STARTF_USESHOWWINDOW", 1),
                        ("SW_HIDE", 0), ("STARTUPINFO", FakeStartupInfo)]:
        monkeypatch.setattr(subprocess, name, value, raising=False)
    monkeypatch.setattr(updater, "log_path", lambda: tmp_path / "update.log")
    p = updater.Prepared("9.1.0", tmp_path / "FSB", tmp_path / "s" / "new" / "FSB",
                         tmp_path / "s", tmp_path / "FSB" / "FSB.exe")
    p.staging.mkdir()
    updater.launch_helper(p)
    assert (p.staging / "apply-update.ps1").read_bytes().startswith(b"\xef\xbb\xbf")
    (cmd, kw), = calls
    assert kw["cwd"] == str(tmp_path)  # outside the folder being replaced
    assert "-File" in cmd and "Hidden" in cmd
    assert kw["creationflags"] == 0x08000000 | 0x200  # a hidden console, not DETACHED_PROCESS


# Soulseek login

LOGIN_TIMEOUT_LINE = ("[error] [soulseek] Failed to ensure Soulseek connection and login: "
                      "System.TimeoutException: The wait timed out after 5000 milliseconds")


def counting_script(tmp_path, line):
    """A fake sockseek that counts its runs, prints ``line`` and then hangs, the
    way sockseek keeps retrying a login that the server doesn't answer."""
    counter = tmp_path / "runs.txt"
    return counter, fake_sockseek(tmp_path, (
        "import sys, time\n"
        f"open({str(counter)!r}, 'a').write('x')\n"
        f"print({line!r}, flush=True)\n"
        "time.sleep(60)\n"))


def test_login_timeout_waits_then_stops_the_run(tmp_path):
    import time
    from flacsoulbrother.soulseek import LoginError
    counter, cmd = counting_script(tmp_path, LOGIN_TIMEOUT_LINE)
    lines = []
    d = ScriptDownloader(cmd, on_output=lines.append, time_limit=0, use_service=False)
    d.login_waits = (0.2, 0.2)
    start = time.monotonic()
    with pytest.raises(LoginError, match="server kept not answering"):
        d.download("A", "B", tmp_path / "staging")
    assert time.monotonic() - start < 10  # not left hanging until the time limit
    assert len(counter.read_text()) == 3  # first try, then one per wait
    assert sum("Waiting" in line for line in lines) == 2


def test_rejected_login_stops_at_once(tmp_path):
    from flacsoulbrother.soulseek import LoginError
    counter, cmd = counting_script(
        tmp_path, "[error] Soulseek login failed: The server rejected login attempt: INVALIDPASS")
    d = ScriptDownloader(cmd, on_output=lambda line: None, time_limit=0, use_service=False)
    with pytest.raises(LoginError, match="username or password"):
        d.download("A", "B", tmp_path / "staging")
    assert len(counter.read_text()) == 1


def test_login_problems_are_recognised():
    from flacsoulbrother.soulseek import login_problem
    assert login_problem(LOGIN_TIMEOUT_LINE) == "failed"
    assert login_problem("[warn] [soulseek] Soulseek server kicked this client, probably "
                         "because the same account logged in elsewhere.") == "kicked"
    assert login_problem("Missing Soulseek username and password.") == "rejected"
    assert login_problem("[007] SongJob: downloading: A - B") is None


def test_stop_during_login_wait_ends_quickly(tmp_path):
    import threading
    import time
    counter, cmd = counting_script(tmp_path, LOGIN_TIMEOUT_LINE)
    d = ScriptDownloader(cmd, on_output=lambda line: None, time_limit=0, use_service=False)
    d.login_waits = (60,)
    threading.Timer(1.5, d.cancel).start()
    start = time.monotonic()
    result = d.download("A", "B", tmp_path / "staging")
    assert result.cancelled and time.monotonic() - start < 10


class LoginFailingDownloader(FakeDownloader):
    def download(self, artist, album, target):
        from flacsoulbrother.soulseek import LoginError
        self.calls.append((artist, album))
        raise LoginError("Couldn't log in to Soulseek")

    def close(self):
        self.closed = True


def test_login_failure_stops_the_run_and_keeps_the_album(library, tmp_path):
    from flacsoulbrother.soulseek import LoginError
    from flacsoulbrother.workflow import Run, Settings
    out = tmp_path / "out"
    out.mkdir()
    run = Run(Settings(library, out, batch_size=50), log=lambda t: None)
    d = LoginFailingDownloader()
    with pytest.raises(LoginError):
        run.download_all(run.scan(), d, lambda n: True)
    assert len(d.calls) == 1 and d.closed
    assert {r["status"] for r in read_progress(out).values()} == {prog.PENDING}


def test_runs_go_through_the_logged_in_service(tmp_path):
    class Service:
        url = "http://127.0.0.1:5999"
    d = SockseekDownloader("sockseek", "--user me --pass secret --max-retries 5")
    d._ensure_service = lambda: Service()
    cmd = d._session_args(d.command("A", "B", tmp_path))
    assert "--user" not in cmd and "secret" not in cmd  # the service has the login
    assert cmd[-2:] == ["--remote", Service.url] and "--max-retries" in cmd
    assert not SockseekDownloader("/bin/sldl").use_service


def test_service_log_shows_only_warnings_and_spots_login_trouble():
    lines = []
    d = SockseekDownloader("sockseek", on_output=lines.append)
    d._service_line("2026-11-29 21:59:16 [info] [jobs] [22] AlbumJob: succeeded: A - B")
    d._service_line("2026-11-29 21:59:16 [error] [jobs] [22] AlbumJob: failed: A - B")
    d._service_line("   at Soulseek.SoulseekClient.ConnectInternalAsync(String address)")
    assert lines == [] and d._login_problem is None
    d._service_line("2026-11-29 21:59:16 " + LOGIN_TIMEOUT_LINE)
    assert d._login_problem == "failed" and len(lines) == 1
