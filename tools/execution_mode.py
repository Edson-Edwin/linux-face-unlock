"""Select installed FaceLock model services. Uses only fixed system unit names."""
import fcntl
import os
import subprocess
import sys

SYSTEMCTL = '/usr/bin/systemctl'
PROFILES = {
    'oneshot': None,
    'ondemand': 'facelock-models@ondemand.socket',
    'persistent': 'facelock-models@persistent.service',
}
UNITS = tuple(f'facelock-models@{mode}.{kind}'
              for mode in ('ondemand', 'persistent') for kind in ('service', 'socket'))


def ctl(*args):
    return subprocess.run([SYSTEMCTL, '--system', '--no-ask-password', *args],
                          check=True, capture_output=True, text=True,
                          env={'PATH': '/usr/sbin:/usr/bin', 'LANG': 'C'}, timeout=45).stdout.strip()


def read_units():
    states = {}
    for unit in UNITS:
        fields = ctl('show', '-p', 'LoadState,UnitFileState,ActiveState', unit)
        states[unit] = dict(line.split('=', 1) for line in fields.splitlines() if '=' in line)
    return states


def status():
    try:
        states = read_units()
    except (OSError, subprocess.SubprocessError):
        print('Unable to read FaceLock modes from the system systemd manager.', file=sys.stderr)
        return 1
    for name, unit in PROFILES.items():
        if unit:
            info = states[unit]
            print(f'{name}: {info.get("ActiveState", "unknown")}, '
                  f'{info.get("UnitFileState") or info.get("LoadState", "unknown")}')
    print('Privileged standalone requests use an active model socket. Other requests use one-shot.')
    return 0


def select(profile):
    if profile not in PROFILES:
        raise ValueError('Unknown execution profile.')
    ctl('daemon-reload')
    before = read_units()
    target = PROFILES[profile]
    if target and before[target].get('LoadState') != 'loaded':
        raise ValueError('The standalone model units are unavailable. Install the standalone PAM bundle.')
    # Start the replacement before retiring the previous mode.
    try:
        if target:
            ctl('enable', '--now', target)
        for unit, state in before.items():
            if state.get('LoadState') != 'loaded' or unit == target:
                continue
            enabled = state.get('UnitFileState') in ('enabled', 'enabled-runtime')
            # systemd starts this socket as a dependency of the persistent service.
            if target and unit == target.replace('.service', '.socket'):
                if enabled:
                    ctl('disable', unit)
                continue
            if target and unit == target.replace('.socket', '.service'):
                if enabled:
                    ctl('disable', unit)
                continue
            if enabled:
                ctl('disable', unit)
            if state.get('ActiveState') not in ('inactive', 'failed'):
                ctl('stop', unit)
    except (OSError, subprocess.SubprocessError):
        # Restore enablement, then sockets and services. Report a failed recovery.
        for unit, state in before.items():
            if state.get('LoadState') != 'loaded':
                continue
            enabled = state.get('UnitFileState')
            if enabled == 'enabled-runtime':
                ctl('enable', '--runtime', unit)
            elif enabled == 'enabled':
                ctl('enable', unit)
            elif enabled == 'disabled':
                ctl('disable', unit)
        for active in (False, True):
            for unit in sorted(UNITS, key=lambda u: not u.endswith('.socket')):
                state = before[unit]
                if state.get('LoadState') == 'loaded' and (state.get('ActiveState') == 'active') == active:
                    ctl('start' if active else 'stop', unit)
        raise
    print(f'FaceLock execution profile: {profile}')


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in PROFILES or os.geteuid() != 0:
        sys.exit('Use facelock mode to select a standalone execution profile.')
    try:
        fd = os.open('/run/facelock-mode.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            select(sys.argv[1])
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.stderr.strip() or 'systemd could not change the FaceLock services.')
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == '__main__':
    main()
