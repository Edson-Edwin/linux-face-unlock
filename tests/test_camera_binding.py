"""Camera-free standalone device-binding tests. No real camera or enrollment is opened."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'enrollment'))
import camera_binding as binding


class BindingTests(unittest.TestCase):
    def test_setup_preserves_old_binding_on_device_change(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            aliases = root / 'aliases'
            aliases.mkdir()
            camera = root / 'camera'
            camera.touch()
            alias = aliases / 'usb-interface-video-index0'
            alias.symlink_to(camera)
            config = root / 'config.ini'
            target = root / 'camera.binding'
            target.write_bytes(b'previous')
            with patch.object(binding, 'ALIASES', aliases):
                with patch.object(binding, 'probe', side_effect=['usb1:aa:bb:cc:dd:ee', 'usb1:ff:bb:cc:dd:ee']):
                    with self.assertRaisesRegex(ValueError, 'changed'):
                        binding.confirm(config, root, camera)
                self.assertEqual(target.read_bytes(), b'previous')
                with patch.object(binding, 'probe', return_value='usb1:aa:bb:cc:dd:ee'):
                    binding.confirm(config, root, camera)
                self.assertEqual(target.read_text(), f'{alias}\nusb1:aa:bb:cc:dd:ee\n')
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_native_sensor_identity_on_synthetic_sysfs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sysfs = root / 'sys'
            usb = sysfs / 'devices/usb1/1-3'
            interface = usb / '1-3:1.2'
            node = interface / 'video4linux/video2'
            node.mkdir(parents=True)
            for folder in ['bus/usb/drivers/uvcvideo', 'class/video4linux']:
                (sysfs / folder).mkdir(parents=True)
            (node / 'device').symlink_to(interface)
            (node / 'subsystem').symlink_to(sysfs / 'class/video4linux')
            (interface / 'driver').symlink_to(sysfs / 'bus/usb/drivers/uvcvideo')
            (interface / 'subsystem').symlink_to(sysfs / 'bus/usb')
            for path, field in [(usb/'idVendor','1234'), (usb/'idProduct','abcd'), (usb/'serial','S1'),
                                (interface/'bInterfaceNumber','02'), (node/'index','0')]:
                path.write_text(field+'\n')
            source = root / 'probe.cpp'
            source.write_text('#include "camera_identity.cpp"\n#include <iostream>\n'
                              'int main(int argc, char** argv){ try {std::cout << identity_from_node(argv[1],argv[2]);'
                              '} catch(...){return 1;} return 0;}\n')
            binary = root / 'probe'
            subprocess.run(['c++', '-std=c++17', '-I', ROOT/'native', source, '-o', binary], check=True)
            def probe():
                return subprocess.run([binary, node, sysfs], capture_output=True, text=True)
            first = probe()
            self.assertEqual(first.returncode, 0)
            self.assertTrue(first.stdout.startswith('usb1:'))
            node = node.rename(node.with_name('video14'))
            self.assertEqual(probe().stdout, first.stdout)
            (usb/'serial').write_text('S2\n')
            self.assertNotEqual(probe().stdout, first.stdout)
            (usb/'serial').unlink()
            self.assertNotEqual(probe().returncode, 0)
            (usb/'serial').write_text('S1\n')
            (interface/'driver').unlink()
            self.assertNotEqual(probe().returncode, 0)


if __name__ == '__main__':
    unittest.main()
