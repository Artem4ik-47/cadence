"""MPRIS2 D-Bus interface so shells, playerctl and media keys can control the player."""

from gi.repository import Gio, GLib

from .config import APP_ID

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
