"""The playlist sidebar: folder heading, filter box and track list."""

import os
import threading

from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango

from ..artwork import load_thumb
from ..config import ART_PX
from .track_row import TrackRow


class Playlist(Gtk.Box):
    __gsignals__ = {
        "activated": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.rows = []
        self.art_gen = 0  # bumped to cancel a running thumbnail loader
        self.ctx_track = None  # track under the last right-click

        self.folder_lbl = Gtk.Label(
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
            margin_start=14,
            margin_end=14,
            margin_top=12,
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
        self.listbox.connect(
            "row-activated", lambda _lb, row: self.emit("activated", row.get_index())
        )

        # Right-click menu (actions live on the window)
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
        click.connect("pressed", self.on_right_click)
        self.listbox.add_controller(click)
        self.scroller = Gtk.ScrolledWindow(
            vexpand=True, child=self.listbox, hscrollbar_policy=Gtk.PolicyType.NEVER
        )
        for w in (self.folder_lbl, self.count_lbl, self.search_rev, self.scroller):
            self.append(w)

    # ----- contents -----
    def set_tracks(self, folder, tracks):
        """Replace the list with `tracks` and start loading thumbnails."""
        self.cancel_art()
        while (row := self.listbox.get_row_at_index(0)) is not None:
            self.listbox.remove(row)
        self.rows = []
        for i, t in enumerate(tracks):
            row = TrackRow(i + 1, t)
            self.rows.append(row)
            self.listbox.append(row)
        if tracks:
            self.folder_lbl.set_label(os.path.basename(folder.rstrip("/")) or folder)
            self.count_lbl.set_label(f"{len(tracks)} tracks")
            self.load_art(list(zip(self.rows, [t.path for t in tracks])))

    def remove_row(self, i):
        self.listbox.remove(self.rows.pop(i))
        for r in self.rows[i:]:
            r.set_number(r.get_index() + 1)
        self.count_lbl.set_label(f"{len(self.rows)} tracks")

    # ----- selection -----
    def show_current(self, i):
        """Mark row `i` as now playing, select it and scroll it into view."""
        for j, r in enumerate(self.rows):
            r.set_playing(j == i)
        row = self.rows[i]
        self.listbox.select_row(row)
        GLib.idle_add(self.scroll_to, row)

    def select_near(self, i):
        """Select row `i`, or the last row if the list got shorter."""
        if self.rows:
            self.listbox.select_row(self.rows[min(i, len(self.rows) - 1)])

    def reselect(self, i):
        """The highlighted row always means "now playing"; drop any other selection."""
        if i is not None and 0 <= i < len(self.rows):
            self.listbox.select_row(self.rows[i])
        else:
            self.listbox.unselect_all()

    def selected_track(self):
        row = self.listbox.get_selected_row()
        return row.track if row is not None else None

    def focus_selected(self):
        row = self.listbox.get_selected_row()
        if row is not None:
            row.grab_focus()

    def scroll_to(self, row):
        ok, pt = row.compute_point(self.listbox, Graphene.Point.zero())
        if ok:
            adj = self.scroller.get_vadjustment()
            adj.set_value(pt.y - (adj.get_page_size() - row.get_height()) / 2)
        return False

    # ----- filter -----
    def filter_row(self, row):
        q = self.search.get_text().lower().strip()
        if not q:
            return True
        t = row.track
        return q in f"{t.title} {t.artist} {t.album}".lower()

    def open_search(self):
        self.search_rev.set_reveal_child(True)
        self.search.grab_focus()

    def search_open(self):
        return self.search_rev.get_reveal_child()

    def close_search(self):
        """Hide the filter box, clear its filter and drop keyboard focus."""
        self.search_rev.set_reveal_child(False)
        self.search.set_text("")
        self.listbox.invalidate_filter()
        root = self.get_root()
        if root is not None:
            root.set_focus(None)

    # ----- context menu -----
    def on_right_click(self, gesture, _n, x, y):
        row = self.listbox.get_row_at_y(int(y))
        if row is None:
            return
        self.ctx_track = row.track
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.ctx_popover.set_pointing_to(rect)
        self.ctx_popover.popup()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    # ----- thumbnails -----
    def cancel_art(self):
        self.art_gen += 1

    def load_art(self, items):
        """Load a thumbnail for every row in the background."""
        gen = self.art_gen

        def work():
            cache = {}
            for row, path in items:
                if gen != self.art_gen:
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
            row.set_art(pix)
        return False
