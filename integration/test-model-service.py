#!/usr/bin/env python3
"""Check Linux socket activation against real public models in a private user/mount namespace.

Requires a completed native build, dist/weights, unshare, mount and systemd-socket-activate.
Does not use installed configuration, enrollment, a camera, or the host systemd manager.
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def exercise(directory):
    assert os.geteuid() == 0 and os.readlink('/proc/self/ns/mnt') != os.environ['OUTER_MOUNT_NS']
    subprocess.run(['mount', '--make-rprivate', '/'], check=True)
    subprocess.run(['mount', '-t', 'tmpfs', '-o', 'mode=0755', 'tmpfs', '/run'], check=True)
    config = directory / 'config.ini'
    config.write_text('[video]\ndevice_path=/dev/absent\ntimeout=1\n')
    # A deliberately missing synthetic user model returns 10 before the camera path.
    worker = directory / 'target/release/howdy-native'
    def attempt(expected):
        result = subprocess.run([worker, 'synthetic', str(os.getpid())], capture_output=True, timeout=5)
        assert result.returncode == expected, (result.returncode, expected, result.stderr)
    attempt(10)
    for mode in ('persistent', 'ondemand'):
        path = Path('/run') / f'facelock-models-{mode}.sock'
        # This is the same descriptor-3/LISTEN_PID contract systemd uses for the units.
        activation = subprocess.Popen(['systemd-socket-activate', '--listen', str(path),
                                       '-E', 'OPENBLAS_NUM_THREADS=1', '-E', 'OMP_NUM_THREADS=1',
                                       str(worker), '--model-server', mode], umask=0o177)
        try:
            deadline = time.monotonic() + 5
            while not path.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            path.chmod(0o600)
            attempt(10)
            # A malformed template/disabled config must be observed on this very next attempt.
            config.write_text('[core]\ndisabled=true\n[video]\ndevice_path=/dev/absent\n')
            attempt(14)
            config.write_text('[video]\ndevice_path=/dev/absent\ntimeout=1\n')
            attempt(10)
            with socket.socket(socket.AF_UNIX) as peer:
                peer.connect(str(path))
                peer.sendall(bytes(20))
                assert peer.recv(1) == bytes([14])
            last_request = time.monotonic()
            stat = Path(f'/proc/{activation.pid}/stat')
            usage = lambda: sum(map(int, stat.read_text().split(') ')[1].split()[11:13]))
            cpu_start = usage()
            time.sleep(1)
            cpu_ticks = usage() - cpu_start
            fields = Path(f'/proc/{activation.pid}/smaps_rollup').read_text().splitlines()
            memory = {line.split(':')[0]: int(line.split()[1]) for line in fields
                      if line.startswith(('Rss:', 'Pss:'))}
            print(f'{mode}: guarded synthetic request outcomes verified; '
                  f'idle RSS {memory["Rss"]} KiB, PSS {memory["Pss"]} KiB, '
                  f'{cpu_ticks} CPU ticks over one second', flush=True)
            if mode == 'ondemand':
                activation.wait(timeout=32)
                assert activation.returncode == 0, activation.returncode
                idle = time.monotonic() - last_request
                assert 29 <= idle <= 34, idle
                print(f'On-demand process exited after {idle:.2f} seconds idle.')
        finally:
            if activation.poll() is None:
                activation.terminate()
                activation.wait(timeout=5)
            path.unlink(missing_ok=True)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--isolated':
        exercise(Path(sys.argv[2]))
        return
    with tempfile.TemporaryDirectory(prefix='facelock-service-check-') as tmp:
        folder = Path(tmp)
        env = dict(os.environ, FACE_BUILD_MODE='standalone', FACE_CONFIG=str(folder / 'config.ini'),
                   FACE_MODELS_DIR=str(folder), FACE_DLIB_DIR=str(ROOT / 'dist/weights'),
                   FACE_HOG_PATH=str(ROOT / 'dist/frontal_face_detector.dat'), CARGO_TARGET_DIR=str(folder / 'target'))
        subprocess.run(['cargo','build','--release','--locked','--offline','--features','native',
                        '--bin','howdy-native','--manifest-path',str(ROOT/'controller/Cargo.toml')], env=env, check=True)
        subprocess.run(['unshare','--user','--map-root-user','--mount','--fork',
                        sys.executable, __file__, '--isolated', tmp], check=True,
                       env=dict(os.environ, OUTER_MOUNT_NS=os.readlink('/proc/self/ns/mnt')))


if __name__ == '__main__':
    main()
