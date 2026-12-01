#!/usr/bin/env python3
"""Fetch the two standard public dlib weights into the user's build directory."""
import bz2
import hashlib
from pathlib import Path
import tempfile
from urllib.request import urlopen

OUTPUT = Path(__file__).resolve().parents[1] / 'dist' / 'weights'
MODELS = {
    'shape_predictor_5_face_landmarks.dat': (9150489, 'c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888'),
    'dlib_face_recognition_resnet_model_v1.dat': (22466066, '55533b28a95800a551ba546ba62fe69625c7e95a7061c338adffead08719da30'),
}
OUTPUT.mkdir(parents=True, exist_ok=True)
for name, (size, digest) in MODELS.items():
    target = OUTPUT / name
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        print(f'Already verified {name}')
        continue
    with tempfile.TemporaryDirectory(dir=OUTPUT) as temporary:
        with urlopen('https://dlib.net/files/' + name + '.bz2', timeout=45) as response:
            with bz2.BZ2File(response) as compressed:
                data = compressed.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'Model verification failed for {name}')
        staged = Path(temporary) / name
        staged.write_bytes(data)
        staged.replace(target)
    print(f'Verified {name}')
