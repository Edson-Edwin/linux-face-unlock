"""Restore unmodified, tool-managed desktop rules immediately before final removal."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
bundle = Path(__file__).resolve().parent
sys.path.insert(0, str(bundle))
from desktop_policy import change
from desktop_setup import PROFILES

backups = Path('/var/backups/facelock-desktop')
for profile, (_, service, _) in PROFILES.items():
    if (backups / service).exists():
        try:
            print(change(profile, False, Path('/etc/pam.d'), backups, bundle, 0))
        except (OSError, ValueError) as exc:
            print(f'FaceLock preserved the administrator-edited {service} policy and its backup: {exc}',
                  file=sys.stderr)
