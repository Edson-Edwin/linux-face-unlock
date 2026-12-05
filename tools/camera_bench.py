"""Measure the configured IR sensor with the same V4L2 path as recognition."""
import configparser
import ctypes
import json
import os
from pathlib import Path
from statistics import median

import camera_binding


class CameraTimings(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        'open_us', 'configure_us', 'stream_on_us', 'warmup_us', 'fresh_frame_us', 'close_us')]


def run(bundle, mode, config, attempts):
    if os.getuid() == 0 or os.geteuid() != os.getuid():
        raise ValueError('Run the camera benchmark as your desktop user.')
    if not 1 <= attempts <= 20:
        raise ValueError('Choose between 1 and 20 attempts.')
    settings = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#', ';'))
    with config.open() as stream:
        settings.read_file(stream)
    video = settings['video']
    if mode == 'standalone':
        device, identity = camera_binding.read(config)
        binding = identity.encode('ascii')
    elif mode == 'howdy':
        device, binding = video['device_path'], None
    else:
        raise ValueError('Unsupported camera configuration mode.')
    if not Path(device).is_absolute() or Path('/dev') not in Path(device).parents:
        raise ValueError('Expected a configured capture device under /dev.')
    capture = ctypes.CDLL(str(bundle / 'libfacefast_native.so'))
    capture.nf_camera_bench.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_char_p, ctypes.POINTER(CameraTimings)]
    capture.nf_camera_bench.restype = ctypes.c_int
    capture.nf_last_error.restype = ctypes.c_char_p
    samples = []
    for _ in range(attempts):
        sample = CameraTimings()
        if capture.nf_camera_bench(os.fsencode(device), video.getint('frame_width', -1),
                                   video.getint('frame_height', -1), video.getint('device_fps', 0),
                                   binding, ctypes.byref(sample)):
            reason = capture.nf_last_error()
            detail = reason.decode('utf-8', 'replace') if reason else 'capture unavailable'
            raise ValueError(f'Camera measurement {len(samples) + 1} failed: {detail}')
        samples.append({name[:-3]: getattr(sample, name) / 1000 for name, _ in sample._fields_})
    print(json.dumps({'unit': 'ms', 'runs': samples,
                      'median': {k: median(row[k] for row in samples) for k in samples[0]}}, indent=2))
    return 0
