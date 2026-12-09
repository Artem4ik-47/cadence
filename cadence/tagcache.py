"""On-disk cache of parsed audio tags, so rescans don't re-read every file.

An entry is trusted only while the file's size and modification time are unchanged.
Everything here is best effort: any database problem just means "no cache", and a
corrupt file is deleted and rebuilt. No GTK imports.
"""

import contextlib
import os
import sqlite3

from .config import TAG_CACHE

# Bump when read_track() starts extracting different information, so old rows
# are discarded instead of being served with stale or missing fields.
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS tags (
    path   BLOB PRIMARY KEY,
    mtime  INTEGER NOT NULL,
    size   INTEGER NOT NULL,
    title  TEXT, artist TEXT, album TEXT,
    length REAL, number INTEGER, disc INTEGER
) WITHOUT ROWID
"""


class TagCache:
    def __init__(self, path=None):
        self.path = path or TAG_CACHE

    def _open(self):
        """A ready connection, or None if the cache can't be used."""
        for attempt in (0, 1):
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                db = sqlite3.connect(self.path, timeout=5)
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version != SCHEMA_VERSION:
                    db.execute("DROP TABLE IF EXISTS tags")
                db.execute(SCHEMA)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.commit()
                return db
            except sqlite3.DatabaseError:  # includes "file is not a database"
                if attempt == 0:  # corrupt: start over once
                    with contextlib.suppress(OSError):
                        os.remove(self.path)
                    continue
            except OSError:
                pass
            return None
        return None

    @staticmethod
    def _range(root):
        """Key range covering every path below `root` (b"/" + 1 is b"0")."""
        base = os.fsencode(root.rstrip("/"))
        return base + b"/", base + b"0"

    def load(self, root):
        """{path_bytes: (mtime, size, title, artist, album, length, number, disc)}"""
        db = self._open()
        if db is None:
            return {}
        try:
            lo, hi = self._range(root)
            rows = db.execute(
                "SELECT path, mtime, size, title, artist, album, length, number, disc "
                "FROM tags WHERE path >= ? AND path < ?",
                (lo, hi),
            )
            return {r[0]: r[1:] for r in rows}
        except sqlite3.Error:
            return {}
        finally:
            db.close()

    def save(self, root, fresh, seen):
        """Store `fresh` rows (path_bytes, mtime, size, title, ...) for `root`, and
        forget rows below `root` whose files are no longer there (not in `seen`)."""
        db = self._open()
        if db is None:
            return
        try:
            lo, hi = self._range(root)
            with db:  # one transaction
                db.executemany(
                    "INSERT OR REPLACE INTO tags VALUES (?,?,?,?,?,?,?,?,?)", fresh
                )
                gone = [
                    (k,)
                    for (k,) in db.execute(
                        "SELECT path FROM tags WHERE path >= ? AND path < ?", (lo, hi)
                    )
                    if k not in seen
                ]
                db.executemany("DELETE FROM tags WHERE path = ?", gone)
        except sqlite3.Error:
            pass
        finally:
            db.close()
