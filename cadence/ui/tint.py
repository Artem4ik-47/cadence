"""Cover-tinted background, drawn directly instead of through CSS.

Reloading a CSS provider restyles every widget on the display (about 10 ms here, a
dropped-frame hitch on a 165 Hz screen). Repainting a gradient is nearly free.
"""

import math

from gi.repository import Adw, Gdk, Graphene, Gsk, Gtk

START_ALPHA = 0.45
END_STOP = 0.78  # where the tint has fully faded out
ANGLE = math.radians(160)  # CSS-style: 0deg points up, 90deg right


class TintBin(Adw.Bin):
    """Paints a soft gradient of the cover colour behind its child."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.color = None  # (r, g, b) in 0..255, or None for no tint
        self.enabled = True

    def set_color(self, color):
        self.color = color
        self.queue_draw()

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.queue_draw()

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if self.color and self.enabled and w > 0 and h > 0:
            r, g, b = (c / 255 for c in self.color)
            # Same gradient line as CSS linear-gradient(160deg, ...): centred on the
            # box, long enough that the corners reach the end colours exactly.
            dx, dy = math.sin(ANGLE), -math.cos(ANGLE)
            half = (abs(w * dx) + abs(h * dy)) / 2
            cx, cy = w / 2, h / 2
            stops = []
            for offset, alpha in ((0.0, START_ALPHA), (END_STOP, 0.0), (1.0, 0.0)):
                stop = Gsk.ColorStop()
                stop.offset = offset
                stop.color = Gdk.RGBA(red=r, green=g, blue=b, alpha=alpha)
                stops.append(stop)
            snapshot.append_linear_gradient(
                Graphene.Rect().init(0, 0, w, h),
                Graphene.Point().init(cx - dx * half, cy - dy * half),
                Graphene.Point().init(cx + dx * half, cy + dy * half),
                stops,
            )
        Gtk.Widget.do_snapshot(self, snapshot)
