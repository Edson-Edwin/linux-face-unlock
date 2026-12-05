#!/usr/bin/env bash
# SPDX-License-Identifier: BSL-1.0
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec /usr/bin/python3 -I - "$@" <<'PY'
"""Manage only files recorded by FaceLock. DESTDIR is for package staging."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
group = parser.add_mutually_exclusive_group()
group.add_argument("--pam", action="store_true", help="also install the isolated facelock-local PAM service")
group.add_argument("--uninstall", action="store_true", help="remove files recorded by this installer")
args = parser.parse_args()

dest = os.environ.get("DESTDIR", "")
if dest and not Path(dest).is_absolute():
    sys.exit("DESTDIR must be an absolute path")
root = Path(dest or "/").resolve()
live = root == Path("/")
if live and os.geteuid() != 0:
    sys.exit("System installation requires administrator privileges. Use sudo or set DESTDIR for staging.")
if not root.is_dir():
    sys.exit("Create the DESTDIR staging directory first.")
owner = os.geteuid()
lib = Path("usr/local/libexec/facelock")
service = Path("etc/pam.d/facelock-local")
manifest_name = lib / ".installation.json"
files = {
    Path("usr/local/bin/facelock-fetch-weights"): ("dist/facelock-fetch-weights", 0o755),
    Path("usr/local/bin/facelock"): ("cli/facelock", 0o755),
    Path("usr/local/share/applications/org.facelock.Setup.desktop"): ("desktop/org.facelock.Setup.desktop", 0o644),
    lib / "desktops.md": ("integration/desktops.md", 0o644),
    lib / "restore-desktops.py": ("integration/restore-desktops.py", 0o644),
    lib / "desktop_policy.py": ("desktop/desktop_policy.py", 0o644),
    lib / "desktop_setup.py": ("desktop/desktop_setup.py", 0o644),
    lib / "template_store.py": ("enrollment/template_store.py", 0o644),
    lib / "protect.py": ("enrollment/protect.py", 0o755),
    lib / "execution_mode.py": ("tools/execution_mode.py", 0o644),
    lib / "camera_bench.py": ("tools/camera_bench.py", 0o644),
    lib / "recognize": ("dist/recognize", 0o755),
    lib / "frontal_face_detector.dat": ("dist/frontal_face_detector.dat", 0o644),
    lib / "paths.json": ("dist/paths.json", 0o644),
    lib / "camera_binding.py": ("enrollment/camera_binding.py", 0o644),
    lib / "setup.py": ("enrollment/setup.py", 0o755),
    lib / "enroll.py": ("enrollment/enroll.py", 0o755),
    lib / "libfacefast_native.so": ("dist/libfacefast_native.so", 0o644),
}
units = [Path("usr/local/lib/systemd/system") / ("facelock-models@." + ext)
         for ext in ("socket", "service")]
module = lib / "pam_facelock.so"
allowed = {str(k) for k in [*files, service, module, *units]}
os.umask(0o022)

def check_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
        sys.exit(f"Expected a trusted directory owned by uid {owner}: {path}")

def directory(relative, *, create):
    parent = root
    check_directory(parent)
    for part in relative.parts:
        parent = parent / part
        if create:
            try:
                parent.mkdir(mode=0o755)
            except FileExistsError:
                pass
        check_directory(parent)
    return parent

def payload(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
        sys.exit(f"Expected an installer-owned regular file: {path}")
    return path.read_bytes(), stat.S_IMODE(info.st_mode)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def replace(target, data, mode):
    fd, tmp = tempfile.mkstemp(prefix=".facelock-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)

try:
    lock_dir = directory(lib.parent, create=not args.uninstall)
except FileNotFoundError:
    sys.exit("No FaceLock installation found.")
lock = os.open(lock_dir, os.O_RDONLY | os.O_DIRECTORY)
fcntl.flock(lock, fcntl.LOCK_EX)
try:
    bundle = directory(lib, create=not args.uninstall)
except FileNotFoundError:
    sys.exit("No FaceLock installation found.")
manifest = root / manifest_name
try:
    manifest_data = payload(manifest)
    previous = json.loads(manifest_data[0])
    if not isinstance(previous, dict) or not set(previous) <= allowed:
        sys.exit("Invalid FaceLock installation manifest")
except FileNotFoundError:
    if args.uninstall:
        sys.exit("No FaceLock installation manifest found.")
    previous = {}
    manifest_data = None

before = {}
for key, checksum in previous.items():
    relative = Path(key)
    directory(relative.parent, create=False)
    data = payload(root / relative)
    if sha(data[0]) != checksum:
        sys.exit(f"Installed file changed. Review it before continuing: {root / relative}")
    before[relative] = data
before[manifest_name] = manifest_data
wanted = {}
if not args.uninstall:
    for dest_path, (source, mode) in files.items():
        source = Path(source)
        if not source.is_file():
            sys.exit(f"Missing {source}. Build the release with ./build.sh before installing.")
        wanted[dest_path] = source.read_bytes(), mode
    if args.pam:
        standalone = json.loads(wanted[lib / "paths.json"][0])["mode"] == "standalone"
        if standalone:
            for unit in units:
                template = (Path("integration/systemd") / unit.name).read_text()
                wanted[unit] = template.replace("/usr/lib/facelock/", "/usr/local/libexec/facelock/").encode(), 0o644
        account = next((p for p in ("password-auth", "common-account", "system-local-login")
                        if any((root / base / p).is_file() for base in ("etc/pam.d", "usr/lib/pam.d"))), None)
        if not account:
            sys.exit("No supported local PAM account policy found.")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "pam_facelock.so"
            subprocess.run(["cc", "-Wall", "-Wextra", "-O2", "-fPIC", "-shared",
                            "integration/pam_facelock.c", "-lpam", "-o", str(output)], check=True)
            wanted[module] = output.read_bytes(), 0o755
        template = Path("integration/facelock-local").read_text()
        wanted[service] = template.replace("password-auth", account).encode(), 0o644
    for relative in wanted:
        directory(relative.parent, create=True)
        if relative not in before and os.path.lexists(root / relative):
            sys.exit(f"Refusing to overwrite an unrelated file: {root / relative}")
    tracked = {**previous, **{str(p): sha(v[0]) for p, v in wanted.items()}}
    wanted[manifest_name] = (json.dumps(tracked, indent=2) + "\n").encode(), 0o644
    # Activate the isolated service only after its dependencies are in place.
    if service in wanted:
        wanted[service] = wanted.pop(service)
else:
    # Deactivate the service before removing the software that implements it.
    wanted = {p: None for p in [service, *before] if p in before}

if args.uninstall and live and lib / "restore-desktops.py" in before:
    subprocess.run(["/usr/bin/python3", "-I", str(root / lib / "restore-desktops.py")], check=True)
if args.uninstall and live and any(unit in before for unit in units):
    subprocess.run(["/usr/bin/sh", "integration/systemd/stop-modes.sh"], check=True)
changed = []
restorecon = shutil.which("restorecon") if live else None
try:
    for relative, value in wanted.items():
        target = root / relative
        if value == before.get(relative):
            continue
        if value is None:
            target.unlink()
        else:
            replace(target, *value)
        changed.append(relative)
        if restorecon and value is not None:
            subprocess.run([restorecon, "-F", str(target)], check=True)
except BaseException:
    for relative in reversed(changed):
        target = root / relative
        original = before.get(relative)
        if original is None:
            target.unlink(missing_ok=True)
        else:
            replace(target, *original)
            if restorecon:
                subprocess.run([restorecon, "-F", str(target)], check=False)
    raise
if args.uninstall:
    if not any(bundle.iterdir()):
        bundle.rmdir()
    print("Removed FaceLock software. Configuration and enrollments are retained.")
else:
    print("Installed FaceLock. Run facelock doctor to check this host.")
PY
