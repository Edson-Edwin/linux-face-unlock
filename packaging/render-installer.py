#!/usr/bin/env python3
"""Render a release bootstrap with immutable per-package SHA-256 digests."""
import argparse
import hashlib
import re
from pathlib import Path

ASSETS = (
    'facelock-fedora-44-x86_64.rpm',
    'facelock-ubuntu-24.04-amd64.deb',
    'facelock-ubuntu-26.04-amd64.deb',
    'facelock-debian-13-amd64.deb',
    'facelock-arch-x86_64.pkg.tar.zst',
)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('version')
parser.add_argument('directory', type=Path)
parser.add_argument('--single', choices=ASSETS, help='render only this asset for isolated package tests')
args = parser.parse_args()
if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', args.version):
    parser.error('expected major.minor.patch')
assets = [args.single] if args.single else ASSETS
template = Path(__file__).with_name('install-linux.sh.in').read_text()
digests = {name: hashlib.sha256((args.directory / name).read_bytes()).hexdigest() for name in assets}
cases = '\n'.join(f'        {name}) expected={checksum} ;;' for name, checksum in digests.items())
output = args.directory / 'install-linux.sh'
output.write_text(template.replace('@DIGESTS@', cases).replace('@VERSION@', args.version))
output.chmod(0o755)
