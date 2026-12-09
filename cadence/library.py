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


class Track:
    def __init__(self, path):
        self.uid = next(_uids)  # stable id (unlike the list index) for MPRIS
        self.path = path
        self.uri = Path(path).absolute().as_uri()
        self.title = os.path.splitext(os.path.basename(path))[0]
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


def scan_folder(root):
    tracks = []
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if os.path.splitext(fn)[1].lower() in AUDIO_EXT:
                try:
                    tracks.append(read_track(os.path.join(dirpath, fn)))
                except (OSError, ValueError):
                    continue
    tracks.sort(
        key=lambda t: (
            natural(os.path.dirname(t.path)),
            t.disc,
            t.number,
            natural(os.path.basename(t.path)),
        )
    )
    return tracks
