#!/usr/bin/python3 -I
"""Create a first enrollment for one local account. Never replace an enrollment."""
import argparse
import configparser
import ctypes as C
import json
import math
import os
from pathlib import Path
import pwd
import re
import resource
import signal
import time
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from camera_binding import read as load_camera_binding, CONFIRM
from template_store import seal, write_record


class Face(C.Structure):
    _fields_ = [('coords', C.c_int32 * 14), ('descriptor', C.c_double * 128)]


class Frame(C.Structure):
    _fields_ = [('count', C.c_uint32), ('flags', C.c_uint32), ('width', C.c_int32),
                ('height', C.c_int32), ('darkness', C.c_double), ('faces', Face * 16)]


def capture(bundle, weights, cfg, binding):
    lib = C.CDLL(str(bundle / 'libfacefast_native.so'))
    ptr = C.c_void_p
    lib.nf_engine_create.argtypes = [C.c_char_p] * 3
    lib.nf_engine_create.restype = ptr
    lib.nf_camera_start.argtypes = [C.c_char_p, C.c_int, C.c_int, C.c_int, C.c_char_p]
    lib.nf_camera_start.restype = ptr
    lib.nf_camera_process.argtypes = [ptr, ptr, C.c_double, C.c_double, C.POINTER(Frame)]
    lib.nf_camera_destroy.argtypes = lib.nf_engine_destroy.argtypes = [ptr]
    if lib.nf_abi_version() != 1 or C.sizeof(Frame) != 17304:
        raise SystemExit('Unsupported native ABI.')
    engine = lib.nf_engine_create(os.fsencode(bundle / 'frontal_face_detector.dat'),
                                  os.fsencode(weights / 'shape_predictor_5_face_landmarks.dat'),
                                  os.fsencode(weights / 'dlib_face_recognition_resnet_model_v1.dat'))
    if not engine:
        raise SystemExit('Could not load recognition weights.')
    camera = None
    try:
        camera = lib.nf_camera_start(os.fsencode(binding[0]), cfg.getint('frame_width', -1),
                                     cfg.getint('frame_height', -1), cfg.getint('device_fps', -1),
                                     binding[1].encode('ascii'))
        if not camera:
            raise SystemExit('Could not open the configured GREY camera.')
        frame = Frame()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if lib.nf_camera_process(camera, engine, cfg.getfloat('max_height', 320),
                                     cfg.getfloat('dark_threshold', 60), C.byref(frame)):
                raise SystemExit('Camera processing failed.')
            if frame.count > 1:
                raise SystemExit('Multiple faces detected. Enroll one person at a time.')
            if not frame.flags and frame.count == 1:
                values = list(frame.faces[0].descriptor)
                if not all(math.isfinite(x) for x in values):
                    raise SystemExit('Invalid descriptor.')
                return values
        raise SystemExit('No usable face observed in ten seconds.')
    finally:
        if camera:
            lib.nf_camera_destroy(camera)
        lib.nf_engine_destroy(engine)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('user')
    p.add_argument('--from-desktop', action='store_true', help='Authorize enrollment through the graphical setup dialog.')
    args = p.parse_args()
    if os.geteuid() or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9._-]*', args.user):
        p.error('Administrator authorization and a local user name are required.')
    account = pwd.getpwnam(args.user)
    desktop = args.from_desktop and os.environ.get('PKEXEC_UID') == str(account.pw_uid)
    if args.from_desktop and not desktop:
        p.error('Graphical enrollment must be authorized by the selected user through PolicyKit.')
    if account.pw_uid == 0 or (not desktop and not os.isatty(0)):
        p.error('Enroll a non-root user in a local interactive terminal.')
    bundle = Path(__file__).resolve().parent
    meta = json.loads((bundle / 'paths.json').read_text())
    if meta['mode'] != 'standalone':
        p.error('Use Howdy enrollment for this build.')
    dest = Path(meta['models']) / (args.user + '.dat')
    if dest.exists():
        p.error('An enrollment already exists. It has been preserved.')
    cfg = configparser.ConfigParser()
    cfg.read(meta['config'])
    protection = cfg.get('security', 'template_protection', fallback='plain').strip()
    if protection not in ('plain', 'tpm2'):
        p.error('Unknown template protection policy.')
    if cfg.getboolean('core', 'disabled', fallback=False):
        p.error('FaceLock is disabled.')
    try:
        binding = load_camera_binding(Path(meta['config']))
    except (OSError, ValueError) as exc:
        p.error(f'{CONFIRM} ({exc.__class__.__name__})')
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if C.CDLL(None).prctl(4, 0, 0, 0, 0):
        p.error('Unable to disable process dumping.')
    if not desktop and input(f'Create a face template for {args.user}? Look at the IR camera and type yes: ') != 'yes':
        raise SystemExit('Cancelled.')
    signal.alarm(25)
    values = capture(bundle, Path(meta['weights']), cfg['video'], binding)
    signal.alarm(0)
    data = json.dumps([{'data': [values]}]).encode()
    if protection == 'tpm2':
        try:
            data = seal(data, account.pw_uid)
        except (ValueError, RuntimeError) as exc:
            p.error(str(exc))
    write_record(dest, data, account.pw_uid)
    print('Enrolled. Run facelock try to verify recognition.')


if __name__ == '__main__':
    main()
