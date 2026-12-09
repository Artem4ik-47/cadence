import json

from cadence.state import DEFAULTS, load_state, sanitize, save_state


def test_sanitize_rejects_bad_types():
    s = sanitize({"folder": 5, "index": None, "shuffle": "yes", "repeat": "x"})
    assert s == DEFAULTS


def test_sanitize_rejects_non_dict_and_out_of_range():
    assert sanitize([1, 2]) == DEFAULTS
    assert sanitize({"repeat": 9, "index": -1}) == DEFAULTS


def test_roundtrip(tmp_path):
    p = str(tmp_path / "sub" / "state.json")
    st = {"folder": "/m", "track": "/m/a.mp3", "index": 3, "shuffle": True, "repeat": 2}
    save_state(st, p)
    assert load_state(p) == st


def test_corrupt_file_gives_defaults(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{not json")
    assert load_state(str(p)) == DEFAULTS
    p.write_text(json.dumps({"repeat": "x"}))
    assert load_state(str(p)) == DEFAULTS


def test_track_must_be_string():
    assert sanitize({"track": 5})["track"] is None
