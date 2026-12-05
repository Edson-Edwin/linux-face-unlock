# Connect a local desktop

Launch **FaceLock Setup** from the applications menu or run `facelock gui`. The window can download the public models, bind a confirmed IR camera, enroll the current user, test recognition, and show setup diagnostics. Enrollment captures after confirmation and administrator authorization. In standalone mode the security controls can protect the current enrollment with a TPM, require protected templates, or enable the head-turn check. Protect existing enrollments before requiring TPM storage. For head-turn authentication, face forward, turn to either side, then face forward again. The mode selector supports one-shot, on-demand, and persistent operation.

Closing the window releases GTK and its resources. The CLI can be used on a system without GTK.

| Desktop | PAM service | Scope |
|---|---|---|
| GNOME with GDM | `gdm-password` | Local GDM password-channel authentication. GNOME Shell also uses GDM for its lock screen. Check the actual service used by your distribution. |
| KDE Plasma | `kde` | KScreenLocker, with its default compiled service name. Graphical login through SDDM uses a separate service. |
| Hyprland with hyprlock | `hyprlock` | The lock screen when hyprlock selects its default PAM module. A different lock program may select a different service. |
| Quickshell with separate face and password contexts | `facelock-local` | Select this service only in the face context. Keep the configured password context. |

Run `facelock desktop gnome`, `facelock desktop kde`, or `facelock desktop hyprland` to inspect the local service and see the exact installed module path. The command uses the current desktop when its profile is identifiable. A direct rule in the inspected file establishes configuration only. Verify behavior in the actual locker.

## Administrator setup

First verify `facelock doctor`, `facelock try`, and the isolated service, while keeping an administrator terminal available. Direct recognition uses the camera. Test the isolated service with `pamtester facelock-local "$(id -un)" authenticate acct_mgmt`. A timed-out face check in this service should deny authentication.

To enable face unlock, select the desktop in FaceLock Setup and click **Enable**, or run `facelock desktop kde --enable` (substitute `gnome` or `hyprland`). Administrator authorization is required. This action supports a service-local policy with a single directly specified sufficient Unix password check and simple PAM controls. It adds the face check immediately before that password decision and saves the original in `/var/backups/facelock-desktop/`. Restore through the window or with `facelock desktop kde --disable`. Restore refuses to overwrite a later administrator edit.

Many default distro policies delegate authentication to another service, e.g. Fedora's authselect-generated `password-auth` or Debian's `common-auth`. For these, the helper stops before changing anything. An administrator must review the distribution policy as described below.

Each of the three desktop adapters requires **both** the matching PAM service name and an explicit module argument. For example, a KDE service uses `/usr/lib/facelock/pam_facelock.so desktop=kde`. Source installs use the bundle path printed by `facelock desktop`. The local-session and lid checks still run.

Review the system's authentication policy and choose the **existing password decision** where face verification may serve as an alternative. For a service with a directly configured `auth sufficient pam_unix.so …` line, where that password is already sufficient at that point, an example for KDE is:

```pam
auth sufficient /usr/lib/facelock/pam_facelock.so desktop=kde
auth sufficient pam_unix.so
```

Insert only the first line. Keep the actual password module's options, preceding policy checks, and the rest of the service. Face failure falls through to the original password path. A service using bracketed controls, numeric jumps, required factors, a central include, or an authselect-generated profile requires distribution-specific placement and review. Do not put a sufficient rule before a required factor or an entire included policy. A configured password may be needed separately to open GNOME Keyring or KWallet at login.

Use the module argument `desktop=gdm-password` for GNOME or `desktop=hyprlock` for hyprlock. Hyprlock should continue to use its password-capable PAM service. To use empty Enter where supported by the installed hyprlock version, allow empty input submissions. A typed password can be requested after an unsuccessful face check. This is sequential PAM authentication. An independently responsive password field requires support from the locker.

Back up the affected policy first. Verify the selected service with `pamtester` using both a successful face check and password fallback, then try the actual local locker. To remove the integration, remove the specific FaceLock rule through the same distribution PAM tooling and verify password unlock before uninstalling the package.

[GNOME GDM password service](https://github.com/GNOME/gdm/blob/main/data/pam-arch/gdm-password.pam) · [KScreenLocker PAM documentation](https://github.com/KDE/kscreenlocker) · [hyprlock authentication](https://wiki.hypr.land/hypr-ecosystem/user/hyprlock/#authentication)
