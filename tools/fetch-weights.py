#!/usr/bin/env python3
"""Compatibility entry point for the source-tree model downloader."""
import os
from pathlib import Path

root = Path(__file__).resolve().parents[1]
binary = root / 'dist' / 'facelock-fetch-weights'
args = ['--output-dir', str(root / 'dist' / 'weights')]
if binary.is_file():
    os.execv(binary, [str(binary), *args])
os.execvp('cargo', ['cargo', 'run', '--quiet', '--locked', '--release',
                    '--manifest-path', str(root / 'tools/fetch-weights/Cargo.toml'), '--', *args])
