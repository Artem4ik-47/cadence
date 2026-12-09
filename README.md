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

    ./install.sh              # `cadence` command, application-menu entry and icon
    ./install.sh --desktop    # the same, plus a shortcut on ~/Desktop

It runs straight from this checkout (nothing is copied but the icon and menu entry), so
`git pull` updates the installed app. Re-run the script if you move the checkout.

## Test

    pip install -e '.[dev]' && pytest

## Layout

    cadence/
      __main__.py      entry point (`python -m cadence`, or the `cadence` script)
      app.py           CadenceApp: single instance, FOLDER/FILE arguments, clean shutdown
      config.py        constants and config/cache paths
      library.py       Track model, tag reading, folder scan using the tag cache (no GTK)
      tagcache.py      SQLite cache of parsed tags, validated by file size + mtime (no GTK)
      queue.py         PlayQueue: current/pending track, history, shuffle, repeat (no GTK, thread-safe)
      player.py        Player: GStreamer playbin3 wrapper; owns the queue, emits signals
      mpris.py         MPRIS2 D-Bus interface, driven by Player
      artwork.py       embedded/folder cover art, thumbnails, tint colour, MPRIS art cache
      state.py         validated, atomically written state.json (no GTK)
      ui/
        window.py      CadenceWindow: composes the panes, actions, keys, scanning, tint
        now_playing.py cover, title, seek bar, transport controls, position timer
        playlist.py    sidebar: ListView model, filter, selection, context menu, thumbnails
        track_row.py   TrackItem (model object) and TrackRow (recycled row widget)
        dialogs.py     folder chooser and delete confirmation
        util.py        small helpers
        style.css      application CSS
    data/              .desktop entry and icon
    tests/             pytest: library, tag cache, queue and state (all run without a display)

Data flow: the UI calls `Player`; `Player` changes `PlayQueue` and emits signals
(`track-changed`, `state-changed`, `modes-changed`, `seeked`, `error`); the window,
`NowPlaying` and `Mpris` observe those signals rather than reaching into each other.

Cache locations: `~/.cache/cadence/tags.sqlite` (parsed tags; safe to delete, rebuilt on the
next scan) and `~/.cache/cadence/art/` (cover copies for MPRIS, cleared on quit).

## License

MIT, see [LICENSE](LICENSE).
