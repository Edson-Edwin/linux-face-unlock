"""Run in a private GTK display with GDK_BACKEND=broadway; use synthetic CLI and no camera."""
import os
from pathlib import Path
import sys
import tempfile

if os.environ.get('GDK_BACKEND') != 'broadway':
    sys.exit('Use a private Broadway display to run this graphical test.')
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gio, GLib, Gtk
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'desktop'))
import desktop_setup


def tree(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from tree(child)
        child = child.get_next_sibling()


def exercise():
    global complete
    app = Gio.Application.get_default()
    try:
        win = app.get_active_window()
        buttons = {w.get_label(): w for w in tree(win) if isinstance(w, Gtk.Button)}
        for caption in ('Check setup', 'Inspect', 'Configure camera', 'Enroll', 'Enable', 'Restore',
                        'Apply selected mode', 'Apply security policy'):
            assert caption in buttons, caption
        buttons['Configure camera'].emit('clicked')
        labels = [w for w in tree(win) if isinstance(w, Gtk.Label)]
        assert any('first.' in w.get_text() for w in labels)
        if Path('/usr/bin/pkexec').is_file():
            buttons['Enroll'].emit('clicked')
            dialog = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.MessageDialog))
            dialog.response(Gtk.ResponseType.CANCEL)
        buttons['Check setup'].emit('clicked')

        def verify():
            global complete
            if not any(w.get_text() == 'synthetic diagnostics' for w in labels):
                return GLib.SOURCE_CONTINUE
            complete = True
            win.close()
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(50, verify)
    except Exception:
        app.quit()
        raise
    return GLib.SOURCE_REMOVE


def timeout():
    Gio.Application.get_default().quit()
    return GLib.SOURCE_REMOVE

complete = False
with tempfile.TemporaryDirectory() as temp:
    cli = Path(temp) / 'facelock'
    cli.write_text('#!/bin/sh\n[ "$1" = doctor ] && echo "synthetic diagnostics"\n')
    cli.chmod(0o700)
    GLib.timeout_add(400, exercise)
    GLib.timeout_add_seconds(8, timeout)
    assert desktop_setup.run(cli, Path(temp), 'standalone', Path(temp) / 'desktops.md') == 0
assert complete
print('Graphical setup, canceled enrollment, camera confirmation, async diagnostics and closure passed.')
