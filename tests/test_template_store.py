"""Synthetic template storage and opt-in desktop consent tests."""
import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'enrollment'))
import template_store as store


class StoreTests(unittest.TestCase):
    def test_sealing_requires_tpm_and_roundtrip(self):
        for mode in store.TPM_MODES:
            encrypted = base64.b64encode(mode + b'test fixture')
            with patch.object(store, 'credential', side_effect=[encrypted, b'fixture']):
                self.assertEqual(store.seal(b'fixture', 1001), store.MAGIC + encrypted)
            with patch.object(store, 'credential', side_effect=[encrypted, b'different']):
                with self.assertRaisesRegex(ValueError, 'verify'):
                    store.seal(b'fixture', 1001)
        with patch.object(store, 'credential', return_value=base64.b64encode(bytes(32))):
            with self.assertRaisesRegex(ValueError, 'format'):
                store.seal(b'fixture', 1001)

    def test_only_explicit_tpm_with_fixed_scope_and_pcr_is_requested(self):
        with patch.object(subprocess, 'run') as helper:
            store.credential('encrypt', b'fixture', 123)
        cmd = helper.call_args.args[0]
        self.assertEqual(cmd[0], '/usr/bin/systemd-creds')
        self.assertIn('--with-key=host+tpm2', cmd)
        self.assertIn('--tpm2-pcrs=7', cmd)
        self.assertIn('--uid=123', cmd)
        self.assertIn('--no-ask-password', cmd)
        self.assertNotIn('fixture', cmd)
        self.assertEqual(helper.call_args.kwargs['env'], {'LANG': 'C'})

    def test_existing_record_survives_atomic_write_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / 'fixture.dat'
            dest.write_bytes(b'original')
            with patch.object(subprocess, 'run', side_effect=OSError('fixture')):
                with self.assertRaises(OSError):
                    store.write_record(dest, b'encrypted-fixture', 1001, replace=True)
            self.assertEqual(list(dest.parent.iterdir()), [dest])
            self.assertEqual(dest.read_bytes(), b'original')

    def test_migration_refuses_redirected_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'original'
            path.write_bytes(b'fixture')
            link = path.with_name('link')
            link.symlink_to(path)
            with self.assertRaises(OSError):
                store.protect_existing(link, os.getuid())
            self.assertEqual(path.read_bytes(), b'fixture')


if __name__ == '__main__':
    unittest.main()
