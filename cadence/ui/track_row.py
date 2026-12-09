"""One row of the playlist."""

from gi.repository import Adw, GLib, Gdk, Gtk

from .util import fmt


class TrackRow(Adw.ActionRow):
    def __init__(self, number, track):
        super().__init__(
            title=GLib.markup_escape_text(track.title),
            subtitle=GLib.markup_escape_text(
                " · ".join(x for x in (track.artist, track.album) if x)
            ),
            activatable=True,
        )
        self.track = track
        self.set_title_lines(1)
        self.set_subtitle_lines(1)

        self._marker = Gtk.Stack(width_request=24)
        self._num = Gtk.Label(label=str(number), opacity=0.5)
        self._num.add_css_class("caption")
        icon = Gtk.Image(icon_name="media-playback-start-symbolic")
        icon.add_css_class("now-icon")
        self._marker.add_named(self._num, "num")
        self._marker.add_named(icon, "icon")
        self.add_prefix(self._marker)

        self._art = Gtk.Stack(
            width_request=44,
            height_request=44,
            valign=Gtk.Align.CENTER,
            margin_top=6,
            margin_bottom=6,
            overflow=Gtk.Overflow.HIDDEN,
        )
        self._art.add_css_class("row-art")
        self._art.add_named(
            Gtk.Image(icon_name="audio-x-generic-symbolic", opacity=0.4), "none"
        )
        self._pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self._art.add_named(self._pic, "pic")
        self.add_prefix(self._art)

        dur = Gtk.Label(label=fmt(track.length) if track.length else "", opacity=0.5)
        dur.add_css_class("time")
        self.add_suffix(dur)

    def set_number(self, n):
        self._num.set_label(str(n))

    def set_playing(self, playing):
        self._marker.set_visible_child_name("icon" if playing else "num")

    def set_art(self, pixbuf):
        self._pic.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        self._art.set_visible_child_name("pic")
