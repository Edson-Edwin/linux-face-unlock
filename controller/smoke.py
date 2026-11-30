#!/usr/bin/env python3
"""Camera-free executable validation; never names an enrolled user."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

root = Path(__file__).resolve().parent
exe = root / 'target/release/howdy-native'
cases = [
    ('missing arguments', []),
    ('invalid parent', ['synthetic', '1']),
    ('non-numeric parent', ['synthetic', 'not-pid']),
    ('path traversal', ['../escape', str(os.getpid())]),
    ('mismatched parent', ['synthetic', str(os.getpid() + 100000)]),
]
results = []
for name, args in cases:
    start = time.monotonic()
    result = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=5)
    assert result.returncode == 14, (name, result.returncode)
    assert result.stdout == ''
    assert result.stderr == 'Native face recognition did not authenticate (code 14).\n'
    results.append({'case': name, 'exit': result.returncode,
                    'elapsed_ms': round((time.monotonic() - start) * 1000, 2)})
ldd = subprocess.check_output(['ldd', str(exe)], text=True).lower()
assert all(x not in ldd for x in ['opencv_videoio', 'libqt', 'vtk', 'libpython'])
evidence = {
    'artifact_sha256': hashlib.sha256(exe.read_bytes()).hexdigest(),
    'artifact_bytes': exe.stat().st_size,
    'fail_closed_smoke': results,
    'camera_access': False,
    'enrolled_model_access': False,
    'forbidden_dynamic_dependencies_absent': ['opencv_videoio', 'Qt', 'VTK', 'Python'],
}
(root / 'validation.json').write_text(json.dumps(evidence, indent=2) + '\n')
print(json.dumps(evidence, indent=2))
