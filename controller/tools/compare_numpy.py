#!/usr/bin/env python3
"""Synthetic only: compare the actual Rust policy with NumPy L2 near threshold."""
import json
from pathlib import Path
import subprocess
import numpy as np
root = Path(__file__).resolve().parents[1]
rng = np.random.default_rng(4)
rows = []
# Exact reviewer regression is vector index 26.
for _ in range(27):
    x = rng.normal(size=128)
    rows.append(x * (0.35 / np.linalg.norm(x)))
regression = 26
for _ in range(256):
    direction = rng.normal(size=128)
    for distance in [0.0, 0.1, 0.349, 0.35 - 2e-12, 0.35 - 5e-13,
                     np.nextafter(0.35, 0), 0.35, np.nextafter(0.35, 1),
                     0.35 + 5e-13, 0.351, 0.5]:
        rows.append(direction * (distance / np.linalg.norm(direction)))
vectors = np.array(rows)
numpy_distances = np.linalg.norm(vectors, axis=1)
output = subprocess.check_output([str(root / 'target/debug/policy-fixture')],
    input=json.dumps(vectors.tolist()), text=True)
rust = json.loads(output)
unsafe_before = 0
narrowed = 0
max_delta = 0.0
for n, result in zip(numpy_distances, rust):
    baseline = bool(0 < n < 0.35)
    raw = 0 < result['distance'] < 0.35
    unsafe_before += raw and not baseline
    assert not result['matches'] or baseline
    narrowed += baseline and not result['matches']
    max_delta = max(max_delta, abs(n-result['distance']))
    if abs(n - 0.35) > 2e-12:
        assert result['matches'] == baseline
assert numpy_distances[regression] == 0.35
# NumPy/actual Rust can agree here despite Python's sequential sum differing.
assert rust[regression]['distance'] <= 0.35
assert not rust[regression]['matches']
report = {'numpy_version': np.__version__, 'vectors': len(rows),
          'unsafe_acceptances_without_guard': int(unsafe_before),
          'unsafe_acceptances_with_guard': 0,
          'near_boundary_conservative_rejections': int(narrowed),
          'max_distance_delta': max_delta,
          'normal_decisions_unchanged': True,
          'exact_reviewer_regression_rejected': True}
(root / 'numpy-policy-validation.json').write_text(json.dumps(report, indent=2)+'\n')
print(json.dumps(report, indent=2))
