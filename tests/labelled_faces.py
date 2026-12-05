#!/usr/bin/env python3
"""Camera-free verification regression on the pinned dlib examples/johns corpus.

Use ./build.sh, fetch the public model weights, then build the policy-fixture
binary as documented in the README. Only aggregate counts are printed.
"""
import argparse
from collections import Counter
import ctypes as C
import json
from math import comb
import os
from pathlib import Path
import subprocess

import cv2
import numpy as np

from parity import ROOT, Result, bind


def descriptors(library, weights):
    engine = library.nf_engine_create(
        os.fsencode(ROOT / 'dist/frontal_face_detector.dat'),
        os.fsencode(weights / 'shape_predictor_5_face_landmarks.dat'),
        os.fsencode(weights / 'dlib_face_recognition_resnet_model_v1.dat'),
    )
    if not engine:
        raise RuntimeError('Unable to open the public recognition weights.')
    corpus = ROOT / 'vendor/dlib/examples/johns'
    classes = []
    counts = Counter(unusable_photos=0)
    try:
        for group in sorted(p for p in corpus.iterdir() if p.is_dir()):
            samples = []
            for path in sorted(group.glob('*.jpg')):
                counts['photos'] += 1
                image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
                if image is None:
                    raise ValueError('Unreadable pinned fixture')
                result = Result()
                height, width = image.shape
                code = library.nf_process_grey(engine, image, width, height, image.strides[0],
                                               320, 60, C.byref(result))
                if code:
                    raise RuntimeError('Native processing error')
                if result.flags or result.face_count != 1:
                    counts['unusable_photos'] += 1
                    continue
                samples.append(np.array(result.faces[0].descriptor))
            if len(samples) < 2:
                raise AssertionError('Each fixture identity needs an enrollment and a held-out probe.')
            classes.append(samples)
    finally:
        library.nf_engine_destroy(engine)
    return classes, counts


def compare(classes, matcher):
    deltas = []
    pairs = []
    # Fixed split: first usable photo per label for enrollment, all remaining
    # photos as probes. Enrollment never depends on match scores.
    for owner, (reference, *_) in enumerate(classes):
        for person, samples in enumerate(classes):
            for probe in samples[1:]:
                # The production L2 matcher takes the difference component-wise.
                # Its existing test adapter accepts those differences against zero.
                deltas.append((probe - reference).tolist())
                pairs.append((owner, person))
    output = subprocess.check_output([str(matcher)], input=json.dumps(deltas), text=True)
    results = json.loads(output)
    totals = Counter()
    for (owner, person), result in zip(pairs, results, strict=True):
        if owner == person:
            totals['genuine_comparisons'] += 1
            totals['genuine_accepts'] += int(result['matches'])
        else:
            totals['wrong_face_comparisons'] += 1
            totals['wrong_face_accepts'] += int(result['matches'])
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, default=ROOT / 'dist/weights')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    lib = bind(ROOT / 'native/build/libfacefast_native.so')
    classes, counts = descriptors(lib, args.weights)
    counts.update(compare(classes, ROOT / 'controller/target/debug/policy-fixture'))
    print(json.dumps(dict(counts, identities=len(classes), unordered_identity_pairs=comb(len(classes), 2))))
    if len(classes) != 5 or counts['genuine_comparisons'] != 50 or counts['wrong_face_comparisons'] != 200:
        raise SystemExit('The pinned portrait workload changed.')
    if counts['wrong_face_accepts'] or not counts['genuine_accepts']:
        raise SystemExit('Identity-pair regression failed.')


if __name__ == '__main__':
    main()
