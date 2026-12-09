from cadence.queue import REPEAT_ALL, REPEAT_OFF, REPEAT_ONE, PlayQueue


def make(n=4, **kw):
    q = PlayQueue()
    q.set_tracks([object() for _ in range(n)])
    for k, v in kw.items():
        setattr(q, k, v)
    return q


def test_sequential_and_end():
    q = make(3)
    q.start(0)
    assert q.next_index() == 1
    q.start(2)
    assert q.next_index() is None


def test_repeat_all_wraps_and_repeat_one_stays():
    q = make(3, repeat=REPEAT_ALL)
    q.start(2)
    assert q.next_index() == 0
    q.repeat = REPEAT_ONE
    assert q.next_index() == 2
    q.start(1)
    assert q.next_index(honor_repeat_one=False) == 2


def test_next_uses_pending_as_reference():
    q = make(4)
    q.start(0)
    q.set_pending(1)
    assert q.next_index() == 2


def test_commit_pending_records_history():
    q = make(3)
    q.start(0)
    q.set_pending(1)
    assert q.commit_pending() == 1
    assert q.index == 1 and q.pending is None
    assert q.previous_index() == 0


def test_previous_falls_back_to_step_back():
    q = make(3)
    q.start(2, record=False)
    assert q.previous_index() == 1
    q.start(0, record=False)
    assert q.previous_index() is None


def test_shuffle_visits_everything_once_then_ends():
    q = make(6, shuffle=True)
    q.start(0)
    seen = [0]
    while (nxt := q.next_index()) is not None:
        q.start(nxt)
        seen.append(nxt)
        assert len(seen) <= 6
    assert sorted(seen) == list(range(6))


def test_shuffle_repeat_all_keeps_going_without_immediate_repeat():
    q = make(3, shuffle=True, repeat=REPEAT_ALL)
    q.start(0)
    cur = 0
    for _ in range(30):
        nxt = q.next_index()
        assert nxt is not None and nxt != cur
        q.start(nxt)
        cur = nxt


def test_shuffle_single_track():
    q = make(1, shuffle=True)
    q.start(0)
    assert q.next_index() is None
    q.repeat = REPEAT_ALL
    assert q.next_index() == 0


def test_remove_before_current_shifts_indices():
    q = make(5)
    q.start(1)
    q.start(3)  # history [1]
    assert q.remove(0) is False
    assert q.index == 2 and q.history == [0]


def test_remove_history_entry_drops_it():
    q = make(4)
    q.start(1)
    q.start(2)
    q.remove(1)
    assert q.history == [] and q.index == 1


def test_remove_pending_sets_skip():
    q = make(4)
    q.start(0)
    q.set_pending(1)
    q.remove(1)
    assert q.pending is None and q.skip_pending is True


def test_remove_before_pending_shifts_it():
    q = make(4)
    q.start(2)
    q.set_pending(3)
    q.remove(0)
    assert q.index == 1 and q.pending == 2


def test_remove_last_track_clears_state():
    q = make(1)
    q.start(0)
    assert q.remove(0) is True
    assert q.index is None and q.tracks == []


def test_history_is_bounded():
    q = make(2)
    for k in range(500):
        q.start(k % 2)
    assert len(q.history) <= 200


def test_repeat_off_constant():
    assert REPEAT_OFF == 0
