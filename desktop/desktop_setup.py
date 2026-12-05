"""On-demand FaceLock settings for local graphical sessions."""
import os
import pwd
from pathlib import Path
import re
import shutil

# These names identify PAM services, not arbitrary executables or display managers.
PROFILES = {
    'gnome': ('GNOME (GDM)', 'gdm-password', 'GDM login and the GNOME password channel'),
    'kde': ('KDE Plasma', 'kde', 'Plasma screen locker (KScreenLocker)'),
    'hyprland': ('Hyprland (hyprlock)', 'hyprlock', 'hyprlock using its default PAM service'),
}
PAM_DIRS = (Path('/etc/pam.d'), Path('/usr/lib/pam.d'), Path('/usr/share/pam/pam.d'))


def current_profile():
    desktops = {d.lower() for d in os.environ.get('XDG_CURRENT_DESKTOP', '').split(':')}
    return next((p for p in PROFILES if p in desktops), None)


def profile_report(profile, bundle, dirs=PAM_DIRS):
    title, service, scope = PROFILES[profile]
    pam_file = next((d / service for d in dirs if (d / service).is_file()), None)
    module = bundle / 'pam_facelock.so'
    lines = [title, f'Authentication scope: {scope}.']
    if not pam_file:
        lines.append(f'PAM service {service} was not found in the system PAM directories.')
    else:
        lines.append(f'Local service: {pam_file}')
        content = [l.split('#')[0].split() for l in pam_file.read_text().splitlines()]
        direct = any(l and l[0] == 'auth' and [str(module), f'desktop={service}'] == l[-2:]
                     for l in content)
        lines.append('FaceLock rule found directly in this service.' if direct else
                     'No direct FaceLock rule in this file. Included policies need separate review.')
    if not module.is_file():
        lines.append('Install the isolated PAM module before configuring the locker.')
    lines.append(f'FaceLock module: {module} desktop={service}')
    if profile == 'hyprland':
        lines.append('For Quickshell with independent password and face contexts, select '
                     'facelock-local in the face context. For hyprlock, keep the combined hyprlock service.')
    lines.append('Use the desktop integration guide to add the module at the password decision '
                 'and retain account restrictions and other required factors.')
    return '\n'.join(lines)


def camera_choices(directory=Path('/sys/class/video4linux')):
    devices = []
    for node in sorted(directory.glob('video*')):
        if not re.fullmatch(r'video[0-9]+', node.name):
            continue
        try:
            label = (node / 'name').read_text().strip()
        except OSError:
            label = ''
        devices.append((f'/dev/{node.name}', label))
    return devices


def terminal_command(argv):
    # Pass the argument vector straight to each terminal. No shell expansion.
    for name, flags in [('xdg-terminal-exec', []), ('gnome-terminal', ['--']),
                        ('konsole', ['-e']), ('kitty', ['--']), ('foot', []),
                        ('kgx', ['--']), ('xterm', ['-e'])]:
        binary = shutil.which(name)
        if binary:
            return [binary, *flags, *argv]
    raise ValueError('Open a terminal and run: ' + ' '.join(argv))


def run(cli, bundle, mode, guide):
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        raise ValueError('Open FaceLock Setup from your normal desktop account.')
    try:
        import gi
        gi.require_version('Gtk', '4.0')
        from gi.repository import Gio, GLib, Gtk
    except (ImportError, ValueError) as error:
        raise ValueError('Install GTK 4 and the Python GObject bindings to open FaceLock Setup.') from error
    if not Gtk.init_check():
        raise ValueError('Open FaceLock Setup in a graphical desktop session.')

    app = Gtk.Application(application_id='org.facelock.Setup')

    def activate(application):
        if application.get_active_window():
            application.get_active_window().present()
            return
        win = Gtk.ApplicationWindow(application=application, title='FaceLock Setup')
        win.set_default_size(550, 640)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        win.set_child(scroll)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_top=20, margin_bottom=20, margin_start=20, margin_end=20)
        scroll.set_child(body)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.append(form)
        output = Gtk.Label(xalign=0, wrap=True, selectable=True)
        body.append(output)
        running = None

        def section(title):
            label = Gtk.Label(label=title, xalign=0)
            label.add_css_class('heading')
            form.append(label)

        def row():
            box = Gtk.Box(spacing=8)
            form.append(box)
            return box

        def button(box, label, callback):
            widget = Gtk.Button(label=label)
            def clicked(_):
                try:
                    callback()
                except (OSError, ValueError, GLib.Error) as exc:
                    output.set_text(str(exc))
            widget.connect('clicked', clicked)
            box.append(widget)
            return widget

        def command(argv, message, done=None):
            nonlocal running
            if running is not None:
                return
            proc = Gio.Subprocess.new([str(v) for v in argv],
                                      Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
            running = proc
            form.set_sensitive(False)
            output.set_text(message)

            def finished(child, result):
                nonlocal running
                running = None
                form.set_sensitive(True)
                try:
                    _, log, _ = child.communicate_utf8_finish(result)
                    success = child.get_successful()
                    output.set_text((log or '').strip() or ('Completed.' if success else 'Command failed.'))
                    if success and done:
                        done()
                except (GLib.Error, OSError, ValueError) as exc:
                    output.set_text(str(exc))

            proc.communicate_utf8_async(None, None, finished)

        def close(_):
            # Let each started administrator operation finish atomically.
            if running is not None:
                output.set_text('The operation is in progress. Close this window when it finishes.')
                return True
            return False

        win.connect('close-request', close)
        if mode == 'standalone':
            section('Infrared camera')
            choices = camera_choices()
            cameras = Gtk.DropDown.new_from_strings(
                [f'{path}   {name}' for path, name in choices] or ['No video device found'])
            form.append(cameras)
            confirmed = Gtk.CheckButton(label='I have identified the selected camera as infrared')
            form.append(confirmed)
            cameras.connect('notify::selected', lambda *_: confirmed.set_active(False))
            weights = Gtk.Entry(placeholder_text='Folder containing recognition weights')
            cache = Path(GLib.get_user_cache_dir()) / 'facelock' / 'weights'
            weights.set_text(str(cache))
            form.append(weights)

            def fetch():
                fetcher = cli.with_name('facelock-fetch-weights')
                if not fetcher.is_file():
                    raise ValueError('Install facelock-fetch-weights or enter a folder with the two model files.')
                command([fetcher, '--output-dir', weights.get_text()], 'Downloading and verifying models…')

            def configure():
                directory = Path(weights.get_text())
                if not directory.is_absolute() or not directory.is_dir():
                    raise ValueError('Choose an existing model folder or download the models first.')
                index = cameras.get_selected()
                if index >= len(choices) or not confirmed.get_active():
                    raise ValueError('Select and confirm the physical infrared camera first.')
                pkexec = Path('/usr/bin/pkexec')
                if not pkexec.is_file():
                    args = [str(cli), 'setup', '--camera', choices[index][0], '--weights-from',
                            str(directory), '--confirm-ir']
                    command(terminal_command(args), 'Confirm setup in your terminal.')
                    return
                command([pkexec, '/usr/bin/python3', '-I', bundle / 'setup.py', '--camera',
                         choices[index][0], '--weights-from', directory, '--confirm-ir'],
                        'Authorize setup in the system authentication dialog.')

            actions = row()
            button(actions, 'Download models', fetch)
            button(actions, 'Configure camera', configure)

        section('Face recognition')
        actions = row()
        def interactive(*args):
            argv = [str(cli), *args]
            # Enrollment prompts in a real terminal and receives only the invoking account.
            command(terminal_command(argv), 'Follow the prompts in your terminal.')
        def admin_action(helper, args, fallback, message):
            if Path('/usr/bin/pkexec').is_file():
                command(['/usr/bin/pkexec', '/usr/bin/python3', '-I', bundle / helper, *args], message)
            else:
                interactive(*fallback)

        def confirm(title, detail, label, action):
            dialog = Gtk.MessageDialog(transient_for=win, modal=True,
                                       message_type=Gtk.MessageType.QUESTION, text=title)
            dialog.set_property('secondary-text', detail)
            dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
            dialog.add_button(label, Gtk.ResponseType.ACCEPT)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
            def consent(widget, response):
                widget.destroy()
                if response == Gtk.ResponseType.ACCEPT:
                    try:
                        action()
                    except (OSError, ValueError, GLib.Error) as exc:
                        output.set_text(str(exc))
            dialog.connect('response', consent)
            dialog.present()

        def enroll():
            if mode != 'standalone' or not Path('/usr/bin/pkexec').is_file():
                interactive('enroll')
                return
            account = pwd.getpwuid(os.getuid()).pw_name
            confirm(f'Enroll your face for {account}?',
                    'After authorization, look at the infrared camera. '
                    'FaceLock will create a face template on this computer.', 'Enroll face',
                    lambda: admin_action('enroll.py', [account, '--from-desktop'], ['enroll'],
                                         'Authorize enrollment, then look at the camera…'))
        button(actions, 'Enroll', enroll)
        button(actions, 'Test once', lambda: command([cli, 'try'], 'Look at the infrared camera…'))
        button(actions, 'Check setup', lambda: command([cli, 'doctor'], 'Checking this installation…'))
        if mode == 'standalone':
            section('Security')
            actions = row()
            button(actions, 'Protect my enrollment', lambda: admin_action(
                'protect.py', [pwd.getpwuid(os.getuid()).pw_name], ['protect'],
                'Authorizing TPM protection for this account…'))
            security = Gtk.DropDown.new_from_strings([
                'Head-turn check on', 'Head-turn check off',
                'Require TPM-protected templates', 'Allow existing plain templates'])
            security.set_selected(Gtk.INVALID_LIST_POSITION)
            form.append(security)
            def apply_security():
                options = [('--liveness', 'head-turn'), ('--liveness', 'off'),
                           ('--template-protection', 'tpm2'), ('--template-protection', 'plain')]
                details = [
                    'Users must face forward, turn to either side, then face forward again during recognition.',
                    'Remove the head-turn requirement for all users.',
                    'Protect each enrolled account first. Accounts with plain templates will need a password.',
                    'Allow plain enrollment records during recognition. Existing protected records stay sealed.',
                ]
                index = security.get_selected()
                if index >= len(options):
                    raise ValueError('Select a security policy first.')
                arguments = list(options[index])
                confirm('Apply this policy for all users?', details[index], 'Apply',
                        lambda: admin_action('setup.py', arguments, ['setup', *arguments],
                                             'Authorizing the security policy…'))
            button(row(), 'Apply security policy', apply_security)
            section('Recognition mode')
            modes = ('oneshot', 'ondemand', 'persistent')
            selector = Gtk.DropDown.new_from_strings(['One-shot', 'On demand', 'Persistent'])
            selector.set_selected(Gtk.INVALID_LIST_POSITION)
            form.append(selector)
            actions = row()
            def select_mode():
                index = selector.get_selected()
                if index >= len(modes):
                    raise ValueError('Select a mode first.')
                admin_action('execution_mode.py', [modes[index]], ['mode', modes[index]],
                             'Authorizing the recognition mode…')
            button(actions, 'Show current mode', lambda: command([cli, 'mode'], 'Reading current mode…'))
            button(actions, 'Apply selected mode', select_mode)

        section('Desktop integration')
        profiles = list(PROFILES)
        profile = Gtk.DropDown.new_from_strings([PROFILES[p][0] for p in profiles])
        detected = current_profile()
        profile.set_selected(profiles.index(detected) if detected else Gtk.INVALID_LIST_POSITION)
        form.append(profile)
        actions = row()
        def inspect_profile():
            index = profile.get_selected()
            if index >= len(profiles):
                raise ValueError('Select the desktop or locker you use.')
            output.set_text(profile_report(profiles[index], bundle))
        button(actions, 'Inspect', inspect_profile)
        def change_profile(action):
            index = profile.get_selected()
            if index >= len(profiles):
                raise ValueError('Select the desktop or locker you use.')
            selected = profiles[index]
            service = PROFILES[selected][1]
            change = 'enable' if action == '--enable' else 'disable'
            confirm(f'{change.capitalize()} FaceLock for {service}?',
                    f'This changes the local authentication policy for {PROFILES[selected][2]}. '
                    'Keep an administrator terminal available while testing.',
                    change.capitalize(), lambda: admin_action('desktop_policy.py', [selected, change],
                        ['desktop', selected, action], 'Authorizing the desktop policy change…'))
        button(actions, 'Enable', lambda: change_profile('--enable'))
        button(actions, 'Restore', lambda: change_profile('--disable'))
        def open_guide():
            uri = guide.as_uri() if guide.is_file() else (
                'https://github.com/Edson-Edwin/linux-face-unlock/blob/main/integration/desktops.md')
            Gio.AppInfo.launch_default_for_uri(uri, None)
        button(actions, 'Integration guide', open_guide)
        win.present()

    app.connect('activate', activate)
    return app.run([])
