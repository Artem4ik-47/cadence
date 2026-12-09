#!/usr/bin/env python3
"""Cadence: a gapless, folder-based music player for GNOME (GTK4 + libadwaita + GStreamer)."""

import base64
import binascii
import hashlib
import json
import os
import random
import re
import shutil
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Graphene, Gst, Gtk  # noqa: E402

import mutagen  # noqa: E402
from mutagen.flac import Picture  # noqa: E402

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
ART_PX = 88  # thumbnail size in the playlist (shown at 44px, doubled for HiDPI)
CONFIG = os.path.join(GLib.get_user_config_dir(), "cadence", "state.json")

BASE_CSS = """
.cover-frame { border-radius: 20px; box-shadow: 0 16px 40px rgba(0,0,0,.40); background: alpha(currentColor, .08); }
.play-btn { min-width: 68px; min-height: 68px; }
.time { font-feature-settings: "tnum"; font-size: 0.85em; opacity: .7; }
.track-title { font-size: 1.9em; font-weight: 800; }
.now-icon { color: @accent_color; }
.row-art { border-radius: 6px; background: alpha(currentColor, .08); }
.seek trough { min-height: 6px; border-radius: 3px; }
.seek highlight { border-radius: 3px; }
/* Let the cover-tinted gradient behind the window show through the playlist. */
.tinted .sidebar-pane, .tinted .navigation-sidebar { background: none; }
/* When the window is narrow the playlist floats over the player, so it needs
   an opaque base (set_tint layers the cover gradient on top of it). */
.tinted.collapsed .sidebar-pane { background-color: @window_bg_color; }
"""


def fmt(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def natural(s):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


class Track:
    def __init__(self, path):
        self.path = path
        self.uri = GLib.filename_to_uri(path, None)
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
                tracks.append(read_track(os.path.join(dirpath, fn)))
    tracks.sort(
        key=lambda t: (
            natural(os.path.dirname(t.path)),
            t.disc,
            t.number,
            natural(os.path.basename(t.path)),
        )
    )
    return tracks


def ogg_cover(tags):
    """Embedded art in Ogg Opus/Vorbis lives in Vorbis comments, not in .pictures.

    The standard is METADATA_BLOCK_PICTURE (a base64-encoded FLAC picture block);
    some older taggers wrote a raw base64 image to COVERART instead.
    """
    best = None
    for b64 in tags.get("metadata_block_picture") or []:
        try:
            pic = Picture(base64.b64decode(b64))
        except (binascii.Error, ValueError, mutagen.MutagenError):
            continue
        if pic.type == 3:  # front cover wins
            return pic.data
        best = best or pic.data
    if best:
        return best
    for b64 in tags.get("coverart") or []:
        try:
            return base64.b64decode(b64)
        except (binascii.Error, ValueError):
            continue
    return None


def embedded_cover(path):
    """Raw bytes of the art embedded in an audio file, or None."""
    data = None
    try:
        f = mutagen.File(path)
        if f is not None:
            if getattr(f, "pictures", None):
                data = f.pictures[0].data
            elif (
                f.tags
                and hasattr(f.tags, "get")
                and (f.tags.get("metadata_block_picture") or f.tags.get("coverart"))
            ):
                data = ogg_cover(f.tags)
            elif f.tags:
                for k in f.tags.keys():
                    if str(k).startswith("APIC"):
                        data = f.tags[k].data
                        break
                if data is None and "covr" in f.tags:
                    data = bytes(f.tags["covr"][0])
    except Exception:
        pass
    return data


def decode_pixbuf(data):
    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except GLib.Error:
        return None


def folder_cover_path(path):
    folder = os.path.dirname(path)
    try:
        for fn in os.listdir(folder):
            stem, ext = os.path.splitext(fn.lower())
            if stem in COVER_NAMES and ext in IMAGE_EXT:
                return os.path.join(folder, fn)
    except OSError:
        pass
    return None


def load_cover(path):
    """Return a GdkPixbuf for embedded art, or folder art, or None."""
    data = embedded_cover(path)
    if data:
        pb = decode_pixbuf(data)
        if pb:
            return pb
    fp = folder_cover_path(path)
    if fp:
        try:
            return GdkPixbuf.Pixbuf.new_from_file(fp)
        except GLib.Error:
            pass
    return None


def square_thumb(pb, size):
    w, h = pb.get_width(), pb.get_height()
    s = min(w, h)
    if s <= 0:
        return None
    sub = pb.new_subpixbuf((w - s) // 2, (h - s) // 2, s, s)
    return sub.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)


def load_thumb(path, size, cache):
    """Small square cover for the playlist. `cache` (owned by one worker thread)
    makes an album's shared art get decoded once instead of once per track."""
    data = embedded_cover(path)
    if data:
        key = hashlib.md5(data).hexdigest()
        if key in cache:
            return cache[key]
        pb = decode_pixbuf(data)
        if pb:
            cache[key] = square_thumb(pb, size)
            return cache[key]
    fp = folder_cover_path(path)
    if fp:
        if fp in cache:
            return cache[fp]
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(fp)
        except GLib.Error:
            pb = None
        cache[fp] = square_thumb(pb, size) if pb else None
        return cache[fp]
    return None


MPRIS_XML = """
<node>
 <interface name="org.mpris.MediaPlayer2">
  <method name="Raise"/>
  <method name="Quit"/>
  <property name="CanQuit" type="b" access="read"/>
  <property name="CanRaise" type="b" access="read"/>
  <property name="HasTrackList" type="b" access="read"/>
  <property name="Identity" type="s" access="read"/>
  <property name="DesktopEntry" type="s" access="read"/>
  <property name="SupportedUriSchemes" type="as" access="read"/>
  <property name="SupportedMimeTypes" type="as" access="read"/>
 </interface>
 <interface name="org.mpris.MediaPlayer2.Player">
  <method name="Next"/>
  <method name="Previous"/>
  <method name="Pause"/>
  <method name="PlayPause"/>
  <method name="Stop"/>
  <method name="Play"/>
  <method name="Seek"><arg direction="in" name="Offset" type="x"/></method>
  <method name="SetPosition"><arg direction="in" name="TrackId" type="o"/><arg direction="in" name="Position" type="x"/></method>
  <method name="OpenUri"><arg direction="in" name="Uri" type="s"/></method>
  <signal name="Seeked"><arg name="Position" type="x"/></signal>
  <property name="PlaybackStatus" type="s" access="read"/>
  <property name="LoopStatus" type="s" access="readwrite"/>
  <property name="Rate" type="d" access="read"/>
  <property name="Shuffle" type="b" access="readwrite"/>
  <property name="Metadata" type="a{sv}" access="read"/>
  <property name="Volume" type="d" access="readwrite"/>
  <property name="Position" type="x" access="read"/>
  <property name="MinimumRate" type="d" access="read"/>
  <property name="MaximumRate" type="d" access="read"/>
  <property name="CanGoNext" type="b" access="read"/>
  <property name="CanGoPrevious" type="b" access="read"/>
  <property name="CanPlay" type="b" access="read"/>
  <property name="CanPause" type="b" access="read"/>
  <property name="CanSeek" type="b" access="read"/>
  <property name="CanControl" type="b" access="read"/>
 </interface>
</node>
"""
V = GLib.Variant


class Mpris:
    """Exposes the player on the session bus so Noctalia, playerctl, media keys etc. can control it."""

    ROOT = "org.mpris.MediaPlayer2"
    PLAYER = "org.mpris.MediaPlayer2.Player"
    PATH = "/org/mpris/MediaPlayer2"

    def __init__(self, win):
        self.win = win
        self.conn = None
        self.node = Gio.DBusNodeInfo.new_for_xml(MPRIS_XML)
        Gio.bus_own_name(
            Gio.BusType.SESSION,
            "org.mpris.MediaPlayer2.cadence",
            Gio.BusNameOwnerFlags.NONE,
            self.on_bus,
            None,
            None,
        )

    def on_bus(self, conn, _name):
        self.conn = conn
        for iface in self.node.interfaces:
            conn.register_object(
                self.PATH, iface, self.on_call, self.on_get, self.on_set
            )

    def metadata(self):
        w = self.win
        if w.index is None or not w.tracks:
            return {}
        t = w.tracks[w.index]
        m = {
            "mpris:trackid": V("o", f"/org/cadence/track/{w.index}"),
            "mpris:length": V("x", int((w.duration or t.length) * 1e6)),
            "xesam:title": V("s", t.title),
            "xesam:album": V("s", t.album),
            "xesam:artist": V("as", [t.artist] if t.artist else []),
            "xesam:url": V("s", t.uri),
        }
        if w.art_path:
            m["mpris:artUrl"] = V("s", GLib.filename_to_uri(w.art_path, None))
        return m

    def props(self, iface):
        w = self.win
        if iface == self.ROOT:
            return {
                "CanQuit": V("b", True),
                "CanRaise": V("b", True),
                "HasTrackList": V("b", False),
                "Identity": V("s", "Cadence"),
                "DesktopEntry": V("s", APP_ID),
                "SupportedUriSchemes": V("as", ["file"]),
                "SupportedMimeTypes": V("as", []),
            }
        has = bool(w.tracks)
        status = "Stopped" if not w.started else ("Playing" if w.playing else "Paused")
        return {
            "PlaybackStatus": V("s", status),
            "LoopStatus": V("s", ["None", "Playlist", "Track"][w.repeat]),
            "Rate": V("d", 1.0),
            "MinimumRate": V("d", 1.0),
            "MaximumRate": V("d", 1.0),
            "Shuffle": V("b", w.shuffle_btn.get_active()),
            "Metadata": V("a{sv}", self.metadata()),
            "Volume": V("d", w.volume),
            "Position": V("x", int(w.position() * 1e6)),
            "CanGoNext": V("b", has),
            "CanGoPrevious": V("b", has),
            "CanPlay": V("b", has),
            "CanPause": V("b", has),
            "CanSeek": V("b", has),
            "CanControl": V("b", True),
        }

    def on_get(self, _c, _sender, _path, iface, prop):
        return self.props(iface).get(prop)

    def on_set(self, _c, _sender, _path, iface, prop, value):
        w, v = self.win, value.unpack()
        if iface != self.PLAYER:
            return False
        if prop == "LoopStatus":
            w.set_repeat({"None": 0, "Playlist": 1, "Track": 2}.get(v, 0))
        elif prop == "Shuffle":
            w.shuffle_btn.set_active(v)
        elif prop == "Volume":
            w.set_volume(v)
        else:
            return False
        return True

    def on_call(self, _c, _sender, _path, iface, method, params, invocation):
        w, args = self.win, params.unpack()
        if iface == self.ROOT:
            if method == "Raise":
                w.present()
            elif method == "Quit":
                w.quit_app()
        elif method == "Next":
            w.go_next()
        elif method == "Previous":
            w.go_prev()
        elif method == "Play":
            if not w.playing:
                w.toggle_play()
        elif method == "Pause":
            if w.playing:
                w.toggle_play()
        elif method == "PlayPause":
            w.toggle_play()
        elif method == "Stop":
            w.stop()
        elif method == "Seek":
            w.seek_to(w.position() + args[0] / 1e6)
        elif method == "SetPosition":
            w.seek_to(args[1] / 1e6)
        invocation.return_value(None)

    def changed(self, *names):
        if not self.conn:
            return
        allp = self.props(self.PLAYER)
        d = {n: allp[n] for n in names if n in allp}
        self.conn.emit_signal(
            None,
            self.PATH,
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            V("(sa{sv}as)", (self.PLAYER, d, [])),
        )

    def seeked(self, sec):
        if self.conn:
            self.conn.emit_signal(
                None, self.PATH, self.PLAYER, "Seeked", V("(x)", (int(sec * 1e6),))
            )


class CadenceWindow(Adw.ApplicationWindow):
    REPEAT_ICONS = [
        "media-playlist-consecutive-symbolic",
        "media-playlist-repeat-symbolic",
        "media-playlist-repeat-song-symbolic",
    ]

    def __init__(self, app):
        super().__init__(
            application=app, title="Cadence", default_width=1100, default_height=740
        )
        self.tracks, self.rows, self.history = [], [], []
        self.index = None
        self.pending = None
        self.started = False
        self.playing = False
        self.mpris = None
        self.art_path = None
        self.repeat = 0  # 0 off, 1 all, 2 one
        self.duration = 0.0
        self.folder = None
        self.shut_down = False
        self.skip_pending = False
        self.volume = 1.0
        self.art_gen = 0
        self.ctx_track = None

        Gst.init(None)
        self.pb = Gst.ElementFactory.make("playbin3", "player")
        self.pb.set_property("video-sink", Gst.ElementFactory.make("fakesink", None))
        self.pb.connect("about-to-finish", self.on_about_to_finish)
        bus = self.pb.get_bus()
        bus.add_signal_watch()
        bus.connect("message::stream-start", self.on_stream_start)
        bus.connect("message::eos", self.on_eos)
        bus.connect("message::error", self.on_error)

        self.tint = Gtk.CssProvider()
        base = Gtk.CssProvider()
        base.load_from_string(BASE_CSS)
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(
            display, base, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        Gtk.StyleContext.add_provider_for_display(
            display, self.tint, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )

        self.build_ui()
        self.add_actions()
        self.load_state()
        self.mpris = Mpris(self)
        GLib.timeout_add(400, self.tick)
        self.connect("close-request", self.on_close)

    # ---------- UI ----------
    def build_ui(self):
        header = Adw.HeaderBar()
        open_btn = Gtk.Button(
            icon_name="folder-open-symbolic", tooltip_text="Open folder (Ctrl+O)"
        )
        open_btn.connect("clicked", lambda *_: self.choose_folder())
        header.pack_start(open_btn)
        self.sidebar_toggle = Gtk.ToggleButton(
            icon_name="view-list-symbolic", active=True, tooltip_text="Playlist (L)"
        )
        header.pack_end(self.sidebar_toggle)

        # Player pane
        self.cover = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.cover.set_size_request(320, 320)
        self.cover_icon = Gtk.Image(
            icon_name="audio-x-generic-symbolic", pixel_size=96, opacity=0.35
        )
        overlay = Gtk.Overlay(
            child=self.cover, overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER
        )
        overlay.add_overlay(self.cover_icon)
        overlay.add_css_class("cover-frame")

        self.title_lbl = Gtk.Label(
            label="Nothing playing", ellipsize=3, max_width_chars=28
        )
        self.title_lbl.add_css_class("track-title")
        self.artist_lbl = Gtk.Label(ellipsize=3, max_width_chars=40)
        self.artist_lbl.add_css_class("title-4")
        self.album_lbl = Gtk.Label(ellipsize=3, max_width_chars=40, opacity=0.6)

        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.scale.set_draw_value(False)
        self.scale.add_css_class("seek")
        self.scale.set_hexpand(True)
        self.scale.connect("change-value", self.on_seek)
        self.t_cur = Gtk.Label(label="0:00", xalign=0)
        self.t_rem = Gtk.Label(label="0:00", xalign=1)
        for l in (self.t_cur, self.t_rem):
            l.add_css_class("time")
        times = Gtk.Box(homogeneous=True)
        times.append(self.t_cur)
        times.append(self.t_rem)

        self.shuffle_btn = Gtk.ToggleButton(
            icon_name="media-playlist-shuffle-symbolic", tooltip_text="Shuffle"
        )
        self.shuffle_btn.add_css_class("flat")
        self.shuffle_btn.add_css_class("circular")
        self.shuffle_btn.connect("toggled", lambda *_: self.mp("Shuffle"))
        prev = Gtk.Button(
            icon_name="media-skip-backward-symbolic", tooltip_text="Previous"
        )
        nxt = Gtk.Button(icon_name="media-skip-forward-symbolic", tooltip_text="Next")
        self.play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Play / Pause (Space)",
        )
        self.repeat_btn = Gtk.Button(
            icon_name=self.REPEAT_ICONS[0], tooltip_text="Repeat"
        )
        for b in (prev, nxt, self.repeat_btn):
            b.add_css_class("flat")
            b.add_css_class("circular")
        self.play_btn.add_css_class("circular")
        self.play_btn.add_css_class("suggested-action")
        self.play_btn.add_css_class("play-btn")
        prev.connect("clicked", lambda *_: self.go_prev())
        nxt.connect("clicked", lambda *_: self.go_next())
        self.play_btn.connect("clicked", lambda *_: self.toggle_play())
        self.repeat_btn.connect("clicked", self.on_repeat)

        controls = Gtk.Box(spacing=14, halign=Gtk.Align.CENTER)
        for w in (self.shuffle_btn, prev, self.play_btn, nxt, self.repeat_btn):
            w.set_valign(Gtk.Align.CENTER)
            controls.append(w)

        player = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            margin_start=32,
            margin_end=32,
            margin_bottom=24,
        )
        player.set_size_request(360, -1)
        player.append(overlay)
        for w, mt in ((self.title_lbl, 26), (self.artist_lbl, 0), (self.album_lbl, 0)):
            w.set_margin_top(mt)
            player.append(w)
        self.scale.set_margin_top(22)
        player.append(self.scale)
        player.append(times)
        controls.set_margin_top(10)
        player.append(controls)

        # Empty state
        empty = Adw.StatusPage(
            icon_name="folder-music-symbolic",
            title="Pick your music",
            description="Choose a folder and every track inside it becomes your playlist.",
        )
        self.empty = empty
        btn = Gtk.Button(label="Open Folder", halign=Gtk.Align.CENTER)
        btn.add_css_class("pill")
        btn.add_css_class("suggested-action")
        btn.connect("clicked", lambda *_: self.choose_folder())
        empty.set_child(btn)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(empty, "empty")
        self.stack.add_named(player, "player")

        # Sidebar
        self.folder_lbl = Gtk.Label(
            xalign=0, ellipsize=3, margin_start=14, margin_end=14, margin_top=12
        )
        self.folder_lbl.add_css_class("heading")
        self.count_lbl = Gtk.Label(
            xalign=0, margin_start=14, margin_bottom=6, opacity=0.6
        )
        self.count_lbl.add_css_class("caption")
        self.search = Gtk.SearchEntry(
            placeholder_text="Filter tracks",
            margin_start=10,
            margin_end=10,
            margin_bottom=8,
        )
        self.search.connect(
            "search-changed", lambda *_: self.listbox.invalidate_filter()
        )
        self.search.connect("stop-search", lambda *_: self.close_search())
        # Hidden until Ctrl+F; Esc hides it again.
        self.search_rev = Gtk.Revealer(
            child=self.search,
            reveal_child=False,
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
        )
        self.listbox = Gtk.ListBox()
        self.listbox.add_css_class("navigation-sidebar")
        self.listbox.set_filter_func(self.filter_row)
        self.listbox.connect("row-activated", self.on_row_activated)

        # Right-click menu
        menu = Gio.Menu()
        sec = Gio.Menu()
        sec.append("Move to Trash", "win.ctx-trash")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Delete Permanently…", "win.ctx-delete")
        menu.append_section(None, sec)
        self.ctx_popover = Gtk.PopoverMenu.new_from_model(menu)
        self.ctx_popover.set_parent(self.listbox)
        self.ctx_popover.set_has_arrow(False)
        self.ctx_popover.set_halign(Gtk.Align.START)
        self.listbox.connect("destroy", lambda *_: self.ctx_popover.unparent())
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self.on_row_right_click)
        self.listbox.add_controller(click)
        self.scroller = Gtk.ScrolledWindow(
            vexpand=True, child=self.listbox, hscrollbar_policy=Gtk.PolicyType.NEVER
        )
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (self.folder_lbl, self.count_lbl, self.search_rev, self.scroller):
            side.append(w)

        split = Adw.OverlaySplitView(
            content=self.stack,
            sidebar=side,
            sidebar_position=Gtk.PackType.END,
            min_sidebar_width=300,
            max_sidebar_width=380,
            sidebar_width_fraction=0.3,
        )
        split.bind_property(
            "show-sidebar", self.sidebar_toggle, "active", GObject_BIDIR()
        )
        tv = Adw.ToolbarView(content=split)
        tv.add_top_bar(header)
        tv.set_top_bar_style(Adw.ToolbarStyle.FLAT)
        self.tinted = tv
        tv.add_css_class("tinted")

        def on_collapsed(*_):
            if split.get_collapsed():
                tv.add_css_class("collapsed")
            else:
                tv.remove_css_class("collapsed")

        split.connect("notify::collapsed", on_collapsed)
        on_collapsed()
        self.split = split
        self.toasts = Adw.ToastOverlay(child=tv)
        self.set_content(self.toasts)

    def add_actions(self):
        def act(name, cb, accels):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_: cb())
            self.add_action(a)
            self.get_application().set_accels_for_action(f"win.{name}", accels)

        act("toggle", self.toggle_play, ["space"])
        act("next", self.go_next, ["<Alt>Right"])
        act("prev", self.go_prev, ["<Alt>Left"])
        act("open", self.choose_folder, ["<Primary>o"])
        act("find", self.open_search, ["<Primary>f"])
        act("ctx-trash", lambda: self.trash_track(self.ctx_track), [])
        act("ctx-delete", lambda: self.delete_track(self.ctx_track), [])
        act("hide", self.hide_window, ["<Primary>w"])
        act("quit", self.quit_app, ["<Primary>q"])

        # Del, Shift+Del and L are handled by a key controller rather than accels.
        # It runs in the bubble phase, so it only sees keys the focused widget didn't
        # use: typing "l" or pressing Delete in the filter box edits the text instead
        # of hiding the playlist or deleting a track.
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)

    def on_key(self, _ctl, keyval, _code, state):
        if state & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.ALT_MASK
            | Gdk.ModifierType.SUPER_MASK
        ):
            return False
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if keyval == Gdk.KEY_Escape:
            self.deselect_all()
            return True
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete):
            self.delete_selected() if shift else self.trash_selected()
            return True
        if keyval == Gdk.KEY_l and not shift:
            self.sidebar_toggle.set_active(not self.sidebar_toggle.get_active())
            return True
        return False

    def open_search(self):
        self.search_rev.set_reveal_child(True)
        self.search.grab_focus()

    def close_search(self):
        """Hide the filter box, clear its filter and drop keyboard focus."""
        self.search_rev.set_reveal_child(False)
        self.search.set_text("")
        self.listbox.invalidate_filter()
        self.set_focus(None)

    def deselect_all(self):
        """Esc: hide the filter box, remove the focus ring and any stray row selection."""
        if self.search_rev.get_reveal_child():
            self.close_search()
        self.set_focus(None)
        # The highlighted row always means "now playing"; drop any other selection.
        if self.index is not None and 0 <= self.index < len(self.rows):
            self.listbox.select_row(self.rows[self.index])
        else:
            self.listbox.unselect_all()

    def on_row_right_click(self, gesture, _n, x, y):
        row = self.listbox.get_row_at_y(int(y))
        if row is None:
            return
        self.ctx_track = row._track
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.ctx_popover.set_pointing_to(rect)
        self.ctx_popover.popup()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def hide_window(self):
        """Ctrl+W: hide the window but keep the app (and playback) running.

        The hidden window still belongs to the application, so GTK keeps the
        process alive; MPRIS Raise or launching Cadence again brings it back.
        """
        self.save_state()
        self.set_visible(False)

    def quit_app(self):
        """Ctrl+Q: save state, stop playback and exit."""
        self.shutdown()
        self.get_application().quit()

    # ---------- Library ----------
    def choose_folder(self):
        dlg = Gtk.FileDialog(title="Choose a music folder")
        if self.folder:
            dlg.set_initial_folder(Gio.File.new_for_path(self.folder))

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            self.open_folder(f.get_path(), autoplay=True)

        dlg.select_folder(self, None, done)

    def open_folder(self, path, autoplay=False):
        self.empty.set_description("Scanning…")

        def work():
            tracks = scan_folder(path)
            GLib.idle_add(self.set_tracks, path, tracks, autoplay)

        threading.Thread(target=work, daemon=True).start()

    def set_tracks(self, folder, tracks, autoplay):
        self.folder, self.tracks = folder, tracks
        self.index, self.pending, self.history, self.started = None, None, [], False
        self.skip_pending = False
        self.playing = False
        self.art_gen += 1  # cancels any artwork loader still running for the old folder
        self.pb.set_state(Gst.State.NULL)
        while (row := self.listbox.get_row_at_index(0)) is not None:
            self.listbox.remove(row)
        self.rows = []
        if not tracks:
            self.empty.set_description("No audio files found in that folder.")
            self.stack.set_visible_child_name("empty")
            return
        for i, t in enumerate(tracks):
            row = self.make_row(i, t)
            self.rows.append(row)
            self.listbox.append(row)
        self.load_row_art(list(zip(self.rows, [t.path for t in tracks])))
        self.folder_lbl.set_label(os.path.basename(folder.rstrip("/")) or folder)
        self.count_lbl.set_label(f"{len(tracks)} tracks")
        self.stack.set_visible_child_name("player")
        if autoplay:
            self.play_index(0)
        else:
            self.index = (
                self.restore_index
                if 0 <= getattr(self, "restore_index", 0) < len(tracks)
                else 0
            )
            self.show_track(self.index)

    def make_row(self, i, t):
        row = Adw.ActionRow(
            title=GLib.markup_escape_text(t.title),
            subtitle=GLib.markup_escape_text(
                " · ".join(x for x in (t.artist, t.album) if x)
            ),
            activatable=True,
        )
        row.set_title_lines(1)
        row.set_subtitle_lines(1)
        stack = Gtk.Stack(width_request=24)
        num = Gtk.Label(label=str(i + 1), opacity=0.5)
        num.add_css_class("caption")
        icon = Gtk.Image(icon_name="media-playback-start-symbolic")
        icon.add_css_class("now-icon")
        stack.add_named(num, "num")
        stack.add_named(icon, "icon")
        row.add_prefix(stack)
        art = Gtk.Stack(
            width_request=44,
            height_request=44,
            valign=Gtk.Align.CENTER,
            margin_top=6,
            margin_bottom=6,
            overflow=Gtk.Overflow.HIDDEN,
        )
        art.add_css_class("row-art")
        art.add_named(
            Gtk.Image(icon_name="audio-x-generic-symbolic", opacity=0.4), "none"
        )
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        art.add_named(pic, "pic")
        row.add_prefix(art)
        row._art = art
        row._pic = pic
        dur = Gtk.Label(label=fmt(t.length) if t.length else "", opacity=0.5)
        dur.add_css_class("time")
        row.add_suffix(dur)
        row._stack = stack
        row._num = num
        row._track = t
        return row

    def load_row_art(self, items):
        """Load a thumbnail for every playlist row in the background."""
        gen = self.art_gen

        def work():
            cache = {}
            for row, path in items:
                if gen != self.art_gen or self.shut_down:
                    return
                try:
                    pix = load_thumb(path, ART_PX, cache)
                except Exception:
                    pix = None
                if pix:
                    GLib.idle_add(self.set_row_art, row, pix, gen)

        threading.Thread(target=work, daemon=True).start()

    def set_row_art(self, row, pix, gen):
        if gen == self.art_gen:
            row._pic.set_paintable(Gdk.Texture.new_for_pixbuf(pix))
            row._art.set_visible_child_name("pic")
        return False

    def filter_row(self, row):
        q = self.search.get_text().lower().strip()
        if not q:
            return True
        t = row._track
        return q in f"{t.title} {t.artist} {t.album}".lower()

    def on_row_activated(self, _lb, row):
        self.history.append(self.index) if self.index is not None else None
        self.play_index(row.get_index())

    # ---------- Playback ----------
    def next_index(self):
        n = len(self.tracks)
        if not n or self.index is None:
            return None
        cur = self.index if self.pending is None else self.pending
        if self.repeat == 2:
            return cur
        if self.shuffle_btn.get_active():
            if n == 1:
                return 0 if self.repeat == 1 else None
            return random.choice([i for i in range(n) if i != cur])
        if cur + 1 < n:
            return cur + 1
        return 0 if self.repeat == 1 else None

    def play_index(self, i):
        self.pending = None
        self.skip_pending = False
        self.pb.set_state(Gst.State.NULL)
        self.pb.set_property("uri", self.tracks[i].uri)
        self.pb.set_state(Gst.State.PLAYING)
        self.index, self.started, self.playing = i, True, True
        self.show_track(i)
        self.update_play_icon()

    def toggle_play(self):
        if not self.tracks:
            return self.choose_folder()
        if not self.started:
            return self.play_index(self.index or 0)
        self.playing = not self.playing
        self.pb.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
        self.update_play_icon()

    def update_play_icon(self):
        self.play_btn.set_icon_name(
            "media-playback-pause-symbolic"
            if self.playing
            else "media-playback-start-symbolic"
        )
        self.mp("PlaybackStatus")

    def go_next(self):
        if not self.tracks:
            return
        nxt = self.next_index() if self.index is not None else 0
        if nxt is None:
            nxt = 0
        if self.index is not None:
            self.history.append(self.index)
        self.play_index(nxt)

    def go_prev(self):
        if not self.tracks:
            return
        ok, pos = self.pb.query_position(Gst.Format.TIME)
        if self.started and ok and pos > 3 * Gst.SECOND:
            self.pb.seek_simple(
                Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, 0
            )
            return
        if self.history:
            self.play_index(self.history.pop())
        elif self.index:
            self.play_index(self.index - 1)

    def on_repeat(self, _b):
        self.set_repeat((self.repeat + 1) % 3)

    def set_repeat(self, n):
        self.repeat = n
        self.repeat_btn.set_icon_name(self.REPEAT_ICONS[self.repeat])
        self.repeat_btn.set_tooltip_text(
            ["Repeat: off", "Repeat: all", "Repeat: one"][self.repeat]
        )
        self.mp("LoopStatus")

    def on_seek(self, _s, _st, value):
        if self.started:
            self.seek_to(value)
        return False

    # GStreamer callbacks. about-to-finish runs on a streaming thread: only set the uri here.
    def on_about_to_finish(self, pb):
        nxt = self.next_index()
        if nxt is not None:
            self.pending = nxt
            pb.set_property("uri", self.tracks[nxt].uri)

    def on_stream_start(self, *_):
        if self.skip_pending:
            # The gapless next track was queued and then deleted: skip past it.
            self.skip_pending = False
            nxt = self.next_index()
            if nxt is None:
                self.stop()
            else:
                self.history.append(self.index)
                self.play_index(nxt)
            return
        if self.pending is not None:
            self.history.append(self.index)
            self.index, self.pending = self.pending, None
            self.show_track(self.index)

    def on_eos(self, *_):
        self.pb.set_state(Gst.State.NULL)
        self.started = False
        self.playing = False
        self.scale.set_value(0)
        self.update_play_icon()

    def on_error(self, _bus, msg):
        err, dbg = msg.parse_error()
        print("GStreamer error:", err.message, dbg, file=sys.stderr)
        if self.index is not None and self.index + 1 < len(self.tracks):
            self.play_index(self.index + 1)

    # ---------- Removing tracks ----------
    def selected_track(self):
        """The highlighted playlist row, falling back to the current track."""
        row = self.listbox.get_selected_row()
        if row is not None:
            return row._track
        if self.index is not None and self.tracks:
            return self.tracks[self.index]
        return None

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=3))

    def trash_selected(self):
        """Del: move to Trash right away (it can be restored from there)."""
        self.trash_track(self.selected_track())

    def trash_track(self, t):
        if t is None:
            return
        try:
            Gio.File.new_for_path(t.path).trash(None)
        except GLib.Error as e:
            self.toast(f"Couldn't move to Trash: {e.message}")
            return
        self.drop_track(t)
        self.toast(f"Moved “{t.title}” to Trash")

    def delete_selected(self):
        """Shift+Del: delete from disk for good, after asking."""
        self.delete_track(self.selected_track())

    def delete_track(self, t):
        if t is None:
            return
        dlg = Adw.AlertDialog(
            heading="Delete Track Permanently?",
            body=f"“{t.title}” will be deleted from disk. This can’t be undone.",
        )
        dlg.add_response("cancel", "_Cancel")
        dlg.add_response("delete", "_Delete")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_response(_d, response):
            if response != "delete":
                return
            try:
                os.remove(t.path)
            except OSError as e:
                self.toast(f"Couldn't delete: {e.strerror or e}")
                return
            self.drop_track(t)
            self.toast(f"Deleted “{t.title}”")

        dlg.connect("response", on_response)
        dlg.present(self)

    def drop_track(self, t):
        """Take a track out of the playlist and keep every index pointing at the right song."""
        i = next((k for k, x in enumerate(self.tracks) if x is t), None)
        if (
            i is None
        ):  # already gone (e.g. the list was reloaded while the dialog was open)
            return
        was_current = i == self.index
        was_playing = self.started and self.playing

        del self.tracks[i]
        self.listbox.remove(self.rows.pop(i))
        for r in self.rows[i:]:
            r._num.set_label(str(r.get_index() + 1))
        self.history = [k - 1 if k > i else k for k in self.history if k != i]
        if self.pending == i:
            self.pending, self.skip_pending = None, True
        elif self.pending is not None and self.pending > i:
            self.pending -= 1

        n = len(self.tracks)
        self.count_lbl.set_label(f"{n} tracks")
        if not n:
            self.stop()
            self.index, self.art_path = None, None
            self.set_title("Cadence")
            self.set_tint(None)
            self.empty.set_description("No audio files left in that folder.")
            self.stack.set_visible_child_name("empty")
            self.mp(
                "Metadata",
                "CanGoNext",
                "CanGoPrevious",
                "CanPlay",
                "CanPause",
                "CanSeek",
            )
            return

        if was_current:
            nxt = i if i < n else 0  # the track that followed it in the list
            if was_playing:
                self.play_index(nxt)
            else:
                self.stop()
                self.index = nxt
                self.show_track(nxt)
        else:
            if self.index is not None and self.index > i:
                self.index -= 1
            self.listbox.select_row(self.rows[min(i, n - 1)])
        # Keep focus in the list so Del can be pressed again on the next track.
        row = self.listbox.get_selected_row()
        if row is not None:
            row.grab_focus()

    # ---------- Now playing ----------
    def show_track(self, i):
        t = self.tracks[i]
        self.title_lbl.set_label(t.title)
        self.artist_lbl.set_label(t.artist or "Unknown artist")
        self.album_lbl.set_label(t.album)
        self.set_title(f"{t.title} · Cadence")
        self.duration = t.length
        self.scale.set_range(0, max(t.length, 1))
        self.scale.set_value(0)
        self.t_cur.set_label("0:00")
        self.t_rem.set_label(fmt(t.length))
        for j, r in enumerate(self.rows):
            r._stack.set_visible_child_name("icon" if j == i else "num")
        row = self.rows[i]
        self.listbox.select_row(row)
        GLib.idle_add(self.scroll_to, row)
        pix = load_cover(t.path)
        self.art_path = self.save_art(pix, t) if pix else None
        self.mp(
            "Metadata", "CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek"
        )
        if pix:
            self.cover.set_paintable(Gdk.Texture.new_for_pixbuf(pix))
            self.cover_icon.set_visible(False)
            px = pix.scale_simple(1, 1, GdkPixbuf.InterpType.BILINEAR).get_pixels()
            self.set_tint(px[0], px[1], px[2])
        else:
            self.cover.set_paintable(None)
            self.cover_icon.set_visible(True)
            self.set_tint(None)

    def scroll_to(self, row):
        ok, pt = row.compute_point(self.listbox, Graphene.Point.zero())
        if ok:
            adj = self.scroller.get_vadjustment()
            adj.set_value(pt.y - (adj.get_page_size() - row.get_height()) / 2)
        return False

    def set_tint(self, r, g=0, b=0):
        if r is None:
            css = ".tinted { background: none; }"
        else:
            grad = (
                f"linear-gradient(160deg, rgba({r},{g},{b},.45), @window_bg_color 78%)"
            )
            css = (
                f".tinted {{ background: {grad}; }}\n"
                f".tinted.collapsed .sidebar-pane {{ background-image: {grad}; }}"
            )
        self.tint.load_from_string(css)

    def tick(self):
        if self.started:
            ok, pos = self.pb.query_position(Gst.Format.TIME)
            ok2, dur = self.pb.query_duration(Gst.Format.TIME)
            if ok2 and dur > 0 and abs(dur / Gst.SECOND - self.duration) > 0.5:
                self.duration = dur / Gst.SECOND
                self.scale.set_range(0, self.duration)
            if ok:
                p = pos / Gst.SECOND
                self.scale.set_value(p)
                self.t_cur.set_label(fmt(p))
                self.t_rem.set_label("-" + fmt(max(0, self.duration - p)))
        return True

    # ---------- MPRIS helpers ----------
    def mp(self, *props):
        if self.mpris:
            self.mpris.changed(*props)

    def set_volume(self, v):
        """No slider any more: playback runs at full level and the system volume
        does the rest. MPRIS clients can still set it, since the spec requires it."""
        self.volume = min(max(v, 0.0), 1.0)
        self.pb.set_property("volume", self.volume**3)
        self.mp("Volume")

    def position(self):
        ok, pos = self.pb.query_position(Gst.Format.TIME)
        return pos / Gst.SECOND if ok and self.started else 0.0

    def seek_to(self, sec):
        if self.started:
            self.pb.seek_simple(
                Gst.Format.TIME,
                Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                int(max(0, sec) * Gst.SECOND),
            )
            if self.mpris:
                self.mpris.seeked(sec)

    def stop(self):
        self.pb.set_state(Gst.State.NULL)
        self.started = self.playing = False
        self.scale.set_value(0)
        self.update_play_icon()

    def save_art(self, pix, t):
        """Write cover to the cache so the shell can load it via mpris:artUrl."""
        d = os.path.join(GLib.get_user_cache_dir(), "cadence")
        p = os.path.join(d, hashlib.md5(t.path.encode()).hexdigest() + ".png")
        try:
            os.makedirs(d, exist_ok=True)
            if not os.path.exists(p):
                w, h = pix.get_width(), pix.get_height()
                if max(w, h) > 600:
                    k = 600 / max(w, h)
                    pix = pix.scale_simple(
                        int(w * k), int(h * k), GdkPixbuf.InterpType.BILINEAR
                    )
                pix.savev(p, "png", [], [])
            return p
        except (OSError, GLib.Error):
            return None

    # ---------- Persistence ----------
    def load_state(self):
        try:
            with open(CONFIG) as f:
                s = json.load(f)
        except (OSError, ValueError):
            s = {}
        self.set_volume(1.0)
        self.shuffle_btn.set_active(s.get("shuffle", False))
        self.repeat = (s.get("repeat", 0) - 1) % 3
        self.on_repeat(None)
        self.restore_index = s.get("index", 0)
        folder = (
            sys.argv[1]
            if len(sys.argv) > 1 and os.path.isdir(sys.argv[1])
            else s.get("folder")
        )
        if folder and os.path.isdir(folder):
            self.open_folder(folder, autoplay=len(sys.argv) > 1)

    def save_state(self):
        try:
            os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
            with open(CONFIG, "w") as f:
                json.dump(
                    {
                        "folder": self.folder,
                        "index": self.index or 0,
                        "shuffle": self.shuffle_btn.get_active(),
                        "repeat": self.repeat,
                    },
                    f,
                )
        except OSError:
            pass

    def shutdown(self):
        if self.shut_down:
            return
        self.shut_down = True
        self.save_state()
        self.pb.set_state(Gst.State.NULL)
        shutil.rmtree(
            os.path.join(GLib.get_user_cache_dir(), "cadence"), ignore_errors=True
        )

    def on_close(self, *_):
        """Window X button: same as Ctrl+W, hide and keep playing (Ctrl+Q quits)."""
        self.hide_window()
        return True


def GObject_BIDIR():
    from gi.repository import GObject

    return GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE


class CadenceApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        wins = self.get_windows()
        win = wins[0] if wins else CadenceWindow(self)
        win.present()


if __name__ == "__main__":
    sys.exit(CadenceApp().run([sys.argv[0]]))
