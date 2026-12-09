import os

import pytest

import cadence.library as lib
from cadence.library import Track, scan_folder
from cadence.tagcache import SCHEMA_VERSION, TagCache


@pytest.fixture
def parsed(monkeypatch):
    """Replace the real tag parser with a counting fake."""
    calls = []

    def fake(path):
        calls.append(os.path.basename(path))
        t = Track(path)
        t.artist, t.album, t.length = "Artist", "Album", 12.5
        t.number = int("".join(c for c in os.path.basename(path) if c.isdigit()) or 0)
        return t

    monkeypatch.setattr(lib, "read_track", fake)
    return calls


@pytest.fixture
def music(tmp_path):
    d = tmp_path / "music"
    (d / "sub").mkdir(parents=True)
    for name in ("1.mp3", "2.flac", "sub/3.ogg"):
        (d / name).write_bytes(b"x" * 10)
    return d


def test_second_scan_reads_nothing(tmp_path, music, parsed):
    cache = TagCache(str(tmp_path / "c" / "tags.sqlite"))
    first = scan_folder(str(music), cache)
    assert sorted(parsed) == ["1.mp3", "2.flac", "3.ogg"]
    parsed.clear()
    second = scan_folder(str(music), cache)
    assert parsed == []
    assert [(t.path, t.artist, t.album, t.length, t.number, t.disc) for t in second] == [
        (t.path, t.artist, t.album, t.length, t.number, t.disc) for t in first
    ]


def test_changed_file_is_reparsed(tmp_path, music, parsed):
    cache = TagCache(str(tmp_path / "tags.sqlite"))
    scan_folder(str(music), cache)
    parsed.clear()
    (music / "2.flac").write_bytes(b"y" * 25)  # new size
    scan_folder(str(music), cache)
    assert parsed == ["2.flac"]


def test_same_size_new_mtime_is_reparsed(tmp_path, music, parsed):
    cache = TagCache(str(tmp_path / "tags.sqlite"))
    scan_folder(str(music), cache)
    parsed.clear()
    p = music / "1.mp3"
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    scan_folder(str(music), cache)
    assert parsed == ["1.mp3"]


def test_deleted_files_are_pruned_only_under_root(tmp_path, music, parsed):
    other = tmp_path / "other"
    other.mkdir()
    (other / "9.mp3").write_bytes(b"z")
    cache = TagCache(str(tmp_path / "tags.sqlite"))
    scan_folder(str(music), cache)
    scan_folder(str(other), cache)
    os.remove(music / "sub" / "3.ogg")
    scan_folder(str(music), cache)
    assert len(cache.load(str(music))) == 2
    assert len(cache.load(str(other))) == 1  # untouched


def test_root_prefix_does_not_leak_into_siblings(tmp_path, parsed):
    a, b = tmp_path / "album", tmp_path / "album2"
    a.mkdir(), b.mkdir()
    (a / "1.mp3").write_bytes(b"1")
    (b / "2.mp3").write_bytes(b"2")
    cache = TagCache(str(tmp_path / "tags.sqlite"))
    scan_folder(str(a), cache)
    scan_folder(str(b), cache)
    assert list(cache.load(str(a))) == [os.fsencode(str(a / "1.mp3"))]


def test_corrupt_database_is_rebuilt(tmp_path, music, parsed):
    db = tmp_path / "tags.sqlite"
    db.write_bytes(b"this is not a database at all" * 50)
    cache = TagCache(str(db))
    assert len(scan_folder(str(music), cache)) == 3
    parsed.clear()
    scan_folder(str(music), cache)
    assert parsed == []  # recreated and now working


def test_unusable_location_falls_back_to_parsing(tmp_path, music, parsed):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    cache = TagCache(str(blocker / "sub" / "tags.sqlite"))  # parent is a file
    assert len(scan_folder(str(music), cache)) == 3


def test_old_schema_is_discarded(tmp_path, music, parsed):
    import sqlite3

    cache = TagCache(str(tmp_path / "tags.sqlite"))
    scan_folder(str(music), cache)
    db = sqlite3.connect(cache.path)
    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    db.commit()
    db.close()
    parsed.clear()
    scan_folder(str(music), cache)
    assert len(parsed) == 3


def test_non_utf8_filename(tmp_path, parsed):
    d = tmp_path / "m"
    d.mkdir()
    raw = os.fsencode(str(d)) + b"/bad\xff.mp3"
    with open(raw, "wb") as f:
        f.write(b"x")
    cache = TagCache(str(tmp_path / "tags.sqlite"))
    assert len(scan_folder(str(d), cache)) == 1
    parsed.clear()
    assert len(scan_folder(str(d), cache)) == 1
    assert parsed == []


def test_scan_without_cache_still_works(music, parsed):
    assert len(scan_folder(str(music))) == 3
