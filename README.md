# Cadence

A gapless, folder-based music player for GNOME. Pick a folder; every track inside becomes the playlist.

## Requirements

System packages (names are Fedora's; adjust for your distro):

| Component | Minimum | Why |
|---|---|---|
| GTK 4 | 4.12 | `Gtk.CssProvider.load_from_string`, `Gtk.FileDialog` |
| libadwaita | 1.5 | `Adw.AlertDialog`, `OverlaySplitView`, `ToolbarView` |
| GStreamer + good/bad/ugly/libav plugins | 1.22 | `playbin3`, gapless via `about-to-finish` |
| PyGObject | 3.46 | bindings |
| Python | 3.10 | |
| mutagen | any recent | tags and embedded cover art |

Fedora: `sudo dnf install python3-gobject gtk4 libadwaita gstreamer1-plugins-{good,bad-free,ugly} gstreamer1-libav python3-mutagen`

## Run

    python -m cadence [FOLDER]

## Install (user)

    pip install --user .
    install -Dm644 data/io.github.cadence.Player.desktop ~/.local/share/applications/io.github.cadence.Player.desktop
    install -Dm644 data/io.github.cadence.Player.svg ~/.local/share/icons/hicolor/scalable/apps/io.github.cadence.Player.svg

## Test

    pip install -e '.[dev]' && pytest

## Layout

See `cadence/`: `library` (scan/tags), `artwork`, `queue` (play order), `player` (GStreamer),
`mpris` (D-Bus), `state` (persistence), `ui/` (widgets).
