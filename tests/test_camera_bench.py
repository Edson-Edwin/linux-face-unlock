"""Exercise capture policy and units without opening a camera."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / 'tools'), str(ROOT / 'enrollment')])
import camera_bench


class CameraBenchTests(unittest.TestCase):
    def test_standalone_requires_confirmed_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config'
            config.write_text('[video]\ndevice_path=/dev/video0\n')
            with patch.object(camera_bench.os, 'getuid', return_value=1000), \
                 patch.object(camera_bench.os, 'geteuid', return_value=1000), \
                 patch.object(camera_bench.camera_binding, 'read', side_effect=ValueError('no binding')), \
                 patch.object(camera_bench.ctypes, 'CDLL') as library:
                with self.assertRaisesRegex(ValueError, 'no binding'):
                    camera_bench.run(Path(tmp), 'standalone', config, 1)
                library.assert_not_called()

    def test_reopen_samples_each_cycle_and_reports_ms(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config'
            config.write_text('[video]\ndevice_path=/dev/video0\ndevice_fps=-1\n')
            observed = []
            def sample(device, width, height, fps, binding, out):
                observed.append((device, width, height, fps, binding))
                out._obj.warmup_us = 500 * len(observed)
                return 0
            with patch.object(camera_bench.os, 'getuid', return_value=1000), \
                 patch.object(camera_bench.os, 'geteuid', return_value=1000), \
                 patch.object(camera_bench.ctypes, 'CDLL') as library, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                library.return_value.nf_camera_bench.side_effect = sample
                camera_bench.run(Path(tmp), 'howdy', config, 3)
            self.assertEqual(observed, [(b'/dev/video0', -1, -1, -1, None)] * 3)
            report = json.loads(output.getvalue())
            self.assertEqual(report['median']['warmup'], 1.0)
            self.assertEqual(len(report['runs']), 3)


if __name__ == '__main__':
    unittest.main()
