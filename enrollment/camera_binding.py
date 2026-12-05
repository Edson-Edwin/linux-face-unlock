"""Bind a confirmed UVC IR sensor to a stable udev port and video interface."""
import ctypes
import os
from pathlib import Path
import re
import stat
import tempfile

ALIASES = Path('/dev/v4l/by-path')
DEVICE_ID = re.compile(r'usb1:(?:(?:[0-9a-f]{2})+:){4}(?:[0-9a-f]{2})+')
CONFIRM = 'Run facelock setup --camera /dev/videoN --confirm-ir for the verified infrared sensor.'


def probe(bundle, path):
    lib = ctypes.CDLL(str(bundle / 'libfacefast_native.so'))
    lib.nf_probe_ir_device.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t]
    lib.nf_probe_ir_device.restype = ctypes.c_int
    identity = ctypes.create_string_buffer(4096)
    if lib.nf_probe_ir_device(os.fsencode(path), identity, len(identity)):
        raise ValueError('Cannot establish a supported physical UVC GREY camera identity.')
    value = identity.value.decode('ascii')
    if not DEVICE_ID.fullmatch(value):
        raise ValueError('Camera identity is invalid.')
    return value


def read(config):
    parent = config.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid or parent.st_mode & 0o022:
        raise ValueError('Untrusted camera binding directory.')
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(config.with_name('camera.binding'), flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            raise ValueError('Untrusted camera binding.')
        data = stream.read(8193)
    lines = data.decode('ascii').splitlines()
    if len(data) > 8192 or len(lines) != 2:
        raise ValueError('Invalid camera binding.')
    path, identity = lines
    if (not re.fullmatch(r'/dev/v4l/by-path/[!-~]+-video-index[0-9]+', path) or
            '/' in path[len('/dev/v4l/by-path/'):] or Path(path).name.startswith('.') or
            not DEVICE_ID.fullmatch(identity)):
        raise ValueError('Invalid camera binding.')
    return path, identity


def confirm(config, bundle, device):
    # Confirmation is administrator-only; setup has checked all config ancestors.
    expected = probe(bundle, device)
    for alias in sorted(ALIASES.glob('*-video-index[0-9]*')):
        try:
            if not os.path.samefile(alias, device):
                continue
        except FileNotFoundError:
            continue
        if probe(bundle, alias) != expected:
            raise ValueError('Camera changed during confirmation.')
        path = alias.as_posix()
        if not path.isascii() or not all(33 <= ord(ch) <= 126 for ch in path):
            raise ValueError('Unsupported stable camera path.')
        target = config.with_name('camera.binding')
        with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as stage:
            try:
                stage.write(f'{path}\n{expected}\n'.encode('ascii'))
                stage.flush()
                os.fchmod(stage.fileno(), 0o644)
                os.fsync(stage.fileno())
                os.replace(stage.name, target)
            finally:
                Path(stage.name).unlink(missing_ok=True)
        return
    raise ValueError('No stable /dev/v4l/by-path alias identifies this camera.')
