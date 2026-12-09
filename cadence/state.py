"""Persisted settings (last folder, track, shuffle, repeat). Tolerates a corrupt file."""

import json
import os

from .config import CONFIG

DEFAULTS = {"folder": None, "track": None, "index": 0, "shuffle": False, "repeat": 0}


def sanitize(raw):
    """Coerce arbitrary decoded JSON into a dict with correctly typed values."""
    s = dict(DEFAULTS)
    if not isinstance(raw, dict):
        return s
    if isinstance(raw.get("folder"), str):
        s["folder"] = raw["folder"]
    if isinstance(raw.get("track"), str):
        s["track"] = raw["track"]
    idx = raw.get("index")
    if isinstance(idx, int) and not isinstance(idx, bool) and idx >= 0:
        s["index"] = idx
    if isinstance(raw.get("shuffle"), bool):
        s["shuffle"] = raw["shuffle"]
    rep = raw.get("repeat")
    if isinstance(rep, int) and not isinstance(rep, bool) and 0 <= rep <= 2:
        s["repeat"] = rep
    return s


def load_state(path=CONFIG):
    try:
        with open(path) as f:
            return sanitize(json.load(f))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_state(state, path=CONFIG):
    """Write atomically so a crash mid-write can't leave a truncated file."""
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, path)
    except OSError:
        pass
