"""Cover art: embedded and folder images, thumbnails, tint colour, on-disk cache."""

import base64
import binascii
import hashlib
import os

import mutagen
from gi.repository import Gdk, GdkPixbuf, GLib
from mutagen.flac import Picture

from .config import ART_CACHE_DIR, COVER_NAMES, COVER_PX, IMAGE_EXT


def ogg_cover(tags):
    """Embedded art in Ogg Opus/Vorbis lives in Vorbis comments, not in .pictures.

    The standard is METADATA_BLOCK_PICTURE (a base64-encoded FLAC picture block);
    some older taggers wrote a raw base64 image to COVERART instead.
    """
    best = None
    for b64 in tags.get("metadata_block_picture") or []:
        try:
            pic = Picture(base64.b64decode(b64))
        except (binascii.Error, ValueError, mutagen.MutagenError):
            continue
        if pic.type == 3:  # front cover wins
            return pic.data
        best = best or pic.data
    if best:
        return best
    for b64 in tags.get("coverart") or []:
        try:
            return base64.b64decode(b64)
        except (binascii.Error, ValueError):
            continue
    return None


def embedded_cover(path):
    """Raw bytes of the art embedded in an audio file, or None."""
    data = None
    try:
        f = mutagen.File(path)
        if f is not None:
            if getattr(f, "pictures", None):
                data = f.pictures[0].data
            elif (
                f.tags
                and hasattr(f.tags, "get")
                and (f.tags.get("metadata_block_picture") or f.tags.get("coverart"))
            ):
                data = ogg_cover(f.tags)
            elif f.tags:
                for k in f.tags.keys():
                    if str(k).startswith("APIC"):
                        data = f.tags[k].data
                        break
                if data is None and "covr" in f.tags:
                    data = bytes(f.tags["covr"][0])
    except Exception:
        pass
    return data


def decode_pixbuf(data):
    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except GLib.Error:
        return None


def folder_cover_path(path):
    folder = os.path.dirname(path)
    try:
        for fn in os.listdir(folder):
            stem, ext = os.path.splitext(fn.lower())
            if stem in COVER_NAMES and ext in IMAGE_EXT:
                return os.path.join(folder, fn)
    except OSError:
        pass
    return None


def load_cover(path):
    """Return a GdkPixbuf for embedded art, or folder art, or None."""
    data = embedded_cover(path)
    if data:
        pb = decode_pixbuf(data)
        if pb:
            return pb
    fp = folder_cover_path(path)
    if fp:
        try:
            return GdkPixbuf.Pixbuf.new_from_file(fp)
        except GLib.Error:
            pass
    return None


def square_thumb(pb, size):
    w, h = pb.get_width(), pb.get_height()
    s = min(w, h)
    if s <= 0:
        return None
    sub = pb.new_subpixbuf((w - s) // 2, (h - s) // 2, s, s)
    return sub.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)


def load_thumb(path, size, cache):
    """Small square cover for the playlist. `cache` (owned by one worker thread)
    makes an album's shared art get decoded once instead of once per track."""
    data = embedded_cover(path)
    if data:
        key = hashlib.md5(data).hexdigest()
        if key in cache:
            return cache[key]
        pb = decode_pixbuf(data)
        if pb:
            cache[key] = square_thumb(pb, size)
            return cache[key]
    fp = folder_cover_path(path)
    if fp:
        if fp in cache:
            return cache[fp]
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(fp)
        except GLib.Error:
            pb = None
        cache[fp] = square_thumb(pb, size) if pb else None
        return cache[fp]
    return None


def texture_from_pixbuf(pb):
    """A Gdk.Texture with the pixbuf's pixels (Gdk.Texture.new_for_pixbuf is deprecated).

    Safe to call off the main thread: textures are immutable once created.
    """
    fmt = Gdk.MemoryFormat.R8G8B8A8 if pb.get_has_alpha() else Gdk.MemoryFormat.R8G8B8
    return Gdk.MemoryTexture.new(
        pb.get_width(), pb.get_height(), fmt, pb.read_pixel_bytes(), pb.get_rowstride()
    )


def cover_texture(pix):
    """Constant-size square texture for the now-playing cover (safe off the main thread).

    A fixed size means swapping covers never changes the widget's measured size, so
    it costs a redraw instead of a window-wide relayout.
    """
    sq = square_thumb(pix, COVER_PX)
    return texture_from_pixbuf(sq) if sq else None


def blank_cover_texture():
    """Transparent stand-in with the same size as a real cover."""
    pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, COVER_PX, COVER_PX)
    pb.fill(0)
    return texture_from_pixbuf(pb)


def dominant_color(pix):
    """Average colour of a pixbuf as (r, g, b)."""
    px = pix.scale_simple(1, 1, GdkPixbuf.InterpType.BILINEAR).get_pixels()
    return px[0], px[1], px[2]


def art_key(pix):
    """Content hash of a pixbuf: same image, same key; any change, a new key."""
    h = hashlib.md5(pix.get_pixels())
    h.update(f"{pix.get_width()}x{pix.get_height()}:{pix.get_rowstride()}".encode())
    return h.hexdigest()


def save_art(pix):
    """Write the cover to the cache so the shell can load it via mpris:artUrl.

    The file is named after the image itself, not the track. Re-tagging a file
    therefore gives a new file (and URL) instead of serving the old picture, and
    tracks of one album share a single file.
    """
    p = os.path.join(ART_CACHE_DIR, art_key(pix) + ".png")
    try:
        os.makedirs(ART_CACHE_DIR, exist_ok=True)
        if not os.path.exists(p):
            w, h = pix.get_width(), pix.get_height()
            if max(w, h) > 600:
                k = 600 / max(w, h)
                pix = pix.scale_simple(
                    int(w * k), int(h * k), GdkPixbuf.InterpType.BILINEAR
                )
            tmp = p + ".tmp"  # write then rename, so a reader never sees half a file
            pix.savev(tmp, "png", [], [])
            os.replace(tmp, p)
        return p
    except (OSError, GLib.Error):
        return None
