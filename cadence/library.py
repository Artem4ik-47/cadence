"""Track model and folder scanning. No GTK imports, so it is testable headless."""

import itertools
import os
import re
from pathlib import Path

import mutagen

from .config import AUDIO_EXT

_uids = itertools.count()


def natural(s):
    return [int(p) if p.isdecimal() else p.lower() for p in re.split(r"(\d+)", s)]


def display_name(name):
    """`name` with undecodable filename bytes shown as U+FFFD, so it is valid text
    for labels and the tag cache (the path itself keeps the raw bytes)."""
    return os.fsencode(name).decode("utf-8", "replace")


class Track:
    def __init__(self, path):
        self.uid = next(_uids)  # stable id (unlike the list index) for MPRIS
        self.path = path
        self.uri = Path(path).absolute().as_uri()
        self.title = display_name(os.path.splitext(os.path.basename(path))[0])
        self.artist = ""
        self.album = ""
        self.length = 0.0
        self.number = 9999
        self.disc = 1


def read_track(path):
    t = Track(path)
    try:
        f = mutagen.File(path, easy=True)
        if f is not None:
            t.length = float(getattr(f.info, "length", 0) or 0)
            tags = f.tags or {}

            def first(key):
                v = tags.get(key)
                return str(v[0]) if v else ""

            t.title = first("title") or t.title
            t.artist = first("artist")
            t.album = first("album")
            m = re.match(r"\d+", first("tracknumber"))
            if m:
                t.number = int(m.group())
            m = re.match(r"\d+", first("discnumber"))
            if m:
                t.disc = int(m.group())
    except Exception:
        pass
    return t


def track_from_row(path, row):
    """Rebuild a Track from a TagCache row (without touching the file)."""
    _mtime, _size, title, artist, album, length, number, disc = row
    t = Track(path)
    t.title, t.artist, t.album = title, artist, album
    t.length, t.number, t.disc = length, number, disc
    return t


def scan_folder(root, cache=None):
    """All tracks below `root`, in playlist order.

    With a TagCache, files whose size and mtime match a cached row aren't parsed
    again, and newly parsed ones are stored for next time.
    """
    cached = cache.load(root) if cache else {}
    fresh, seen, tracks = [], set(), []
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if os.path.splitext(fn)[1].lower() not in AUDIO_EXT:
                continue
            path = os.path.join(dirpath, fn)
            try:
                st = os.stat(path)
                key = os.fsencode(path)
                row = cached.get(key)
                if row and row[0] == st.st_mtime_ns and row[1] == st.st_size:
                    t = track_from_row(path, row)
                else:
                    t = read_track(path)
                    fresh.append(
                        (key, st.st_mtime_ns, st.st_size, t.title, t.artist, t.album,
                         t.length, t.number, t.disc)
                    )
                seen.add(key)
                tracks.append(t)
            except (OSError, ValueError):
                continue
    if cache:
        cache.save(root, fresh, seen)
    tracks.sort(
        key=lambda t: (
            natural(os.path.dirname(t.path)),
            t.disc,
            t.number,
            natural(os.path.basename(t.path)),
        )
    )
    return tracks
