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
    """Exposes the player on the session bus so Noctalia, playerctl, media keys etc. can control it.

    Talks to a `Player` for state and transport. `host` supplies what only the app
    knows: `present()`, `quit_app()` and the `art_path` of the current cover.
    """

    ROOT = "org.mpris.MediaPlayer2"
    PLAYER = "org.mpris.MediaPlayer2.Player"
    PATH = "/org/mpris/MediaPlayer2"

    def __init__(self, player, host):
        self.player = player
        self.host = host
        self.conn = None
        self.node = Gio.DBusNodeInfo.new_for_xml(MPRIS_XML)
        player.connect("seeked", lambda _p, sec: self.seeked(sec))
        player.connect("modes-changed", lambda *_: self.changed("LoopStatus", "Shuffle"))
        player.connect("state-changed", lambda *_: self.changed("PlaybackStatus"))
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
        # register_object is deprecated since GLib 2.84; PyGObject turns plain
        # callables into the GClosures that the replacement expects.
        register = getattr(
            conn, "register_object_with_closures2", None
        ) or conn.register_object
        for iface in self.node.interfaces:
            register(self.PATH, iface, self.on_call, self.on_get, self.on_set)

    def metadata(self):
        p = self.player
        t = p.current
        if t is None:
            return {}
        m = {
            "mpris:trackid": V("o", f"/org/cadence/track/{t.uid}"),
            "mpris:length": V("x", int((p.duration or t.length) * 1e6)),
            "xesam:title": V("s", t.title),
            "xesam:album": V("s", t.album),
            "xesam:artist": V("as", [t.artist] if t.artist else []),
            "xesam:url": V("s", t.uri),
        }
        if self.host.art_path:
            m["mpris:artUrl"] = V("s", GLib.filename_to_uri(self.host.art_path, None))
        return m

    def props(self, iface):
        p = self.player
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
        has = bool(p.tracks)
        status = "Stopped" if not p.started else ("Playing" if p.playing else "Paused")
        return {
            "PlaybackStatus": V("s", status),
            "LoopStatus": V("s", ["None", "Playlist", "Track"][p.repeat]),
            "Rate": V("d", 1.0),
            "MinimumRate": V("d", 1.0),
            "MaximumRate": V("d", 1.0),
            "Shuffle": V("b", p.shuffle),
            "Metadata": V("a{sv}", self.metadata()),
            "Volume": V("d", p.volume),
            "Position": V("x", int(p.position() * 1e6)),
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
        p, v = self.player, value.unpack()
        if iface != self.PLAYER:
            return False
        if prop == "LoopStatus":
            p.set_repeat({"None": 0, "Playlist": 1, "Track": 2}.get(v, 0))
        elif prop == "Shuffle":
            p.set_shuffle(v)
        elif prop == "Volume":
            p.set_volume(v)
            self.changed("Volume")
        else:
            return False
        return True

    def on_call(self, _c, _sender, _path, iface, method, params, invocation):
        p, args = self.player, params.unpack()
        if iface == self.ROOT:
            if method == "Raise":
                self.host.present()
            elif method == "Quit":
                self.host.quit_app()
        elif method == "Next":
            p.go_next()
        elif method == "Previous":
            p.go_prev()
        elif method == "Play":
            p.play()
        elif method == "Pause":
            p.pause()
        elif method == "PlayPause":
            p.toggle_play()
        elif method == "Stop":
            p.stop()
        elif method == "Seek":
            target = p.position() + args[0] / 1e6
            if p.duration and target > p.duration:
                p.go_next()  # the spec: seeking past the end skips to the next track
            else:
                p.seek_to(target)
        elif method == "SetPosition":
            t = p.current
            if t is not None and args[0] == f"/org/cadence/track/{t.uid}":
                p.seek_to(args[1] / 1e6)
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
