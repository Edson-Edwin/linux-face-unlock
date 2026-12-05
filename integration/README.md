# Use FaceLock with a local screen locker

This optional Linux-PAM module provides the face-only service `facelock-local`. It launches one recognition worker per request. The locker supplies the account name through PAM. The module passes that name and its own PID to the worker and accepts only a normal exit with status zero. Spawn errors, signals, camera errors, and wait errors deny authentication.

With no module arguments the service name must be `facelock-local`. The [desktop adapters](desktops.md) can explicitly select a matching local desktop service. All paths require an empty PAM remote host, no SSH markers, and a readable **open** state for every ACPI lid. A machine with no ACPI lid directory or no listed lids may proceed. If a listed lid state cannot be read, the module denies the attempt. These local-session checks also apply when Howdy's SSH or lid-abort options are disabled. FaceLock reads its standalone or Howdy-compatible configuration at the path selected during its build and enforces supported recognition settings, including the disable switch. Enrollment templates come from the configured FaceLock or Howdy models directory.

## Prepare

1. Build FaceLock and test recognition directly as described in the [main README](../README.md).
   For a standalone build from this branch, run `facelock doctor` and look for **OK  Confirmed physical infrared camera**. After an upgrade or camera replacement, identify the IR device and run `facelock setup --camera /dev/videoN --confirm-ir`. Howdy compatibility builds use the device configured in Howdy.
2. Confirm your locker allows a **separate face authentication service** and supports password recovery. Keep a working password session open while testing. The installer detects the host's Fedora `password-auth`, Debian `common-account`, or Arch `system-local-login` account policy. Applications that enforce account restrictions must call `pam_acct_mgmt` as well as `pam_authenticate`.
3. Use trusted, administrator-managed paths for the recognizer, HOG detector, configuration, weights, and enrollment directory. An account capable of replacing another user's enrollment file or the recognizer can affect that user's authentication. Preserve the file permissions required by your locker and enrollment backend.
4. You need a C compiler and Linux-PAM development headers (`pam-devel` on Fedora or `libpam0g-dev` on Debian). The optional checks need Python 3 and a Linux-PAM version with `pam_start_confdir`. They use a temporary service, an imitation recognizer, and synthetic lid states.

## Install and test the isolated service

From the repository root, after building the software:

```sh
python3 integration/test-pam.py
sudo ./install.sh --pam
```

You can run this command after a standalone install to add the isolated service. It leaves existing locker and login services in place. The installer tracks its files by checksum, refuses conflicting files, and applies SELinux labels when `restorecon` is available. If the locker's security domain denies the module, helper, or camera, consult the local audit log and packaging policy.

From the local desktop, use `pamtester` under the same identity and permissions as your locker. Look at the camera for the first test.

```sh
pamtester facelock-local "$(id -un)" authenticate acct_mgmt
```

Repeat with the camera covered and confirm the face attempt fails. Once both tests behave correctly, select `facelock-local` for the locker's face-only PAM context. Keep its usual password service configured for password entry. For example, a Quickshell locker with two authentication contexts can set the face context's `config` to `"facelock-local"` and continue using its existing password context. The application's cancellation path should terminate its per-attempt PAM process. The kernel then terminates the linked recognition worker.

## Uninstall

Restore the locker's previous face-service setting first and verify password unlock. Run the uninstaller from your source checkout to remove the software and isolated service.

```sh
sudo ./uninstall.sh
```

Configuration and enrollment data are retained.
