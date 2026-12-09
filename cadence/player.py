"""GStreamer playback engine. Owns the PlayQueue; the UI and MPRIS observe its signals."""

import sys

from gi.repository import GObject, Gst

from .queue import PlayQueue


class Player(GObject.Object):
    __gsignals__ = {
        "track-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "modes-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "seeked": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self):
        super().__init__()
        Gst.init(None)
        self.queue = PlayQueue()
        self.started = False
        self.playing = False
        self.duration = 0.0
        self.volume = 1.0
        self._errors = 0  # consecutive failed tracks, to stop skipping in a loop

        self.pb = Gst.ElementFactory.make("playbin3", "player")
        self.pb.set_property("video-sink", Gst.ElementFactory.make("fakesink", None))
        self.pb.connect("about-to-finish", self._on_about_to_finish)
        bus = self.pb.get_bus()
        bus.add_signal_watch()
        bus.connect("message::stream-start", self._on_stream_start)
        bus.connect("message::eos", self._on_eos)
        bus.connect("message::error", self._on_error)

    # ----- read-only views of the queue -----
    @property
    def tracks(self):
        return self.queue.tracks

    @property
    def index(self):
        return self.queue.index

    @property
    def current(self):
        q = self.queue
        return q.tracks[q.index] if q.index is not None and q.tracks else None

    @property
    def shuffle(self):
        return self.queue.shuffle

    @property
    def repeat(self):
        return self.queue.repeat

    # ----- loading / modes -----
    def load(self, tracks):
        self.pb.set_state(Gst.State.NULL)
        self.started = self.playing = False
        self._errors = 0
        self.queue.set_tracks(tracks)

    def select(self, i):
        """Make track `i` current without starting playback (restoring a session)."""
        self.queue.start(i, record=False)

    def set_shuffle(self, on):
        if on != self.queue.shuffle:
            self.queue.shuffle = on
            self.emit("modes-changed")

    def set_repeat(self, n):
        if n != self.queue.repeat:
            self.queue.repeat = n
            self.emit("modes-changed")

    def set_volume(self, v):
        self.volume = min(max(v, 0.0), 1.0)
        self.pb.set_property("volume", self.volume**3)

    # ----- transport -----
    def play_index(self, i, record=True):
        self.queue.start(i, record=record)
        self.pb.set_state(Gst.State.NULL)
        self.pb.set_property("uri", self.queue.tracks[i].uri)
        self.pb.set_state(Gst.State.PLAYING)
        self.started = self.playing = True
        self.emit("track-changed", i)
        self.emit("state-changed")

    def toggle_play(self):
        if not self.queue.tracks:
            return
        if not self.started:
            return self.play_index(self.queue.index or 0, record=False)
        self.playing = not self.playing
        self.pb.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
        self.emit("state-changed")

    def pause(self):
        if self.started and self.playing:
            self.toggle_play()

    def play(self):
        if not (self.started and self.playing):
            self.toggle_play()

    def stop(self):
        self.pb.set_state(Gst.State.NULL)
        self.started = self.playing = False
        self.emit("state-changed")

    def go_next(self):
        if not self.queue.tracks:
            return
        nxt = self.queue.next_index(honor_repeat_one=False)
        self.play_index(0 if nxt is None else nxt)

    def go_prev(self):
        if not self.queue.tracks:
            return
        if self.started and self.position() > 3:
            self.seek_to(0)
            return
        prev = self.queue.previous_index()
        if prev is not None:
            self.play_index(prev, record=False)

    def query_position(self):
        """Playback position in seconds, or None when the pipeline can't say."""
        if not self.started:
            return None
        ok, pos = self.pb.query_position(Gst.Format.TIME)
        return pos / Gst.SECOND if ok else None

    def position(self):
        return self.query_position() or 0.0

    def poll_duration(self):
        """Refresh `duration` from the pipeline; True if it changed noticeably."""
        ok, dur = self.pb.query_duration(Gst.Format.TIME)
        if ok and dur > 0 and abs(dur / Gst.SECOND - self.duration) > 0.5:
            self.duration = dur / Gst.SECOND
            return True
        return False

    def seek_to(self, sec):
        if not self.started:
            return
        self.pb.seek_simple(
            Gst.Format.TIME,
            Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
            int(max(0, sec) * Gst.SECOND),
        )
        self.emit("seeked", float(max(0, sec)))

    def shutdown(self):
        self.pb.set_state(Gst.State.NULL)

    # ----- removing a track -----
    def remove(self, i):
        """Remove track `i`. Returns the new current index, or None if the queue is empty.

        If the removed track was playing, playback moves on to the track after it.
        """
        q = self.queue
        was_playing = self.started and self.playing
        was_current = q.remove(i)
        n = len(q.tracks)
        if not n:
            self.stop()
            return None
        if was_current:
            nxt = i if i < n else 0
            if was_playing:
                self.play_index(nxt, record=False)
            else:
                self.stop()
                q.start(nxt, record=False)
                self.emit("track-changed", nxt)
        return q.index

    # ----- GStreamer callbacks -----
    def _on_about_to_finish(self, pb):
        # Streaming thread: touch only the (locked) queue and the pipeline, never widgets.
        nxt = self.queue.next_index()
        if nxt is not None:
            self.queue.set_pending(nxt)
            pb.set_property("uri", self.queue.tracks[nxt].uri)

    def _on_stream_start(self, *_):
        self._errors = 0
        q = self.queue
        if q.skip_pending:
            # The gapless next track was queued and then removed: skip past it.
            q.skip_pending = False
            nxt = q.next_index(honor_repeat_one=False)
            if nxt is None:
                self.stop()
            else:
                self.play_index(nxt)
            return
        idx = q.commit_pending()
        if idx is not None:
            self.emit("track-changed", idx)

    def _on_eos(self, *_):
        self.pb.set_state(Gst.State.NULL)
        self.started = self.playing = False
        self.emit("state-changed")

    def _on_error(self, _bus, msg):
        err, dbg = msg.parse_error()
        print("GStreamer error:", err.message, dbg, file=sys.stderr)
        q = self.queue
        name = "track"
        failed = q.pending if q.pending is not None else q.index
        if failed is not None and failed < len(q.tracks):
            name = q.tracks[failed].title
            q.index, q.pending = failed, None  # the failing track is the current one
        self.emit("error", f"Can’t play “{name}”: {err.message}")
        self._errors += 1
        nxt = q.next_index(honor_repeat_one=False)
        if nxt is None or self._errors >= len(q.tracks):
            self.stop()
        else:
            self.play_index(nxt)
