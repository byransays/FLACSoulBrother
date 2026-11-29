import pytest

from flacsoulupgrade.cli import main
from flacsoulupgrade.library import find_mp3s, resolve_folder


@pytest.fixture
def library(tmp_path):
    (tmp_path / "Artist" / "Album").mkdir(parents=True)
    (tmp_path / "Artist" / "Album" / "01 Song.mp3").write_bytes(b"")
    (tmp_path / "Artist" / "Album" / "02 Other.MP3").write_bytes(b"")
    (tmp_path / "Artist" / "Album" / "cover.jpg").write_bytes(b"")
    (tmp_path / "loose.mp3").write_bytes(b"")
    return tmp_path


def test_resolve_folder_strips_quotes_and_spaces(library):
    assert resolve_folder(f'  "{library}" ') == library.resolve()


def test_resolve_folder_rejects_missing_and_files(library):
    with pytest.raises(ValueError, match="not found"):
        resolve_folder(str(library / "nope"))
    with pytest.raises(ValueError, match="Not a folder"):
        resolve_folder(str(library / "loose.mp3"))
    with pytest.raises(ValueError, match="No folder"):
        resolve_folder("   ")


def test_find_mp3s_is_recursive_and_case_insensitive(library):
    names = [p.name for p in find_mp3s(library)]
    assert sorted(names) == ["01 Song.mp3", "02 Other.MP3", "loose.mp3"]


def test_main_uses_folder_argument(library, capsys):
    assert main([str(library)]) == 0
    assert "Found 3 mp3 files." in capsys.readouterr().out


def test_main_asks_until_folder_is_valid(library, capsys):
    answers = iter(["/definitely/not/here", str(library)])
    assert main([], input_fn=lambda _prompt: next(answers)) == 0
    captured = capsys.readouterr()
    assert "Folder not found" in captured.err
    assert "Found 3 mp3 files." in captured.out


def test_main_bad_folder_argument_fails(tmp_path, capsys):
    assert main([str(tmp_path / "missing")]) == 1
    assert "Folder not found" in capsys.readouterr().err
