import os

import pytest
from gi.repository import GdkPixbuf

import cadence.artwork as art


def solid(rgba, size=8):
    pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    pb.fill(rgba)
    return pb


@pytest.fixture(autouse=True)
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(art, "ART_CACHE_DIR", str(tmp_path / "art"))
    return tmp_path / "art"


def test_same_image_reuses_one_file(cache_dir):
    a, b = art.save_art(solid(0xFF0000FF)), art.save_art(solid(0xFF0000FF))
    assert a == b and os.path.exists(a)
    assert len(os.listdir(cache_dir)) == 1


def test_changed_image_gets_a_new_file(cache_dir):
    """Re-tagging a track must not keep serving the old cover."""
    old = art.save_art(solid(0xFF0000FF))
    new = art.save_art(solid(0x00FF00FF))
    assert old != new
    loaded = GdkPixbuf.Pixbuf.new_from_file(new)
    assert loaded.get_pixels()[:3] == bytes([0x00, 0xFF, 0x00])


def test_same_pixels_different_size_differ():
    assert art.art_key(solid(0xFF0000FF, 8)) != art.art_key(solid(0xFF0000FF, 16))


def test_large_covers_are_downscaled(cache_dir):
    p = art.save_art(solid(0x123456FF, 1200))
    assert max(GdkPixbuf.Pixbuf.new_from_file(p).get_width(), 0) == 600


def test_no_partial_files_left_behind(cache_dir):
    art.save_art(solid(0xFF0000FF))
    assert not [f for f in os.listdir(cache_dir) if f.endswith(".tmp")]


def test_unwritable_cache_returns_none(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(art, "ART_CACHE_DIR", str(blocker / "art"))
    assert art.save_art(solid(0xFF0000FF)) is None
