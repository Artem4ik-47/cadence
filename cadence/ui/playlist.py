"""The playlist sidebar: folder heading, filter box and a virtualized track list."""

import os
import queue
import threading

from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango

from ..artwork import load_thumb, texture_from_pixbuf
from ..config import ART_PX
from .track_row import TrackItem, TrackRow


SCROLL_MS = 300  # nominal duration of the follow-the-current-track scroll


class Playlist(Gtk.Box):
    __gsignals__ = {
        "activated": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.items = []  # every TrackItem, in playlist order
        self.current = None  # item marked as now playing
        self.ctx_track = None  # track under the last right-click
        self.scroll_tick = None  # id of the running smooth-scroll tick callback
        self.art_gen = 0  # bumped to invalidate queued thumbnail work
        self.art_queue = queue.LifoQueue()  # newest (= visible) rows are served first
        threading.Thread(target=self.art_worker, daemon=True).start()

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
        self.search.connect("search-changed", lambda *_: self.refilter())
        self.search.connect("stop-search", lambda *_: self.close_search())
        # Hidden until Ctrl+F; Esc hides it again.
        self.search_rev = Gtk.Revealer(
            child=self.search,
            reveal_child=False,
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
        )

        # store -> filter -> selection -> list view
        self.store = Gio.ListStore(item_type=TrackItem)
        self.filter = Gtk.CustomFilter.new(self.match)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.selection = Gtk.SingleSelection(
            model=self.filtered, autoselect=False, can_unselect=True
        )
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.on_setup)
        factory.connect("bind", self.on_bind)
        factory.connect("unbind", lambda _f, li: li.get_child().unbind())
        self.listview = Gtk.ListView(
            model=self.selection, factory=factory, single_click_activate=True
        )
        self.listview.add_css_class("navigation-sidebar")
        self.listview.connect("activate", self.on_activate)

        # Right-click menu (the actions live on the window). One popover that stays
        # parented to the list view: its "win.*" actions are looked up through its
        # parent chain when an item is clicked, which happens after it has closed, so
        # it must never be detached on close.
        menu = Gio.Menu()
        sec = Gio.Menu()
        sec.append("Move to Trash", "win.ctx-trash")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Delete Permanently…", "win.ctx-delete")
        menu.append_section(None, sec)
        self.ctx_popover = Gtk.PopoverMenu.new_from_model(menu)
        self.ctx_popover.set_has_arrow(False)
        self.ctx_popover.set_halign(Gtk.Align.START)
        self.ctx_popover.set_parent(self.listview)
        self.listview.connect("destroy", lambda *_: self.ctx_popover.unparent())

        self.scroller = Gtk.ScrolledWindow(
            vexpand=True, child=self.listview, hscrollbar_policy=Gtk.PolicyType.NEVER
        )
        # A manual scroll cancels the automatic one instead of fighting it.
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", lambda *_: self.stop_scroll() or False)
        self.scroller.add_controller(wheel)
        for w in (self.folder_lbl, self.count_lbl, self.search_rev, self.scroller):
            self.append(w)

    # ----- factory -----
    def on_setup(self, _f, list_item):
        row = TrackRow()
        row.on_context = self.on_context
        list_item.set_child(row)

    def on_bind(self, _f, list_item):
        item = list_item.get_item()
        list_item.get_child().bind(item)
        self.request_art(item)

    def on_activate(self, _lv, position):
        item = self.filtered.get_item(position)
        if item is not None:
            self.emit("activated", item.number - 1)

    # ----- contents -----
    def set_tracks(self, folder, tracks):
        """Replace the list with `tracks`."""
        self.cancel_art()
        self.current = None
        self.items = [TrackItem(t, i + 1) for i, t in enumerate(tracks)]
        self.store.splice(0, self.store.get_n_items(), self.items)
        if tracks:
            self.folder_lbl.set_label(os.path.basename(folder.rstrip("/")) or folder)
            self.count_lbl.set_label(f"{len(tracks)} tracks")

    def remove_row(self, i):
        item = self.items.pop(i)
        if self.current is item:
            self.current = None
        # Remove by the item's real store index; the filter doesn't matter here.
        self.store.remove(i)
        for k in range(i, len(self.items)):
            self.items[k].number = k + 1
        self.count_lbl.set_label(f"{len(self.items)} tracks")

    # ----- selection -----
    def position(self, item):
        """Index of `item` in the filtered model, or None if it's filtered out."""
        if not self.search.get_text().strip():
            return item.number - 1
        for p in range(self.filtered.get_n_items()):
            if self.filtered.get_item(p) is item:
                return p
        return None

    def show_current(self, i):
        """Mark track `i` as now playing, select it and scroll it into view."""
        if self.current is not None:
            self.current.playing = False
        self.current = self.items[i]
        self.current.playing = True
        self.select_item(self.current, scroll=True)

    def select_item(self, item, scroll=False):
        pos = self.position(item)
        if pos is None:
            return
        self.selection.set_selected(pos)
        if scroll:
            GLib.idle_add(self.scroll_to, pos)

    def scroll_to(self, pos):
        """Bring filtered row `pos` into view, centred, with a smooth animation.

        Rows are all the same height, so the target offset can be computed without
        the row being realized. Long jumps (new folder, big filter changes) and an
        unlaid-out list fall back to GTK's instant scroll.
        """
        n = self.filtered.get_n_items()
        if pos >= n:
            return False
        adj = self.scroller.get_vadjustment()
        page, upper, cur = adj.get_page_size(), adj.get_upper(), adj.get_value()
        if self.get_mapped() and page > 0 and upper > page:
            row_h = upper / n
            target = min(max(pos * row_h - (page - row_h) / 2, 0), upper - page)
            if abs(target - cur) <= 3 * page:
                self.animate_scroll(adj, cur, target)
                return False
        self.stop_scroll()
        self.listview.scroll_to(pos, Gtk.ListScrollFlags.NONE, None)
        return False

    def animate_scroll(self, adj, start, end):
        """Ease the scroll offset from `start` to `end`, one whole pixel step at a time.

        A plain ease-out ends with many frames that move less than a pixel. Nothing
        changes on screen, so the compositor gets no new frame and the frame clock
        falls back to a slow timeout: the scroll seems to freeze, then lurches the
        last pixel. So positions are whole pixels and every frame advances at least
        one, which ends the motion at a steady pace instead.
        """
        self.stop_scroll()
        start, end = round(start), round(end)
        if start == end:
            return
        if not Gtk.Settings.get_default().get_property("gtk-enable-animations"):
            adj.set_value(end)
            return
        sign = 1 if end > start else -1
        state = {"pos": start, "t0": None}

        def tick(_widget, clock):
            now = clock.get_frame_time() / 1000  # ms
            if state["t0"] is None:
                state["t0"] = now
            t = min((now - state["t0"]) / SCROLL_MS, 1.0)
            eased = start + (end - start) * (1 - (1 - t) ** 3)  # ease-out cubic
            pos = state["pos"]
            # Follow the curve, but always move forward by at least one pixel.
            nxt = pos + sign * max(1, (round(eased) - pos) * sign)
            if (nxt - end) * sign >= 0:  # arrived (never overshoot)
                nxt = end
            state["pos"] = nxt
            adj.set_value(nxt)
            if nxt == end:
                self.scroll_tick = None
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self.scroll_tick = self.scroller.add_tick_callback(tick)

    def stop_scroll(self):
        if self.scroll_tick is not None:
            self.scroller.remove_tick_callback(self.scroll_tick)
            self.scroll_tick = None

    def select_near(self, i):
        """Select track `i`, or the last one if the list got shorter."""
        if self.items:
            self.select_item(self.items[min(i, len(self.items) - 1)])

    def reselect(self, i):
        """The highlighted row always means "now playing"; drop any other selection."""
        if i is not None and 0 <= i < len(self.items):
            self.select_item(self.items[i])
        else:
            self.selection.unselect_all()

    def selected_track(self):
        item = self.selection.get_selected_item()
        return item.track if item is not None else None

    def focus_selected(self):
        self.listview.grab_focus()

    # ----- filter -----
    def match(self, item):
        q = self.search.get_text().lower().strip()
        if not q:
            return True
        t = item.track
        return q in f"{t.title} {t.artist} {t.album}".lower()

    def refilter(self):
        self.filter.changed(Gtk.FilterChange.DIFFERENT)

    def open_search(self):
        self.search_rev.set_reveal_child(True)
        self.search.grab_focus()

    def search_open(self):
        return self.search_rev.get_reveal_child()

    def close_search(self):
        """Hide the filter box, clear its filter and drop keyboard focus."""
        self.search_rev.set_reveal_child(False)
        self.search.set_text("")
        self.refilter()
        if self.current is not None:  # the filter may have dropped the selection
            self.select_item(self.current, scroll=True)
        root = self.get_root()
        if root is not None:
            root.set_focus(None)

    # ----- context menu -----
    def on_context(self, row, x, y):
        self.ctx_track = row.item.track
        ok, pt = row.compute_point(self.listview, Graphene.Point().init(x, y))
        if not ok:
            return
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(pt.x), int(pt.y), 1, 1
        self.ctx_popover.set_pointing_to(rect)
        self.ctx_popover.popup()

    # ----- thumbnails (loaded lazily, as rows are bound) -----
    def cancel_art(self):
        self.art_gen += 1

    def request_art(self, item):
        if item.art is None and not item.art_requested:
            item.art_requested = True
            self.art_queue.put((self.art_gen, item))

    def art_worker(self):
        cache, cache_gen = {}, 0
        while True:
            gen, item = self.art_queue.get()
            if gen != self.art_gen:
                continue
            if gen != cache_gen:
                cache, cache_gen = {}, gen
            try:
                pix = load_thumb(item.track.path, ART_PX, cache)
            except Exception:
                pix = None
            if pix:
                GLib.idle_add(self.set_art, item, pix, gen)

    def set_art(self, item, pix, gen):
        if gen == self.art_gen:
            item.art = texture_from_pixbuf(pix)
        return False
