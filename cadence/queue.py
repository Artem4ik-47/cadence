"""Play order: current/pending track, history, repeat and shuffle. No GTK imports.

Mutators run on the main thread; `next_index` and `set_pending` are also called from
GStreamer's streaming thread (about-to-finish), so every method takes the lock.
"""

import random
import threading

REPEAT_OFF, REPEAT_ALL, REPEAT_ONE = 0, 1, 2
HISTORY_MAX = 200


class PlayQueue:
    def __init__(self):
        self._lock = threading.RLock()
        self.tracks = []
        self.index = None  # track that is playing (or selected)
        self.pending = None  # gapless next track already handed to GStreamer
        self.skip_pending = False  # queued next track was removed; skip on stream start
        self.history = []
        self.repeat = REPEAT_OFF
        self.shuffle = False
        self._played = set()  # shuffle: tracks already heard in this cycle

    # ----- loading -----
    def set_tracks(self, tracks):
        with self._lock:
            self.tracks = list(tracks)
            self.index = self.pending = None
            self.skip_pending = False
            self.history = []
            self._played = set()

    # ----- choosing the next track -----
    def next_index(self, honor_repeat_one=True):
        """Index that should follow the current/pending one, or None at the end."""
        with self._lock:
            n = len(self.tracks)
            if not n or self.index is None:
                return None
            cur = self.index if self.pending is None else self.pending
            if self.repeat == REPEAT_ONE and honor_repeat_one:
                return cur
            if self.shuffle:
                if n == 1:
                    return 0 if self.repeat == REPEAT_ALL else None
                fresh = [i for i in range(n) if i != cur and i not in self._played]
                if fresh:
                    return random.choice(fresh)
                if self.repeat == REPEAT_ALL:
                    return random.choice([i for i in range(n) if i != cur])
                return None
            if cur + 1 < n:
                return cur + 1
            return 0 if self.repeat == REPEAT_ALL else None

    def set_pending(self, i):
        with self._lock:
            self.pending = i

    # ----- moving -----
    def _push_history(self):
        if self.index is not None:
            self.history.append(self.index)
            del self.history[:-HISTORY_MAX]

    def start(self, i, record=True):
        """Make track `i` current right now (user action or auto-advance)."""
        with self._lock:
            if record:
                self._push_history()
            self._set_current(i)
            self.pending = None
            self.skip_pending = False

    def commit_pending(self):
        """The gapless pending track has started playing: it becomes current."""
        with self._lock:
            if self.pending is None:
                return None
            self._push_history()
            self._set_current(self.pending)
            self.pending = None
            return self.index

    def _set_current(self, i):
        if len(self._played) >= len(self.tracks):
            self._played = set()
        self._played.add(i)
        self.index = i

    def previous_index(self):
        """Pop the previous track from history (or step back), without moving."""
        with self._lock:
            while self.history:
                k = self.history.pop()
                if 0 <= k < len(self.tracks):
                    return k
            if self.index:
                return self.index - 1
            return None

    # ----- removing -----
    def remove(self, i):
        """Drop track `i` and fix every stored index. Returns True if it was current.

        When the current track is removed, `index` is left for the caller to reassign.
        """
        with self._lock:
            was_current = i == self.index
            del self.tracks[i]
            shift = lambda k: k - 1 if k > i else k  # noqa: E731
            self.history = [shift(k) for k in self.history if k != i]
            self._played = {shift(k) for k in self._played if k != i}
            if self.pending == i:
                self.pending, self.skip_pending = None, True
            elif self.pending is not None:
                self.pending = shift(self.pending)
            if not self.tracks:
                self.index = self.pending = None
            elif not was_current and self.index is not None:
                self.index = shift(self.index)
            return was_current
