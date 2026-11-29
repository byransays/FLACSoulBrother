"""Score how well a downloaded album matches the original mp3 album.

The score (0-100) weighs three things:
  * album artist + album name    30%
  * track titles                 50%  (each original title vs. its best match)
  * track count                  20%
Names are compared loosely: case, punctuation, track numbers and extras like
"(Remastered)" or "[FLAC]" don't count against a match.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List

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


@dataclass
class Track:
    path: Path
    title: str
    number: int = 0  # track number, 0 if unknown
    total: int = 0   # tracks on the album, 0 if unknown


def _number_pair(value: str):
    """'3/12' -> (3, 12); '3' -> (3, 0); junk -> (0, 0)."""
    parts = re.findall(r"\d+", value or "")
    return (int(parts[0]) if parts else 0, int(parts[1]) if len(parts) > 1 else 0)


def track_info(path: Path) -> Track:
    """Title and track number from the tags, or from a name like '03 - Title.mp3'."""
    name_match = re.match(r"\s*(?:(\d{1,3})\s*[-._)]*\s*)?(.*)", path.stem)
    title = name_match.group(2).strip() or path.stem
    number, total = _number_pair(name_match.group(1) or "")[0], 0
    tags = None
    try:
        if path.suffix.lower() == ".mp3":
            from mutagen.easyid3 import EasyID3

            tags = EasyID3(path)
        else:
            import mutagen

            tags = mutagen.File(path, easy=True)
    except Exception:  # untagged or unreadable: keep what the file name says
        tags = None
    if tags:
        if tags.get("title"):
            title = tags["title"][0]
        tag_number, tag_total = _number_pair((tags.get("tracknumber") or [""])[0])
        number, total = tag_number or number, tag_total
    return Track(path, title, number, total)


def is_partial_album(tracks: List[Track], few: int = 3) -> bool:
    """True when the mp3 folder only holds some of an album's songs, so they
    should be fetched one by one rather than downloading the whole album.

    Uses the "3/12" style total from the track-number tags when present;
    otherwise treats a folder with only a few songs as partial.
    """
    totals = [t.total for t in tracks if t.total]
    if totals:
        return len(tracks) < max(totals)
    return len(tracks) <= few


MIN_TRACK_SIMILARITY = 0.6


def match_tracks(mine: List[Track], downloaded: List[Path]) -> Dict[Path, Path]:
    """Pair each of my mp3s with at most one downloaded FLAC, best matches first.
    FLACs that don't match one of my songs are left out."""
    theirs = [track_info(p) for p in downloaded]
    pairs = []
    for m in mine:
        for t in theirs:
            score = similarity(m.title, t.title)
            if m.number and t.number and m.number == t.number:
                score += 0.15  # same track number breaks ties between similar titles
            if score >= MIN_TRACK_SIMILARITY:
                pairs.append((score, m.path, t.path))
    result, used = {}, set()
    for _score, mp3, flac in sorted(pairs, key=lambda p: p[0], reverse=True):
        if mp3 not in result and flac not in used:
            result[mp3] = flac
            used.add(flac)
    return result
