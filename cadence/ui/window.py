"""Main window: layout, actions and playback glue."""

import os
import shutil
import threading
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk

from ..artwork import dominant_color, load_cover, load_thumb, save_art
from ..config import ART_PX, CACHE_DIR
from ..library import scan_folder
from ..mpris import Mpris
from ..player import Player
from ..state import load_state, save_state

CSS_PATH = Path(__file__).with_name("style.css")


def fmt(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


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
        self.player = Player()
        self.rows = []
        self.mpris = None
        self.art_path = None
        self.folder = None
        self.shut_down = False
        self.art_gen = 0
        self.ctx_track = None
        self.scan_gen = 0
        self.saved = {}
        self.seek_src = None
        self.seek_target = 0.0

        self.tint = Gtk.CssProvider()
        base = Gtk.CssProvider()
        base.load_from_path(str(CSS_PATH))
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(
            display, base, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        Gtk.StyleContext.add_provider_for_display(
            display, self.tint, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )

        self.build_ui()
        self.add_actions()
        self.player.connect("track-changed", self.on_track_changed)
        self.player.connect("state-changed", self.on_state_changed)
        self.player.connect("modes-changed", self.on_modes_changed)
        self.player.connect("error", lambda _p, text: self.toast(text))
        self.load_state()
        self.mpris = Mpris(self.player, self)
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
        self.shuffle_btn.connect(
            "toggled", lambda *_: self.player.set_shuffle(self.shuffle_btn.get_active())
        )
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
        prev.connect("clicked", lambda *_: self.player.go_prev())
        nxt.connect("clicked", lambda *_: self.player.go_next())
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
            "show-sidebar",
            self.sidebar_toggle,
            "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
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
        act("next", self.player.go_next, ["<Alt>Right"])
        act("prev", self.player.go_prev, ["<Alt>Left"])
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
        idx = self.player.index
        if idx is not None and 0 <= idx < len(self.rows):
            self.listbox.select_row(self.rows[idx])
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
        """Ctrl+Q: quit the app; CadenceApp.do_shutdown saves state and stops playback."""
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
                tracks = scan_folder(path)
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
        self.art_gen += 1  # cancels any artwork loader still running for the old folder
        while (row := self.listbox.get_row_at_index(0)) is not None:
            self.listbox.remove(row)
        self.rows = []
        if not tracks:
            self.empty.set_description("No audio files found in that folder.")
            self.stack.set_visible_child_name("empty")
            return False
        for i, t in enumerate(tracks):
            row = self.make_row(i, t)
            self.rows.append(row)
            self.listbox.append(row)
        self.load_row_art(list(zip(self.rows, [t.path for t in tracks])))
        self.folder_lbl.set_label(os.path.basename(folder.rstrip("/")) or folder)
        self.count_lbl.set_label(f"{len(tracks)} tracks")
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
        self.player.play_index(row.get_index())

    # ---------- Playback ----------
    def toggle_play(self):
        if not self.player.tracks:
            return self.choose_folder()
        self.player.toggle_play()

    def on_repeat(self, _b):
        self.player.set_repeat((self.player.repeat + 1) % 3)

    def on_seek(self, _s, _st, value):
        """Dragging fires this continuously; seek once the slider settles."""
        self.seek_target = value
        self.t_cur.set_label(fmt(value))
        if self.seek_src is not None:
            GLib.source_remove(self.seek_src)
        self.seek_src = GLib.timeout_add(150, self.apply_seek)
        return False

    def apply_seek(self):
        self.seek_src = None
        self.player.seek_to(self.seek_target)
        return False

    def on_track_changed(self, _player, i):
        self.show_track(i)

    def on_state_changed(self, *_):
        playing = self.player.playing
        self.play_btn.set_icon_name(
            "media-playback-pause-symbolic"
            if playing
            else "media-playback-start-symbolic"
        )
        if not self.player.started:
            self.scale.set_value(0)

    def on_modes_changed(self, *_):
        p = self.player
        self.shuffle_btn.set_active(p.shuffle)
        self.repeat_btn.set_icon_name(self.REPEAT_ICONS[p.repeat])
        self.repeat_btn.set_tooltip_text(
            ["Repeat: off", "Repeat: all", "Repeat: one"][p.repeat]
        )

    # ---------- Removing tracks ----------
    def selected_track(self):
        """The highlighted playlist row, falling back to the current track."""
        row = self.listbox.get_selected_row()
        if row is not None:
            return row._track
        return self.player.current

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
        p = self.player
        i = next((k for k, x in enumerate(p.tracks) if x is t), None)
        if i is None:  # already gone (e.g. the list was reloaded while the dialog was open)
            return
        was_current = i == p.index
        self.listbox.remove(self.rows.pop(i))
        for r in self.rows[i:]:
            r._num.set_label(str(r.get_index() + 1))

        p.remove(i)  # may start the next track, which calls show_track via the signal
        n = len(p.tracks)
        self.count_lbl.set_label(f"{n} tracks")
        if not n:
            self.art_path = None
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
        if not was_current:
            self.listbox.select_row(self.rows[min(i, n - 1)])
        # Keep focus in the list so Del can be pressed again on the next track.
        row = self.listbox.get_selected_row()
        if row is not None:
            row.grab_focus()

    # ---------- Now playing ----------
    def show_track(self, i):
        t = self.player.tracks[i]
        self.title_lbl.set_label(t.title)
        self.artist_lbl.set_label(t.artist or "Unknown artist")
        self.album_lbl.set_label(t.album)
        self.set_title(f"{t.title} · Cadence")
        self.player.duration = t.length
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
        self.art_path = save_art(pix, t.path) if pix else None
        self.mp(
            "Metadata", "CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek"
        )
        if pix:
            self.cover.set_paintable(Gdk.Texture.new_for_pixbuf(pix))
            self.cover_icon.set_visible(False)
            self.set_tint(*dominant_color(pix))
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
        p = self.player
        if p.started:
            if p.poll_duration():
                self.scale.set_range(0, p.duration)
            pos = p.query_position()
            if pos is not None and self.seek_src is None:  # not while the user drags
                self.scale.set_value(pos)
                self.t_cur.set_label(fmt(pos))
                self.t_rem.set_label("-" + fmt(max(0, p.duration - pos)))
        return True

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
        self.save_state()
        self.player.shutdown()
        shutil.rmtree(CACHE_DIR, ignore_errors=True)

    def on_close(self, *_):
        """Window X button: same as Ctrl+W, hide and keep playing (Ctrl+Q quits)."""
        self.hide_window()
        return True
