"""Score how well a downloaded album matches the original mp3 album.

The score (0-100) weighs three things:
  * album artist + album name    30%
  * track titles                 50%  (each original title vs. its best match)
  * track count                  20%
Names are compared loosely: case, punctuation, track numbers and extras like
"(Remastered)" or "[FLAC]" don't count against a match.
"""

import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import List

WEIGHT_NAME = 0.3
WEIGHT_TITLES = 0.5
WEIGHT_COUNT = 0.2


def normalize(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", " ", text)  # (Remastered), [FLAC], {2011}
    text = re.sub(r"^\s*(cd|disc)?\s*\d{1,3}\s*[-._)]*\s*", " ", text)  # leading track numbers
    text = text.replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def similarity(a: str, b: str) -> float:
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return 0.0
    if a == b or a in b or b in a:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def track_title(path: Path) -> str:
    """Title tag if there is one, otherwise the file name."""
    try:
        import mutagen

        tags = mutagen.File(path, easy=True)
        if tags and tags.get("title"):
            return tags["title"][0]
    except Exception:  # unreadable or untagged: use the file name
        pass
    return path.stem


def album_tags(path: Path):
    """(album artist, album) from a downloaded file's tags, '' if missing."""
    try:
        import mutagen

        tags = mutagen.File(path, easy=True)
        if tags:
            artist = (tags.get("albumartist") or tags.get("artist") or [""])[0]
            return artist, (tags.get("album") or [""])[0]
    except Exception:
        pass
    return "", ""


def score_album(
    artist: str,
    album: str,
    original_titles: List[str],
    original_count: int,
    downloaded: List[Path],
) -> int:
    if not downloaded:
        return 0

    wanted = f"{artist} {album}"
    got_artist, got_album = album_tags(downloaded[0])
    candidates = [f"{got_artist} {got_album}", downloaded[0].parent.name,
                  f"{downloaded[0].parent.parent.name} {downloaded[0].parent.name}"]
    name_score = max(similarity(wanted, c) for c in candidates if c.strip())
    if got_album:  # an exact album tag is strong evidence even if the artist is spelled differently
        name_score = max(name_score, similarity(album, got_album) * 0.9)

    got_titles = [track_title(p) for p in downloaded]
    if original_titles:
        title_score = sum(
            max(similarity(t, g) for g in got_titles) for t in original_titles
        ) / len(original_titles)
    else:
        title_score = name_score

    count = original_count or len(original_titles)
    count_score = min(count, len(downloaded)) / max(count, len(downloaded)) if count else 1.0

    total = WEIGHT_NAME * name_score + WEIGHT_TITLES * title_score + WEIGHT_COUNT * count_score
    return round(total * 100)
