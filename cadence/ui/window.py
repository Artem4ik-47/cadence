"""Main window: composes the panes and wires them to the player."""

import os
import queue
import shutil
import threading
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ..artwork import cover_texture, dominant_color, load_cover, save_art
from ..config import ART_CACHE_DIR
from ..library import scan_folder
from ..tagcache import TagCache
from ..mpris import Mpris
from ..player import Player
from ..state import load_state, save_state
from . import dialogs
from .now_playing import NowPlaying
from .playlist import Playlist
from .tint import TintBin

CSS_PATH = Path(__file__).with_name("style.css")


class CadenceWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(
            application=app, title="Cadence", default_width=1100, default_height=740
        )
        self.player = Player()
        self.mpris = None
        self.art_path = None  # cover file for MPRIS clients
        self.folder = None
        self.shut_down = False
        self.scan_gen = 0
        self.saved = {}
        self.cover_gen = 0  # bumped per track change; late cover results are dropped
        self.cover_queue = queue.LifoQueue()  # newest request is served first
        threading.Thread(target=self.cover_worker, daemon=True).start()

        css = Gtk.CssProvider()
        css.load_from_path(str(CSS_PATH))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.build_ui()
        self.add_actions()
        self.player.connect("track-changed", lambda _p, i: self.show_track(i))
        self.player.connect("error", lambda _p, text: self.toast(text))
        self.load_state()
        self.mpris = Mpris(self.player, self)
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

        self.now_playing = NowPlaying(self.player)
        self.now_playing.connect("toggle-requested", lambda *_: self.toggle_play())
        self.playlist = Playlist()
        self.playlist.connect("activated", lambda _p, i: self.player.play_index(i))
        # Tint layers: one behind the whole window, and one on the sidebar that only
        # draws when the sidebar floats over the player (its own opaque base then).
        self.window_tint = TintBin()
        self.sidebar_tint = TintBin(child=self.playlist)
        self.sidebar_tint.set_enabled(False)

        self.empty = Adw.StatusPage(
            icon_name="folder-music-symbolic",
            title="Pick your music",
            description="Choose a folder and every track inside it becomes your playlist.",
        )
        btn = Gtk.Button(label="Open Folder", halign=Gtk.Align.CENTER)
        btn.add_css_class("pill")
        btn.add_css_class("suggested-action")
        btn.connect("clicked", lambda *_: self.choose_folder())
        self.empty.set_child(btn)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self.empty, "empty")
        self.stack.add_named(self.now_playing, "player")

        split = Adw.OverlaySplitView(
            content=self.stack,
            sidebar=self.sidebar_tint,
            sidebar_position=Gtk.PackType.END,
            min_sidebar_width=300,
            max_sidebar_width=380,
            sidebar_width_fraction=0.3,
        )
        split.bind_property(
            "show-sidebar",
            self.sidebar_toggle,
            "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        tv = Adw.ToolbarView(content=split)
        tv.add_top_bar(header)
        tv.set_top_bar_style(Adw.ToolbarStyle.FLAT)
        tv.add_css_class("tinted")

        def on_collapsed(*_):
            collapsed = split.get_collapsed()
            self.sidebar_tint.set_enabled(collapsed)
            if collapsed:
                tv.add_css_class("collapsed")
            else:
                tv.remove_css_class("collapsed")

        split.connect("notify::collapsed", on_collapsed)
        on_collapsed()
        self.window_tint.set_child(tv)
        self.toasts = Adw.ToastOverlay(child=self.window_tint)
        self.set_content(self.toasts)

    def add_actions(self):
        def act(name, cb, accels):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_: cb())
            self.add_action(a)
            self.get_application().set_accels_for_action(f"win.{name}", accels)

        act("toggle", self.toggle_play, ["space"])
        act("next", self.player.go_next, ["<Alt>Right"])
        act("prev", self.player.go_prev, ["<Alt>Left"])
        act("open", self.choose_folder, ["<Primary>o"])
        act("find", self.playlist.open_search, ["<Primary>f"])
        act("ctx-trash", lambda: self.trash_track(self.playlist.ctx_track), [])
        act("ctx-delete", lambda: self.delete_track(self.playlist.ctx_track), [])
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

    def deselect_all(self):
        """Esc: hide the filter box, remove the focus ring and any stray row selection."""
        if self.playlist.search_open():
            self.playlist.close_search()
        self.set_focus(None)
        self.playlist.reselect(self.player.index)

    def hide_window(self):
        """Ctrl+W: hide the window but keep the app (and playback) running.

        The hidden window still belongs to the application, so GTK keeps the
        process alive; MPRIS Raise or launching Cadence again brings it back.
        """
        self.save_state()
        self.set_visible(False)

    def quit_app(self):
        """Ctrl+Q: quit the app; CadenceApp.do_shutdown saves state and stops playback."""
        self.get_application().quit()

    def toggle_play(self):
        if not self.player.tracks:
            return self.choose_folder()
        self.player.toggle_play()

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=3))

    # ---------- Library ----------
    def choose_folder(self):
        dialogs.choose_folder(
            self, self.folder, lambda path: self.open_folder(path, autoplay=True)
        )

    def open_folder(self, path, autoplay=False, track=None, index=0):
        """Scan `path` in the background, then show it.

        `track` (a file path) and `index` say where to start; a newer call
        supersedes any scan still running.
        """
        self.scan_gen += 1
        gen = self.scan_gen
        self.empty.set_description("Scanning…")

        def work():
            try:
                tracks = scan_folder(path, TagCache())
            except Exception as e:  # keep the UI from sticking on "Scanning…"
                GLib.idle_add(self.scan_failed, gen, str(e))
                return
            GLib.idle_add(self.set_tracks, gen, path, tracks, autoplay, track, index)

        threading.Thread(target=work, daemon=True).start()

    def scan_failed(self, gen, message):
        if gen == self.scan_gen:
            self.empty.set_description(f"Couldn’t read that folder: {message}")
            self.stack.set_visible_child_name("empty")
        return False

    def set_tracks(self, gen, folder, tracks, autoplay, track=None, index=0):
        if gen != self.scan_gen:  # a newer folder was requested meanwhile
            return False
        self.folder = folder
        self.player.load(tracks)
        self.playlist.set_tracks(folder, tracks)
        if not tracks:
            self.empty.set_description("No audio files found in that folder.")
            self.stack.set_visible_child_name("empty")
            return False
        self.stack.set_visible_child_name("player")
        # Prefer the remembered file; fall back to its old position, then the start.
        i = next((k for k, t in enumerate(tracks) if t.path == track), None)
        if i is None:
            i = index if 0 <= index < len(tracks) else 0
        if autoplay:
            self.player.play_index(i)
        else:
            self.player.select(i)
            self.show_track(i)
        return False

    # ---------- Removing tracks ----------
    def selected_track(self):
        """The highlighted playlist row. No fallback: with nothing highlighted, Del
        must not guess and trash whatever happens to be playing."""
        return self.playlist.selected_track()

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

        def confirmed():
            try:
                os.remove(t.path)
            except OSError as e:
                self.toast(f"Couldn't delete: {e.strerror or e}")
                return
            self.drop_track(t)
            self.toast(f"Deleted “{t.title}”")

        dialogs.confirm_delete(self, t, confirmed)

    def drop_track(self, t):
        """Take a track out of the playlist and keep every index pointing at the right song."""
        p = self.player
        i = next((k for k, x in enumerate(p.tracks) if x is t), None)
        if i is None:  # already gone (e.g. the list was reloaded while the dialog was open)
            return
        was_current = i == p.index
        self.playlist.remove_row(i)

        p.remove(i)  # may start the next track, which calls show_track via the signal
        if not p.tracks:
            self.cover_gen += 1  # drop any cover still loading
            self.art_path = None
            self.set_title("Cadence")
            self.set_tint(None)
            self.now_playing.set_cover(None)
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
        if not was_current:
            self.playlist.select_near(i)
        # Keep focus in the list so Del can be pressed again on the next track.
        self.playlist.focus_selected()

    # ---------- Now playing ----------
    def show_track(self, i):
        t = self.player.tracks[i]
        self.now_playing.show_track(t)
        self.set_title(f"{t.title} · Cadence")
        self.player.duration = t.length
        self.playlist.show_current(i)
        # Decoding art (and writing the MPRIS copy) can be slow on big files or slow
        # disks, so it happens on a worker. The previous cover stays up until the new
        # one is ready; MPRIS gets the track now and the art URL once it exists.
        self.cover_gen += 1
        self.art_path = None
        self.mp(
            "Metadata", "CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek"
        )
        self.cover_queue.put((self.cover_gen, t.path))

    def cover_worker(self):
        while True:
            gen, path = self.cover_queue.get()
            if gen != self.cover_gen or self.shut_down:  # superseded or quitting
                continue
            try:
                pix = load_cover(path)
                art = save_art(pix, path) if pix else None
                color = dominant_color(pix) if pix else None
                texture = cover_texture(pix) if pix else None
            except Exception:
                texture = art = color = None
            GLib.idle_add(self.cover_ready, gen, texture, art, color)

    def cover_ready(self, gen, texture, art_path, color):
        if gen != self.cover_gen or self.shut_down:
            return False
        self.art_path = art_path
        if art_path:
            self.mp("Metadata")
        self.now_playing.set_cover(texture)
        self.set_tint(color)
        return False

    def set_tint(self, color):
        """Tint the window background with `color` (r, g, b), or clear it."""
        self.window_tint.set_color(color)
        self.sidebar_tint.set_color(color)

    # ---------- MPRIS helpers ----------
    def mp(self, *props):
        if self.mpris:
            self.mpris.changed(*props)

    # ---------- Persistence ----------
    def load_state(self):
        """Restore shuffle/repeat now; the folder is opened by restore_session()."""
        self.saved = load_state()
        self.player.set_volume(1.0)
        self.player.set_shuffle(self.saved["shuffle"])
        self.player.set_repeat(self.saved["repeat"])

    def restore_session(self):
        folder = self.saved.get("folder")
        if folder and os.path.isdir(folder):
            self.open_folder(
                folder, track=self.saved["track"], index=self.saved["index"]
            )

    def save_state(self):
        p = self.player
        cur = p.current
        save_state(
            {
                "folder": self.folder,
                "track": cur.path if cur else None,
                "index": p.index or 0,
                "shuffle": p.shuffle,
                "repeat": p.repeat,
            }
        )

    def shutdown(self):
        if self.shut_down:
            return
        self.shut_down = True
        self.playlist.cancel_art()
        self.save_state()
        self.player.shutdown()
        shutil.rmtree(ART_CACHE_DIR, ignore_errors=True)

    def on_close(self, *_):
        """Window X button: same as Ctrl+W, hide and keep playing (Ctrl+Q quits)."""
        self.hide_window()
        return True
