"""Application object: single instance, folder/file arguments, clean shutdown."""

import os
import signal
import sys

import gi
from gi.repository import Adw, Gio, GLib

try:  # GLib >= 2.80 moved the Unix-only helpers into their own namespace
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix

    def unix_signal_add(sig, callback):
        return GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, callback)

except (ValueError, ImportError):  # older GLib

    def unix_signal_add(sig, callback):
        return GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, callback)


from .config import APP_ID
from .ui.window import CadenceWindow


class CadenceApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def get_window(self):
        """The one main window and whether this call just created it."""
        wins = self.get_windows()
        if wins:
            return wins[0], False
        return CadenceWindow(self), True

    def do_activate(self):
        win, created = self.get_window()
        if created:
            win.restore_session()
        win.present()

    def do_open(self, files, _n_files, _hint):
        """`cadence FOLDER` / `cadence FILE`, also when an instance is already running."""
        win, _ = self.get_window()
        for f in files:
            path = f.get_path()
            if path and os.path.isdir(path):
                win.open_folder(path, autoplay=True)
                break
            if path and os.path.isfile(path):
                win.open_folder(os.path.dirname(path), autoplay=True, track=path)
                break
        win.present()

    def do_shutdown(self):
        # Runs on Ctrl+Q, MPRIS Quit, SIGTERM and session logout alike.
        for win in self.get_windows():
            win.shutdown()
        Adw.Application.do_shutdown(self)


def main():
    app = CadenceApp()
    for sig in (signal.SIGTERM, signal.SIGINT):
        unix_signal_add(sig, lambda: app.quit() or False)
    return app.run(sys.argv)
