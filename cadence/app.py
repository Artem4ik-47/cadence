"""Application object."""

import sys

from gi.repository import Adw

from .config import APP_ID
from .ui.window import CadenceWindow


class CadenceApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        wins = self.get_windows()
        win = wins[0] if wins else CadenceWindow(self)
        win.present()


def main():
    return CadenceApp().run([sys.argv[0]])
