#!/usr/bin/python3 -I
"""Convert a standalone enrollment atomically, preserving the original on sealing errors."""
import argparse
import json
import os
import pwd
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from template_store import disable_dumping, protect_existing


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('user')
    args = p.parse_args()
    if os.geteuid() or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9._-]*', args.user):
        p.error('Administrator authorization and a local account are required.')
    account = pwd.getpwnam(args.user)
    if account.pw_uid == 0:
        p.error('Select a non-root account.')
    meta = json.loads(Path(__file__).with_name('paths.json').read_text())
    if meta['mode'] != 'standalone':
        p.error('TPM enrollment protection requires standalone mode.')
    disable_dumping()
    try:
        changed = protect_existing(Path(meta['models']) / (args.user + '.dat'), account.pw_uid)
    except (RuntimeError, ValueError, OSError) as exc:
        p.error(str(exc))
    print('TPM-protected enrollment verified.' if changed else 'Enrollment is already TPM protected.')


if __name__ == '__main__':
    main()
