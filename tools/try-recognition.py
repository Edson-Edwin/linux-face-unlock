#!/usr/bin/env python3
"""Run one recognition attempt for the current user and print resource totals."""
import os
import pwd
import resource
import subprocess
import sys
import time
from pathlib import Path

binary = Path(__file__).resolve().parents[1] / 'dist' / 'recognize'
if not binary.is_file():
    sys.exit('Build FaceLock with ./build.sh first.')
print('Look at your configured IR camera.', flush=True)
start = time.monotonic()
user = pwd.getpwuid(os.getuid()).pw_name
result = subprocess.run([binary, user, str(os.getpid())])
usage = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f'Exit {result.returncode} | {time.monotonic() - start:.3f} s elapsed | '
      f'{usage.ru_utime + usage.ru_stime:.3f} CPU-s | {usage.ru_maxrss / 1024:.1f} MiB peak RSS')
sys.exit(0 if result.returncode == 0 else 1)
