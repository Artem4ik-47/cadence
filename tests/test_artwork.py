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


def _pixels(texture):
    from gi.repository import Gdk

    dl = Gdk.TextureDownloader.new(texture)
    dl.set_format(Gdk.MemoryFormat.R8G8B8A8)
    data, stride = dl.download_bytes()
    return bytes(data.get_data()), stride


def test_texture_from_pixbuf_keeps_size_and_pixels():
    pb = solid(0x11223344, 6)  # straight (non-premultiplied) RGBA, half transparent
    tex = art.texture_from_pixbuf(pb)
    assert (tex.get_width(), tex.get_height()) == (6, 6)
    data, stride = _pixels(tex)
    assert data[:4] == bytes([0x11, 0x22, 0x33, 0x44])
    assert stride >= 6 * 4


def test_texture_from_pixbuf_without_alpha():
    pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 5, 3)  # odd rowstride
    pb.fill(0x80402000)
    tex = art.texture_from_pixbuf(pb)
    assert (tex.get_width(), tex.get_height()) == (5, 3)
    assert _pixels(tex)[0][:4] == bytes([0x80, 0x40, 0x20, 0xFF])


def test_cover_texture_is_a_fixed_square():
    for w, h in ((1200, 800), (300, 300), (50, 900)):
        pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, w, h)
        pb.fill(0xFFFFFFFF)
        tex = art.cover_texture(pb)
        assert (tex.get_width(), tex.get_height()) == (art.COVER_PX, art.COVER_PX)
    blank = art.blank_cover_texture()
    assert (blank.get_width(), blank.get_height()) == (art.COVER_PX, art.COVER_PX)
