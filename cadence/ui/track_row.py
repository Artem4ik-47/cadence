"""Playlist model item and the recycled row widget that displays it."""

from gi.repository import Gdk, GObject, Gtk, Pango

from .util import fmt


class TrackItem(GObject.Object):
    """A track in the playlist model. Row widgets watch its properties."""

    number = GObject.Property(type=int, default=0)  # 1-based position in the playlist
    playing = GObject.Property(type=bool, default=False)
    art = GObject.Property(type=Gdk.Texture)  # thumbnail, filled in lazily

    def __init__(self, track, number):
        super().__init__(number=number)
        self.track = track
        self.art_requested = False


class TrackRow(Gtk.Box):
    """Created once per visible row by the ListView factory and re-bound while scrolling."""

    def __init__(self):
        super().__init__(spacing=12, margin_top=4, margin_bottom=4)
        self.item = None
        self._notify_id = None
        self.on_context = None  # set by Playlist: callback(row, x, y) on right-click

        self._marker = Gtk.Stack(width_request=24, valign=Gtk.Align.CENTER)
        self._num = Gtk.Label(opacity=0.5)
        self._num.add_css_class("caption")
        icon = Gtk.Image(icon_name="media-playback-start-symbolic")
        icon.add_css_class("now-icon")
        self._marker.add_named(self._num, "num")
        self._marker.add_named(icon, "icon")
        self.append(self._marker)

        self._art = Gtk.Stack(
            width_request=44,
            height_request=44,
            valign=Gtk.Align.CENTER,
            overflow=Gtk.Overflow.HIDDEN,
        )
        self._art.add_css_class("row-art")
        self._art.add_named(
            Gtk.Image(icon_name="audio-x-generic-symbolic", opacity=0.4), "none"
        )
        self._pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self._art.add_named(self._pic, "pic")
        self.append(self._art)

        end = Pango.EllipsizeMode.END
        self._title = Gtk.Label(xalign=0, ellipsize=end)
        self._subtitle = Gtk.Label(xalign=0, ellipsize=end, opacity=0.6)
        self._subtitle.add_css_class("caption")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        text.set_hexpand(True)
        text.append(self._title)
        text.append(self._subtitle)
        self.append(text)

        self._dur = Gtk.Label(opacity=0.5, valign=Gtk.Align.CENTER)
        self._dur.add_css_class("time")
        self.append(self._dur)

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", self._on_pressed)
        self.add_controller(click)

    def bind(self, item):
        self.item = item
        t = item.track
        self._title.set_label(t.title)
        self._subtitle.set_label(" · ".join(x for x in (t.artist, t.album) if x))
        self._subtitle.set_visible(bool(self._subtitle.get_label()))
        self._dur.set_label(fmt(t.length) if t.length else "")
        self._refresh()
        self._notify_id = item.connect("notify", lambda *_: self._refresh())

    def unbind(self):
        if self.item is not None and self._notify_id is not None:
            self.item.disconnect(self._notify_id)
        self.item, self._notify_id = None, None

    def _refresh(self):
        item = self.item
        self._num.set_label(str(item.number))
        self._marker.set_visible_child_name("icon" if item.playing else "num")
        if item.art is not None:
            self._pic.set_paintable(item.art)
            self._art.set_visible_child_name("pic")
        else:
            self._pic.set_paintable(None)
            self._art.set_visible_child_name("none")

    def _on_pressed(self, gesture, _n, x, y):
        if self.on_context is not None and self.item is not None:
            self.on_context(self, x, y)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
