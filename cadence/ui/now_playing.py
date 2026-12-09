"""The player pane: cover, title, seek bar and transport controls."""

from gi.repository import GLib, GObject, Gtk, Pango

from ..artwork import blank_cover_texture

from .util import fmt

REPEAT_ICONS = [
    "media-playlist-consecutive-symbolic",
    "media-playlist-repeat-symbolic",
    "media-playlist-repeat-song-symbolic",
]
REPEAT_TIPS = ["Repeat: off", "Repeat: all", "Repeat: one"]


class NowPlaying(Gtk.Box):
    __gsignals__ = {
        # Play/Pause pressed; the window decides what that means with an empty playlist.
        "toggle-requested": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, player):
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            margin_start=32,
            margin_end=32,
            margin_bottom=24,
        )
        self.player = player
        self.seek_src = None
        self.seek_target = 0.0
        self.tick_src = None  # position timer; only runs while it's needed
        self.set_size_request(360, -1)

        self.blank = blank_cover_texture()  # same size as a real cover
        self.cover = Gtk.Picture(
            content_fit=Gtk.ContentFit.COVER, can_shrink=True, paintable=self.blank
        )
        self.cover.set_size_request(320, 320)
        self.cover_icon = Gtk.Image(
            icon_name="audio-x-generic-symbolic", pixel_size=96, opacity=0.35
        )
        overlay = Gtk.Overlay(
            child=self.cover, overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER
        )
        overlay.add_overlay(self.cover_icon)
        overlay.add_css_class("cover-frame")

        end = Pango.EllipsizeMode.END
        self.title_lbl = Gtk.Label(
            label="Nothing playing", ellipsize=end, max_width_chars=28
        )
        self.title_lbl.add_css_class("track-title")
        self.artist_lbl = Gtk.Label(ellipsize=end, max_width_chars=40)
        self.artist_lbl.add_css_class("title-4")
        self.album_lbl = Gtk.Label(ellipsize=end, max_width_chars=40, opacity=0.6)

        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.scale.set_draw_value(False)
        self.scale.add_css_class("seek")
        self.scale.set_hexpand(True)
        self.scale.connect("change-value", self.on_seek)
        self.t_cur = Gtk.Label(label="0:00", xalign=0)
        self.t_rem = Gtk.Label(label="0:00", xalign=1)
        for lbl in (self.t_cur, self.t_rem):
            lbl.add_css_class("time")
        times = Gtk.Box(homogeneous=True)
        times.append(self.t_cur)
        times.append(self.t_rem)

        self.shuffle_btn = Gtk.ToggleButton(
            icon_name="media-playlist-shuffle-symbolic", tooltip_text="Shuffle"
        )
        self.shuffle_btn.add_css_class("flat")
        self.shuffle_btn.add_css_class("circular")
        self.shuffle_btn.connect(
            "toggled", lambda *_: player.set_shuffle(self.shuffle_btn.get_active())
        )
        prev = Gtk.Button(
            icon_name="media-skip-backward-symbolic", tooltip_text="Previous"
        )
        nxt = Gtk.Button(icon_name="media-skip-forward-symbolic", tooltip_text="Next")
        self.play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Play / Pause (Space)",
        )
        self.repeat_btn = Gtk.Button(icon_name=REPEAT_ICONS[0], tooltip_text="Repeat")
        for b in (prev, nxt, self.repeat_btn):
            b.add_css_class("flat")
            b.add_css_class("circular")
        self.play_btn.add_css_class("circular")
        self.play_btn.add_css_class("suggested-action")
        self.play_btn.add_css_class("play-btn")
        prev.connect("clicked", lambda *_: player.go_prev())
        nxt.connect("clicked", lambda *_: player.go_next())
        self.play_btn.connect("clicked", lambda *_: self.emit("toggle-requested"))
        self.repeat_btn.connect(
            "clicked", lambda *_: player.set_repeat((player.repeat + 1) % 3)
        )

        controls = Gtk.Box(spacing=14, halign=Gtk.Align.CENTER)
        for w in (self.shuffle_btn, prev, self.play_btn, nxt, self.repeat_btn):
            w.set_valign(Gtk.Align.CENTER)
            controls.append(w)

        self.append(overlay)
        for w, mt in ((self.title_lbl, 26), (self.artist_lbl, 0), (self.album_lbl, 0)):
            w.set_margin_top(mt)
            self.append(w)
        self.scale.set_margin_top(22)
        self.append(self.scale)
        self.append(times)
        controls.set_margin_top(10)
        self.append(controls)

        player.connect("state-changed", self.on_state_changed)
        player.connect("modes-changed", self.on_modes_changed)
        player.connect("seeked", lambda *_: GLib.timeout_add(100, self.tick_once))
        self.connect("map", lambda *_: self.update_ticker())
        self.connect("unmap", lambda *_: self.update_ticker())

    # ----- showing a track -----
    def show_track(self, t):
        self.title_lbl.set_label(t.title)
        self.artist_lbl.set_label(t.artist or "Unknown artist")
        self.album_lbl.set_label(t.album)
        self.scale.set_range(0, max(t.length, 1))
        self.scale.set_value(0)
        self.t_cur.set_label("0:00")
        self.t_rem.set_label(fmt(t.length))

    def set_cover(self, texture):
        """Show a cover texture (see artwork.cover_texture), or the placeholder for None."""
        self.cover.set_paintable(texture or self.blank)
        self.cover_icon.set_visible(texture is None)

    # ----- player signals -----
    def on_state_changed(self, *_):
        self.play_btn.set_icon_name(
            "media-playback-pause-symbolic"
            if self.player.playing
            else "media-playback-start-symbolic"
        )
        if not self.player.started:
            self.scale.set_value(0)
        self.update_ticker()

    def on_modes_changed(self, *_):
        p = self.player
        self.shuffle_btn.set_active(p.shuffle)
        self.repeat_btn.set_icon_name(REPEAT_ICONS[p.repeat])
        self.repeat_btn.set_tooltip_text(REPEAT_TIPS[p.repeat])

    # ----- seeking and position -----
    def on_seek(self, _s, _st, value):
        """Dragging fires this continuously; seek once the slider settles."""
        self.seek_target = value
        self.t_cur.set_label(fmt(value))
        self.t_rem.set_label("-" + fmt(max(0, self.player.duration - value)))
        if self.seek_src is not None:
            GLib.source_remove(self.seek_src)
        self.seek_src = GLib.timeout_add(150, self.apply_seek)
        return False

    def apply_seek(self):
        self.seek_src = None
        self.player.seek_to(self.seek_target)
        return False

    def update_ticker(self):
        """Poll the position only while playing and visible (not paused/hidden)."""
        want = self.player.playing and self.get_mapped()
        if want and self.tick_src is None:
            self.tick()  # catch up immediately, e.g. after the window is shown again
            self.tick_src = GLib.timeout_add(400, self.tick)
        elif not want and self.tick_src is not None:
            GLib.source_remove(self.tick_src)
            self.tick_src = None

    def tick_once(self):
        self.tick()
        return False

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
