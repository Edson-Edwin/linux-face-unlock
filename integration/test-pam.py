#!/usr/bin/env python3
"""Test the module through a private Linux-PAM service and synthetic worker."""
import ctypes as c
from ctypes.util import find_library
import os
from pathlib import Path
import subprocess
import sys
import tempfile

pam = c.CDLL(find_library("pam"))
handle = c.c_void_p
pam.pam_start_confdir.argtypes = [c.c_char_p, c.c_char_p, c.c_void_p, c.c_char_p, c.POINTER(handle)]
pam.pam_set_item.argtypes = [handle, c.c_int, c.c_void_p]
pam.pam_authenticate.argtypes = [handle, c.c_int]
pam.pam_end.argtypes = [handle, c.c_int]
pam.pam_putenv.argtypes = [handle, c.c_char_p]
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / "desktop"))
from desktop_policy import insert_rule

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    lids, worker, module = (root / x for x in ("lids", "worker", "module.so"))
    lid = lids / "LID" / "state"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-O2", "-shared", "-fPIC",
                    f'-DRECOGNIZER="{worker}"', f'-DLID_DIRECTORY="{lids}"',
                    str(here / "pam_facelock.c"), "-lpam", "-o", str(module)], check=True)
    cases = 0

    def check(expected, service="facelock-local", rhost=None, ssh=False, option="", stack=None):
        global cases
        (root / service).write_text(stack if stack is not None else f"auth requisite {module} {option}\n")
        h = handle()
        conv = (c.c_void_p * 2)()
        assert pam.pam_start_confdir(service.encode(), b"synthetic", c.byref(conv),
                                     os.fsencode(root), c.byref(h)) == 0
        try:
            if rhost:
                assert pam.pam_set_item(h, 4, rhost.encode()) == 0  # PAM_RHOST
            if ssh:
                assert pam.pam_putenv(h, b"SSH_TTY=test") == 0
            rc = pam.pam_authenticate(h, 0)
            assert (rc == 0) == expected, (service, rhost, ssh, rc)
        finally:
            pam.pam_end(h, 0)
        cases += 1

    for marker in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "SSHD_OPTS"):
        os.environ.pop(marker, None)  # isolate synthetic local-session fixture
    worker.write_text('#!/bin/sh\n[ "$1" = synthetic ] && [ "$2" = "$PPID" ] && [ -z "$LD_LIBRARY_PATH" ]\n')
    worker.chmod(0o700)
    check(True)  # desktop with no ACPI lid directory
    lids.mkdir()
    check(True)  # no listed lids
    lid.parent.mkdir()
    lid.write_text("state:      open\n")
    check(True)
    check(False, rhost="remote.invalid")
    check(False, ssh=True)
    check(False, service="another-service")
    for desktop in ("gdm-password", "kde", "hyprlock"):
        check(True, service=desktop, option=f"desktop={desktop}")
        check(False, service=desktop)
        check(False, service=desktop, option=f"desktop={desktop}", rhost="remote.invalid")
        check(False, service=desktop, option=f"desktop={desktop}", ssh=True)
    check(False, service="hyprlock", option="desktop=kde")
    check(False, service="sudo", option="desktop=sudo")
    check(False, option="desktop=facelock-local")
    for state in ("closed", "unknown", "open trailing"):
        lid.write_text(f"state: {state}\n")
        check(False)
    lid.unlink()
    check(False)
    lid.write_text("state: open\n")
    for command in ("exit 11", "exit 16", "kill -TERM $$"):
        worker.write_text(f"#!/bin/sh\n{command}\n")
        check(False)
    # Exercise the actual generated desktop policy through libpam. Substitute
    # deterministic test modules for the password and mandatory policy decisions.
    for desktop in ("gdm-password", "kde", "hyprlock"):
        for face_ok, password_ok, allowed, expected in (
                (True, False, True, True), (False, True, True, True),
                (False, False, True, False), (True, True, False, False)):
            worker.write_text("#!/bin/sh\nexit " + ("0" if face_ok else "11") + "\n")
            precheck = "pam_permit.so" if allowed else "pam_deny.so"
            original = f"auth required {precheck}\nauth sufficient pam_unix.so\nauth required pam_deny.so\n"
            stack = insert_rule(original.encode(), module, desktop).decode()
            stack = stack.replace("pam_unix.so", "pam_permit.so" if password_ok else "pam_deny.so")
            check(expected, service=desktop, stack=stack)
    worker.unlink()
    check(False)
print(f"{cases} PAM integration cases passed")
