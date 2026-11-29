# FLACSoulUpgrade

Upgrade an mp3 library to FLAC using Soulseek.

## Usage

Requires Python 3.9+.

```
python -m flacsoulupgrade
```

The app asks for the path to your mp3 library folder (you can drag the folder
into the terminal), then scans it and its subfolders for mp3 files.

You can also pass the folder directly, or pick it with a system dialog:

```
python -m flacsoulupgrade ~/Music
python -m flacsoulupgrade --pick
```

## Tests

```
pip install pytest
python -m pytest
```
