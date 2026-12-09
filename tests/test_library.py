from cadence.library import Track, natural, scan_folder


def test_natural_sort_numbers():
    names = ["10 b.mp3", "2 a.mp3", "1 c.mp3"]
    assert sorted(names, key=natural) == ["1 c.mp3", "2 a.mp3", "10 b.mp3"]


def test_natural_handles_superscript_digits():
    # "²".isdigit() is True but int("²") raises; must not crash.
    natural("²track")


def test_track_uri_non_utf8_name(tmp_path):
    import os

    p = os.fsdecode(os.fsencode(str(tmp_path)) + b"/bad\xff.mp3")
    assert Track(p).uri.startswith("file://")


def test_scan_folder_filters_and_orders(tmp_path):
    (tmp_path / "b.mp3").write_bytes(b"")
    (tmp_path / "a.flac").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "c.ogg").write_bytes(b"")
    names = [t.title for t in scan_folder(str(tmp_path))]
    assert names == ["a", "b", "c"]


def test_title_from_non_utf8_filename_is_valid_text(tmp_path):
    import os

    p = os.fsdecode(os.fsencode(str(tmp_path)) + b"/bad\xff.mp3")
    title = Track(p).title
    title.encode("utf-8")  # must not raise
    assert title.startswith("bad")
