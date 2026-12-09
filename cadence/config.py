"""Constants and filesystem locations."""

import os

APP_ID = "io.github.cadence.Player"
AUDIO_EXT = {
    ".mp3",
    ".flac",
    ".ogg",
    ".oga",
    ".opus",
    ".m4a",
    ".aac",
    ".wav",
    ".wma",
    ".aiff",
    ".ape",
}
COVER_NAMES = {"cover", "folder", "front", "album", "artwork"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
COVER_PX = 640  # the now-playing cover is always this square (keeps layout constant)
ART_PX = 88  # thumbnail size in the playlist (shown at 44px, doubled for HiDPI)

CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "cadence"
)
CACHE_DIR = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "cadence"
)
CONFIG = os.path.join(CONFIG_DIR, "state.json")
