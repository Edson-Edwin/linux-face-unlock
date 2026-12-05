"""Camera-free tests for setup, single-person capture and enrollment storage."""
import configparser
import contextlib
import ctypes
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'enrollment' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


enroll = load('enroll')
setup = load('setup')


class CaptureTests(unittest.TestCase):
    def capture(self, frames):
        cfg = configparser.ConfigParser()
        cfg.read_string('[video]\ndevice_path=/dev/video99')
        lib = MagicMock()
        lib.nf_abi_version.return_value = 1
        lib.nf_engine_create.return_value = 1
        lib.nf_camera_start.return_value = 2
        frames = iter(frames)

        def process(_camera, _engine, _height, _dark, out):
            count, flags, value = next(frames)
            frame = ctypes.cast(out, ctypes.POINTER(enroll.Frame)).contents
            frame.count, frame.flags = count, flags
            frame.faces[0].descriptor[:] = [value] * 128
            return 0

        lib.nf_camera_process.side_effect = process
        self.addCleanup(lib.nf_engine_destroy.assert_called_once_with, 1)
        self.addCleanup(lib.nf_camera_destroy.assert_called_once_with, 2)
        with patch.object(enroll.C, 'CDLL', return_value=lib):
            binding = ('/dev/v4l/by-path/test-video-index0', 'fixture-id')
            return enroll.capture(Path('/fixture'), Path('/fixture/weights'), cfg['video'], binding)

    def test_multiple_faces_refused(self):
        with self.assertRaisesRegex(SystemExit, 'Multiple faces'):
            self.capture([(2, 0, 0.25)])

    def test_only_usable_single_frame_is_returned(self):
        result = self.capture([(0, 0, 0.0), (1, 2, 0.5), (1, 0, 0.25)])
        self.assertEqual(result, [0.25] * 128)

    def test_nonfinite_descriptor_refused(self):
        with self.assertRaisesRegex(SystemExit, 'Invalid descriptor'):
            self.capture([(1, 0, float('nan'))])


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.models = self.root / 'models'
        self.models.mkdir()
        self.weights = self.root / 'weights'
        self.weights.mkdir()
        self.config = self.root / 'config.ini'
        self.config.write_text('[video]\ndevice_path=/dev/video99\n')
        self.dest = self.models / 'fixture.dat'
        (self.root / 'paths.json').write_text(json.dumps({
            'mode': 'standalone', 'models': str(self.models), 'config': str(self.config),
            'weights': str(self.weights)}))
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.mock(setup, '__file__', str(self.root / 'setup.py'))
        self.mock(enroll, '__file__', str(self.root / 'enroll.py'))
        self.mock(os, 'geteuid', return_value=0)
        self.stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def mock(self, obj, key, *args, **kwargs):
        return self.stack.enter_context(patch.object(obj, key, *args, **kwargs))

    def enrollment(self):
        self.mock(enroll, 'load_camera_binding', return_value=('/dev/v4l/by-path/test-video-index0', 'fixture-id'))
        self.mock(sys, 'argv', ['enroll', 'fixture'])
        self.mock(enroll.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=1001))
        self.mock(os, 'isatty', return_value=True)
        self.mock(enroll.resource, 'setrlimit')
        self.mock(enroll.C, 'CDLL', return_value=SimpleNamespace(prctl=lambda *args: 0))
        self.mock(enroll.signal, 'alarm')
        self.stack.enter_context(patch('builtins.input', return_value='yes'))
        return self.mock(enroll, 'capture', return_value=[0.25] * 128)

    def test_existing_enrollment_preserved_before_capture(self):
        self.dest.write_bytes(b'existing')
        capture = self.enrollment()
        with self.assertRaises(SystemExit):
            enroll.main()
        capture.assert_not_called()
        self.assertEqual(self.dest.read_bytes(), b'existing')

    def test_gui_enrollment_must_match_pkexec_initiator(self):
        capture = self.enrollment()
        sys.argv.append('--from-desktop')
        with patch.dict(os.environ, {'PKEXEC_UID': '1002'}), self.assertRaises(SystemExit):
            enroll.main()
        capture.assert_not_called()
        with patch.dict(os.environ, {'PKEXEC_UID': '1001'}), patch.object(os, 'isatty', return_value=False), \
             patch('builtins.input', side_effect=AssertionError), patch.object(subprocess, 'run'):
            enroll.main()
        self.assertTrue(self.dest.exists())

    def test_required_sealing_error_never_creates_plaintext(self):
        self.enrollment()
        self.config.write_text('[security]\ntemplate_protection=tpm2\n[video]\ndevice_path=/dev/video99\n')
        with patch.object(enroll, 'seal', side_effect=RuntimeError('No TPM')), self.assertRaises(SystemExit):
            enroll.main()
        self.assertEqual(list(self.models.iterdir()), [])

    def test_acl_failure_cleans_temporary_enrollment(self):
        self.enrollment()
        acl = self.mock(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'setfacl'))
        with self.assertRaises(subprocess.CalledProcessError):
            enroll.main()
        acl.assert_called_once()
        self.assertEqual(list(self.models.iterdir()), [])

    def test_concurrent_enrollment_preserved(self):
        self.enrollment()
        def concurrent_writer(command, *, check):
            self.assertTrue(check)
            self.assertEqual(command[:3], ['/usr/bin/setfacl', '-m', 'u:1001:r--'])
            self.assertEqual(stat.S_IMODE(Path(command[3]).stat().st_mode), 0o600)
            self.dest.write_bytes(b'other writer')
        self.mock(subprocess, 'run', side_effect=concurrent_writer)
        with self.assertRaises(FileExistsError):
            enroll.main()
        self.assertEqual(self.dest.read_bytes(), b'other writer')
        self.assertEqual(list(self.models.iterdir()), [self.dest])

    def configure(self):
        source = self.root / 'input'
        source.mkdir()
        payload = b'synthetic reference weights'
        (source / 'model.dat').write_bytes(payload)
        self.mock(setup, 'WEIGHTS', {'model.dat': (len(payload), hashlib.sha256(payload).hexdigest())})
        self.mock(sys, 'argv', ['setup', '--camera', '/dev/video99', '--weights-from', str(source)])
        # Production requires root-owned destination parents. This fixture uses
        # privately created directories and a simulated character device.
        self.mock(setup, 'trusted_directory')
        real_stat = os.stat
        def device_stat(path, *args, **kwargs):
            if path == '/dev/video99':
                return SimpleNamespace(st_mode=stat.S_IFCHR)
            return real_stat(path, *args, **kwargs)
        self.mock(os, 'stat', side_effect=device_stat)
        self.config.unlink()
        return source

    def test_setup_checks_weights_then_generates_config(self):
        source = self.configure()
        (source / 'model.dat').write_bytes(b'wrong')
        with self.assertRaises(SystemExit):
            setup.main()
        self.assertFalse(self.config.exists())
        self.assertEqual(list(self.weights.iterdir()), [])
        (source / 'model.dat').write_bytes(b'synthetic reference weights')
        setup.main()
        cfg = configparser.ConfigParser()
        cfg.read(self.config)
        self.assertEqual(cfg['video']['device_path'], '/dev/video99')
        self.assertEqual(cfg['video'].getfloat('certainty'), 3.5)
        self.config.write_bytes(b'operator config')
        # Simulate restoring a missing weight alongside an existing config.
        # The local fixtures have no root-owned files.
        (self.weights / 'model.dat').unlink()
        with patch.object(setup, 'trusted_file') as trust:
            setup.main()
            trust.assert_called_once_with(self.config)
        self.assertEqual(self.config.read_bytes(), b'operator config')

    def test_security_settings_preserve_other_sections_and_comments(self):
        original = '# preserve\n[video]\ndevice_path=/dev/video99\n[security]\nliveness = off\n[core]\ndisabled=false\n'
        self.config.write_text(original)
        with patch.object(setup, 'trusted_file'):
            setup.update_security(self.config, {'liveness':'head-turn', 'template_protection':'tpm2'})
            setup.update_security(self.config, {'liveness':'off'})
        self.assertEqual(self.config.read_text(), original.replace('liveness = off', 'liveness=off\ntemplate_protection=tpm2'))

    def test_config_symlink_rejected(self):
        self.configure()
        self.config.symlink_to(self.root / 'missing')
        with self.assertRaises(SystemExit):
            setup.main()

    def test_weight_verification_streams_and_preserves_published_bytes(self):
        source = self.configure()
        payload = bytes(range(256)) * 600
        dest = self.weights / 'model.dat'
        model = source / dest.name
        expected = hashlib.sha256(payload).hexdigest()
        for bad in [payload[:-1], payload + b'x', payload[:-1] + b'x']:
            model.write_bytes(bad)
            self.assertFalse(setup.install_weight(source, dest, len(payload), expected))
            self.assertEqual(list(self.weights.iterdir()), [])
        model.write_bytes(payload)
        self.assertTrue(setup.install_weight(source, dest, len(payload), expected))
        self.assertEqual(dest.read_bytes(), payload)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o644)
        model.unlink()
        with patch.object(setup, 'trusted_file'), patch.object(tempfile, 'NamedTemporaryFile',
                                                              side_effect=AssertionError):
            self.assertTrue(setup.install_weight(source, dest, len(payload), expected))
            dest.write_bytes(b'x' * len(payload))
            self.assertFalse(setup.install_weight(source, dest, len(payload), expected))
            self.assertEqual(dest.read_bytes(), b'x' * len(payload))

    def test_weight_install_preserves_concurrent_destination(self):
        source = self.configure()
        dest = self.weights / 'model.dat'
        payload = (source / dest.name).read_bytes()
        real_link = os.link
        def publish_competitor(staged, path):
            path.write_bytes(b'other writer')
            real_link(staged, path)
        with patch.object(os, 'link', side_effect=publish_competitor), self.assertRaises(FileExistsError):
            setup.install_weight(source, dest, len(payload), hashlib.sha256(payload).hexdigest())
        self.assertEqual(dest.read_bytes(), b'other writer')
        self.assertEqual(list(self.weights.iterdir()), [dest])


if __name__ == '__main__':
    unittest.main()
