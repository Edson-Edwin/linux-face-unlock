#!/usr/bin/python3 -I
"""Initialize a standalone FaceLock installation from checksum-pinned weights."""
import argparse
import configparser
import fcntl
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import sys

# Isolated Python omits the script directory. Bundle files are administrator-owned.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import camera_binding

WEIGHTS = {
    'shape_predictor_5_face_landmarks.dat': (9_150_489, 'c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888'),
    'dlib_face_recognition_resnet_model_v1.dat': (22_466_066, '55533b28a95800a551ba546ba62fe69625c7e95a7061c338adffead08719da30'),
}
CHUNK_SIZE = 64 * 1024


def trusted_directory(path, mode):
    for directory in [*reversed(path.parents), path]:
        if not directory.exists():
            permissions = mode if directory == path else 0o755
            directory.mkdir(mode=permissions)
            directory.chmod(permissions)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            raise SystemExit(f'Expected an administrator-controlled directory: {directory}')


def trusted_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
        raise SystemExit(f'Expected an administrator-controlled file: {path}')


def publish_once(staged, path):
    staged.flush()
    os.fchmod(staged.fileno(), 0o644)
    os.fsync(staged.fileno())
    os.link(staged.name, path)


def install_weight(source_dir, dest, size, digest):
    existing = dest.exists() or dest.is_symlink()
    if existing:
        trusted_file(dest)
    src = dest if existing else source_dir / dest.name
    # A caller-supplied FIFO must not block the privileged setup process.
    fd = os.open(src, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb', buffering=0) as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return False
        staging = nullcontext(None) if existing else tempfile.NamedTemporaryFile(dir=dest.parent)
        with staging as staged:
            hasher = hashlib.sha256()
            buffer = memoryview(bytearray(CHUNK_SIZE))
            total = 0
            while count := source.readinto(buffer):
                total += count
                if total > size:
                    return False
                chunk = buffer[:count]
                hasher.update(chunk)
                if staged is not None:
                    staged.write(chunk)
            if total != size or hasher.hexdigest() != digest:
                return False
            if staged is not None:
                publish_once(staged, dest)
    return True


def update_security(config, settings):
    """Preserve unrelated text and serialize concurrent security setting changes."""
    directory = os.open(config.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        trusted_file(config)
        info = config.stat()
        if info.st_size > 65536:
            raise ValueError('Configuration exceeds the worker size limit.')
        lines = config.read_text().splitlines(keepends=True)
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(''.join(lines))
        if any(s.lower() == 'security' and s != 'security' for s in parser.sections()):
            raise ValueError('Expected a lowercase [security] section.')
        start = next((i+1 for i, line in enumerate(lines) if line.strip() == '[security]'), None)
        if start is None:
            if lines and not lines[-1].endswith('\n'):
                lines[-1] += '\n'
            lines.append('[security]\n')
            start = len(lines)
        end = next((i for i in range(start, len(lines)) if lines[i].strip().startswith('[')), len(lines))
        updates = dict(settings)
        for i in range(start, end):
            match = re.match(r'^\s*([A-Za-z_]+)\s*[:=]', lines[i])
            key = match.group(1).lower() if match else None
            if key in updates:
                lines[i] = f'{key}={updates.pop(key)}\n'
        if updates and end and not lines[end-1].endswith('\n'):
            lines[end-1] += '\n'
        lines[end:end] = [f'{k}={v}\n' for k, v in updates.items()]
        data = ''.join(lines).encode()
        if len(data) > 65536:
            raise ValueError('Updated configuration exceeds the worker size limit.')
        with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as staged:
            name = Path(staged.name)
            try:
                staged.write(data)
                staged.flush()
                os.fchown(staged.fileno(), info.st_uid, info.st_gid)
                os.fchmod(staged.fileno(), stat.S_IMODE(info.st_mode))
                os.fsync(staged.fileno())
                os.replace(name, config)
            finally:
                name.unlink(missing_ok=True)
        os.fsync(directory)
    finally:
        os.close(directory)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--camera', help='/dev/videoN infrared device')
    p.add_argument('--weights-from', type=Path)
    p.add_argument('--confirm-ir', action='store_true',
                   help='Confirm this physical camera is the infrared sensor and bind its identity.')
    p.add_argument('--liveness', choices=['off', 'head-turn'], help='Require a center-turn-center gesture on each face login.')
    p.add_argument('--template-protection', choices=['plain', 'tpm2'],
                   help='Require TPM-protected enrollments. Convert existing accounts with facelock protect first.')
    args = p.parse_args()
    if os.geteuid() != 0:
        p.error('Run the installed setup helper with sudo.')
    meta = json.loads(Path(__file__).with_name('paths.json').read_text())
    if meta['mode'] != 'standalone':
        p.error('Use Howdy to configure this compatibility build.')
    settings = {key: value for key, value in [('liveness', args.liveness),
                                              ('template_protection', args.template_protection)] if value}
    if settings:
        if args.camera or args.confirm_ir or args.weights_from:
            p.error('Run camera setup separately from security settings.')
        config = Path(meta['config'])
        try:
            trusted_directory(config.parent, 0o755)
            update_security(config, settings)
        except (OSError, ValueError, configparser.Error) as exc:
            p.error(str(exc))
        print('Security settings saved.')
        return
    if not args.camera or not re.fullmatch(r'/dev/video[0-9]+', args.camera) or not stat.S_ISCHR(os.stat(args.camera).st_mode):
        p.error('Select a V4L2 video character device.')
    config, models, weights = (Path(meta[k]) for k in ('config', 'models', 'weights'))
    if args.weights_from is None and (not args.confirm_ir or not config.exists()):
        p.error('--weights-from is required for initial setup.')
    for path, mode in [(config.parent, 0o755), (weights, 0o755), (models, 0o711)]:
        trusted_directory(path, mode)
    if config.exists() or config.is_symlink():
        trusted_file(config)
    if args.weights_from is not None:
        for name, (size, digest) in WEIGHTS.items():
            if not install_weight(args.weights_from, weights / name, size, digest):
                p.error(f'Unexpected model checksum: {name}')
        if config.exists():
            print('Verified weights. Keeping existing configuration.')
        else:
            with tempfile.NamedTemporaryFile(dir=config.parent) as staged:
                staged.write(f'[core]\ndisabled=false\nuse_cnn=false\n[video]\ndevice_path={args.camera}\ndevice_fps=-1\ncertainty=3.5\ntimeout=4\nmax_height=320\ndark_threshold=60\n[rubberstamps]\nenabled=false\n'.encode())
                publish_once(staged, config)
            print('Configured FaceLock.')
    if args.confirm_ir:
        try:
            camera_binding.confirm(config, Path(__file__).resolve().parent, args.camera)
        except (OSError, ValueError, AttributeError) as exc:
            p.error(str(exc))
        print('Infrared camera confirmed.')
    elif not config.with_name('camera.binding').exists():
        print(camera_binding.CONFIRM)


if __name__ == '__main__':
    main()
