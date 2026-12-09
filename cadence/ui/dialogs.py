"""Modal dialogs."""

from gi.repository import Adw, Gio, GLib, Gtk


def choose_folder(parent, initial, on_chosen):
    """Ask for a music folder; calls `on_chosen(path)` unless cancelled."""
    dlg = Gtk.FileDialog(title="Choose a music folder")
    if initial:
        dlg.set_initial_folder(Gio.File.new_for_path(initial))

    def done(d, res):
        try:
            f = d.select_folder_finish(res)
        except GLib.Error:
            return
        on_chosen(f.get_path())

    dlg.select_folder(parent, None, done)


def confirm_delete(parent, track, on_confirm):
    """Ask before deleting `track` for good; calls `on_confirm()` if confirmed."""
    dlg = Adw.AlertDialog(
        heading="Delete Track Permanently?",
        body=f"“{track.title}” will be deleted from disk. This can’t be undone.",
    )
    dlg.add_response("cancel", "_Cancel")
    dlg.add_response("delete", "_Delete")
    dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
    dlg.set_default_response("delete")  # Enter confirms; Esc still cancels
    dlg.set_close_response("cancel")
    dlg.connect("response", lambda _d, r: on_confirm() if r == "delete" else None)
    dlg.present(parent)
