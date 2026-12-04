#!/usr/bin/python3 -I
"""Initialize a standalone FaceLock installation from checksum-pinned weights."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

WEIGHTS = {
    'shape_predictor_5_face_landmarks.dat': 'c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888',
    'dlib_face_recognition_resnet_model_v1.dat': '55533b28a95800a551ba546ba62fe69625c7e95a7061c338adffead08719da30',
}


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


def put_once(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent) as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())
        os.link(f.name, path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--camera', required=True, help='/dev/videoN infrared device')
    p.add_argument('--weights-from', required=True, type=Path)
    args = p.parse_args()
    if os.geteuid() != 0:
        p.error('Run the installed setup helper with sudo.')
    meta = json.loads(Path(__file__).with_name('paths.json').read_text())
    if meta['mode'] != 'standalone':
        p.error('Use Howdy to configure this compatibility build.')
    if not re.fullmatch(r'/dev/video[0-9]+', args.camera) or not stat.S_ISCHR(os.stat(args.camera).st_mode):
        p.error('Select a V4L2 video character device.')
    config, models, weights = (Path(meta[k]) for k in ('config', 'models', 'weights'))
    for path, mode in [(config.parent, 0o755), (weights, 0o755), (models, 0o711)]:
        trusted_directory(path, mode)
    if config.exists() or config.is_symlink():
        trusted_file(config)
    for name, expected in WEIGHTS.items():
        dest = weights / name
        if dest.exists() or dest.is_symlink():
            trusted_file(dest)
        src = dest if dest.exists() else args.weights_from / name
        with src.open('rb') as f:
            data = f.read(32 * 1024 * 1024 + 1)
        if hashlib.sha256(data).hexdigest() != expected:
            p.error(f'Unexpected model checksum: {name}')
        if not dest.exists():
            put_once(dest, data, 0o644)
    if config.exists():
        print('Verified weights. Keeping existing configuration.')
    else:
        put_once(config, f'[core]\ndisabled=false\nuse_cnn=false\n[video]\ndevice_path={args.camera}\ndevice_fps=-1\ncertainty=3.5\ntimeout=4\nmax_height=320\ndark_threshold=60\n[rubberstamps]\nenabled=false\n'.encode(), 0o644)
        print('Configured FaceLock. Run facelock enroll from your local user session.')


if __name__ == '__main__':
    main()
