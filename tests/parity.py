#!/usr/bin/python3
"""Compare native and existing recognition on identical in-memory frames.

Only aggregate differences are recorded. No images, descriptors, landmarks or
enrolled model data are written. Public fixtures are from the pinned dlib tree.
"""
import argparse
import ctypes as C
import json
from pathlib import Path
import sys

import cv2
import dlib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


class Face(C.Structure):
    _fields_ = [('left', C.c_int32), ('top', C.c_int32), ('right', C.c_int32),
                ('bottom', C.c_int32), ('landmarks', C.c_int32 * 10),
                ('descriptor', C.c_double * 128)]


class Result(C.Structure):
    _fields_ = [('face_count', C.c_uint32), ('flags', C.c_uint32),
                ('width', C.c_int32), ('height', C.c_int32), ('darkness', C.c_double),
                ('faces', Face * 16)]


def bind(library):
    lib = C.CDLL(str(library))
    lib.nf_engine_create.argtypes = [C.c_char_p] * 3
    lib.nf_engine_create.restype = C.c_void_p
    lib.nf_engine_destroy.argtypes = [C.c_void_p]
    lib.nf_last_error.restype = C.c_char_p
    array = np.ctypeslib.ndpointer(dtype=np.uint8, flags='C_CONTIGUOUS')
    lib.nf_process_bgr.argtypes = [C.c_void_p, array, C.c_int, C.c_int, C.c_size_t,
                                  C.c_double, C.c_double, C.POINTER(Result)]
    lib.nf_process_grey.argtypes = lib.nf_process_bgr.argtypes
    lib.nf_preprocess_bgr.argtypes = [array, C.c_int, C.c_int, C.c_size_t,
                                     C.c_double, C.c_double, array, C.c_size_t,
                                     array, C.c_size_t, C.POINTER(Result)]
    return lib


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--library', default=str(ROOT / 'native/build/libfacefast_native.so'))
    parser.add_argument('--live', type=int, default=0, help='Also compare this many camera frames, RAM only')
    parser.add_argument('--weights', type=Path, default=Path('/usr/local/share/dlib-data'))
    parser.add_argument('--device', help='IR camera path, required for --live')
    args = parser.parse_args()
    if args.live and not args.device:
        parser.error('--live requires --device')
    cv2.setNumThreads(1)
    lib = bind(args.library)
    weights = args.weights
    hog_path = ROOT / 'dist/frontal_face_detector.dat'
    native = lib.nf_engine_create(str(hog_path).encode(), str(weights / 'shape_predictor_5_face_landmarks.dat').encode(),
                                  str(weights / 'dlib_face_recognition_resnet_model_v1.dat').encode())
    if not native:
        raise RuntimeError(lib.nf_last_error().decode())
    detector = dlib.get_frontal_face_detector()
    predictor = dlib.shape_predictor(str(weights / 'shape_predictor_5_face_landmarks.dat'))
    encoder = dlib.face_recognition_model_v1(str(weights / 'dlib_face_recognition_resnet_model_v1.dat'))
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    summary = dict(frames=0, faces=0, live_faces=0, ambiguous_ir=0, single_face_ir=0, max_descriptor_delta=0.0,
                   max_distance_delta=0.0, pixel_mismatches=0, detection_mismatches=0,
                   landmark_mismatches=0, decision_mismatches=0, bounded_rejections=0)

    def compare(frame, threshold=100.0, live=False):
        frame = np.ascontiguousarray(frame, dtype=np.uint8)
        gray = clahe.apply(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        hist = cv2.calcHist([gray], [0], None, [8], [0, 256])
        darkness = float((hist[0] / np.sum(hist) * 100)[0])
        flags = 1 if darkness == 100 else (2 if darkness > threshold else 0)
        if not flags:
            scale = 320.0 / frame.shape[0]
            ref_frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            ref_gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        else:
            ref_frame, ref_gray = frame, gray
        ng = np.zeros(ref_gray.size, dtype=np.uint8)
        nc = np.zeros(ref_frame.size, dtype=np.uint8)
        prepared = Result()
        rc = lib.nf_preprocess_bgr(frame, frame.shape[1], frame.shape[0], frame.strides[0],
                                   320, threshold, ng, ng.size, nc, nc.size, C.byref(prepared))
        assert rc == 0, lib.nf_last_error().decode()
        assert prepared.flags == flags and prepared.darkness == darkness, 'dark-frame decision differs'
        assert (prepared.height, prepared.width) == ref_gray.shape
        assert np.array_equal(ng.reshape(ref_gray.shape), ref_gray), 'CLAHE/resize pixels differ'
        assert np.array_equal(nc.reshape(ref_frame.shape), ref_frame), 'colour resize pixels differ'
        boxes = [] if flags else detector(ref_gray, 1)
        result = Result()
        rc = lib.nf_process_bgr(native, frame, frame.shape[1], frame.shape[0], frame.strides[0],
                                320, threshold, C.byref(result))
        if np.array_equal(frame[:, :, 0], frame[:, :, 1]) and np.array_equal(frame[:, :, 1], frame[:, :, 2]):
            # A camera can pad every row. Include non-pixel sentinel bytes and
            # compare the exact path used by capture to the BGR reference.
            height, width = frame.shape[:2]
            raw = np.full((height, width + 7), 91, dtype=np.uint8)
            raw[:, :width] = frame[:, :, 0]
            ir = Result()
            ir_rc = lib.nf_process_grey(native, raw, width, height, raw.strides[0],
                                        320, threshold, C.byref(ir))
            assert ir_rc == rc, 'GREY frame status differs'
            assert (ir.face_count, ir.flags, ir.height, ir.width, ir.darkness) == (
                result.face_count, (4 if 1 < result.face_count <= 16 else result.flags),
                result.height, result.width, result.darkness)
            if len(boxes) <= 1:
                assert bytes(ir) == bytes(result), 'GREY single-face descriptor or bounds differ'
                summary['single_face_ir'] += ir.face_count
            else:
                assert not any(bytes(ir.faces)), 'ambiguous GREY frames must omit descriptors'
                summary['ambiguous_ir'] += int(ir.flags == 4)
        if len(boxes) > 16:
            assert rc != 0 and result.face_count == 0, 'overflow must fail closed'
            summary['bounded_rejections'] += 1
            summary['frames'] += 1
            return
        assert rc == 0, lib.nf_last_error().decode()
        assert len(boxes) == result.face_count, 'detected face count differs'
        for index, box in enumerate(boxes):
            actual = result.faces[index]
            assert (box.left(), box.top(), box.right(), box.bottom()) == (actual.left, actual.top, actual.right, actual.bottom), 'face boxes differ'
            shape = predictor(ref_frame, box)
            landmarks = [n for p in shape.parts() for n in (p.x, p.y)]
            assert landmarks == list(actual.landmarks), 'landmarks differ'
            reference = np.array(encoder.compute_face_descriptor(ref_frame, shape, 1))
            candidate = np.array(actual.descriptor)
            delta = float(np.max(np.abs(reference - candidate)))
            summary['max_descriptor_delta'] = max(summary['max_descriptor_delta'], delta)
            assert np.array_equal(reference, candidate), f'descriptor divergence: {delta}'
            # Exercise a synthetic distance boundary around the production .35
            # threshold without storing or printing any descriptor.
            for distance in (0, .1, .349, .35, .351, .6):
                model = reference.copy(); model[0] += distance
                before = float(np.linalg.norm(model - reference))
                after = float(np.linalg.norm(model - candidate))
                summary['max_distance_delta'] = max(summary['max_distance_delta'], abs(before - after))
                # Conservative numerical guard may reject a near-boundary match;
                # it must never accept a frame the baseline rejects.
                if 0 < after and after + 1e-12 < .35:
                    assert 0 < before < .35, 'candidate widened acceptance'
            summary['faces'] += 1
            if live: summary['live_faces'] += 1
        summary['frames'] += 1

    try:
        rng = np.random.default_rng(42)
        for frame in (np.zeros((360, 640, 3), np.uint8),
                      np.full((360, 640, 3), 255, np.uint8),
                      rng.integers(0, 256, (360, 640, 3), dtype=np.uint8)):
            compare(frame)
        fixtures = ROOT / 'vendor/dlib/examples/faces'
        for name in ('2008_002506.jpg', '2009_004587.jpg', 'Tom_Cruise_avp_2014_4.jpg', 'bald_guys.jpg'):
            frame = cv2.imread(str(fixtures / name))
            assert frame is not None
            compare(frame)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            compare(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
            compare(cv2.cvtColor((gray // 3), cv2.COLOR_GRAY2BGR))
            compare(frame, threshold=10)
        if args.live:
            camera = cv2.VideoCapture(args.device, cv2.CAP_V4L)
            try:
                camera.set(cv2.CAP_PROP_FPS, 30); camera.grab()
                for _ in range(args.live):
                    ok, frame = camera.read()
                    assert ok, 'camera read failed'
                    compare(frame, live=True)
            finally:
                camera.release()
            assert summary['live_faces'] > 0, 'No live face observed; parity is inconclusive'
        assert summary['single_face_ir'] > 0 and summary['ambiguous_ir'] > 0, 'Missing single- or multi-face GREY coverage'
        assert summary['faces'] > 0, 'No reference faces exercised'
    finally:
        lib.nf_engine_destroy(native)
    summary.update(passed=True, no_images_or_descriptors_saved=True,
                   dlib=dlib.__version__, opencv=cv2.__version__)
    destination = ROOT / ('parity-live.json' if args.live else 'parity-fixtures.json')
    destination.write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
