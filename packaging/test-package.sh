#!/usr/bin/env bash
# Camera-free lifecycle test. Run only inside a disposable matching runtime image.
set -euo pipefail

fail() { echo "Package test failed: $*" >&2; exit 1; }
[[ $# == 3 ]] || fail "usage: test-package.sh DISTRO VERSION PACKAGE_PATH"
[[ $EUID == 0 ]] || fail "run as root in a disposable runtime container"
[[ -e /.dockerenv || -e /run/.containerenv ]] || fail "refusing to modify a non-container host"
distro=$1 version=$2 package=$(realpath "$3")
asset_dir=$(dirname "$package")
bootstrap="$asset_dir/install-linux.sh"
[[ -f "$package" && -f "$bootstrap" ]] || fail "missing native package or rendered bootstrap"
. /etc/os-release
[[ $ID == "$distro" && ( $ID == arch || ${VERSION_ID:-} == "$version" ) ]] || fail "unexpected container $ID ${VERSION_ID:-rolling}"
service=/etc/pam.d/facelock-local
bundle=/usr/lib/facelock
[[ ! -e $service && ! -e $bundle && ! -e /usr/bin/facelock ]] || fail "requires fresh base image"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export DEBIAN_FRONTEND=noninteractive
case $distro in
    fedora) account=password-auth ;;
    ubuntu|debian) account=common-account ;;
    arch)
        account=system-local-login
        # Official Arch images may ship without a sync database. Stay on a single
        # fully upgraded repository snapshot before exercising the local install.
        pacman -Syu --noconfirm
        ;;
    *) fail "unsupported distribution $distro" ;;
esac

list_owned() {
    case $distro in
        fedora) rpm -ql facelock ;;
        ubuntu|debian) dpkg-query -L facelock ;;
        arch) pacman -Qlq facelock ;;
    esac
}
installed() {
    case $distro in
        fedora) rpm -q facelock >/dev/null 2>&1 ;;
        ubuntu|debian) [[ $(dpkg-query -W -f='${db:Status-Status}' facelock 2>/dev/null) == installed ]] ;;
        arch) pacman -Q facelock >/dev/null 2>&1 ;;
    esac
}

# Preserve checksums of pre-existing entry points. Ordinary distro dependencies
# can add new PAM services independently of the isolated FaceLock service.
pam_snapshot="$tmp/pam.sha256"
touch "$pam_snapshot"
for dir in /etc/pam.d /usr/lib/pam.d; do
    for name in login sshd sudo su sddm gdm-password; do
        [[ ! -f "$dir/$name" ]] || sha256sum "$dir/$name" >> "$pam_snapshot"
    done
done

mkdir "$tmp/altered"
printf 'intentionally corrupt test fixture\n' > "$tmp/altered/${package##*/}"
if bash "$bootstrap" --local-dir "$tmp/altered"; then fail "accepted a corrupt release asset"; fi
if installed; then fail "package registered after checksum failure"; fi
[[ ! -e $service && ! -e /usr/bin/facelock ]] || fail "wrote files after checksum failure"

bash "$bootstrap" --local-dir "$asset_dir"
installed || fail "package missing from native manager"
list_owned > "$tmp/list"
while IFS= read -r path; do
    if [[ -f $path || -L $path ]]; then printf '%s\n' "$path"; fi
done < "$tmp/list" > "$tmp/files"
grep -Fxq /usr/bin/facelock "$tmp/files" || fail "CLI has no package ownership"
grep -Fxq "$service" "$tmp/files" || fail "PAM service has no package ownership"
[[ $(command -v facelock) -ef /usr/bin/facelock ]] || fail "CLI path mismatch"
grep -Fxq /usr/bin/facelock-fetch-weights "$tmp/files" || fail "weight fetcher has no package ownership"
for tool in /usr/bin/curl /usr/bin/bzip2; do
    [[ -x $tool ]] || fail "weight fetcher dependency missing: $tool"
done
facelock-fetch-weights --help >/dev/null
facelock --help >/dev/null
facelock gui --help >/dev/null
facelock desktop --help >/dev/null
facelock bench camera-reopen --help >/dev/null
grep -Fxq /usr/share/applications/org.facelock.Setup.desktop "$tmp/files" || fail "missing desktop launcher"
for helper in camera_bench.py desktop_setup.py; do
    grep -Fxq "$bundle/$helper" "$tmp/files" || fail "missing $helper"
done
facelock setup --help | grep -F -- '--confirm-ir' >/dev/null || fail "missing camera confirmation option"
status=0
facelock doctor > "$tmp/doctor" || status=$?
cat "$tmp/doctor"
[[ $status == 1 ]] || fail "expected doctor to report missing camera and enrollment"
grep -Fq 'OK  Installed recognizer and runtime libraries' "$tmp/doctor" || fail "recognizer is unusable"
[[ ! -e "$bundle/__pycache__" ]] || fail "running packaged helpers left an untracked bytecode cache"
grep -Fq 'CHECK  Confirmed physical infrared camera' "$tmp/doctor" || fail "missing standalone camera-binding diagnosis"
grep -Fq 'OK  Native enrollment library' "$tmp/doctor" || fail "missing enrollment library"
for file in recognize pam_facelock.so libfacefast_native.so; do
    [[ -f "$bundle/$file" ]] || fail "missing $file"
    ldd "$bundle/$file" > "$tmp/ldd"
    if grep -F 'not found' "$tmp/ldd"; then fail "unresolved runtime dependency"; fi
done
grep -Eq "^auth[[:space:]]+requisite[[:space:]]+$bundle/pam_facelock\.so[[:space:]]*$" "$service" || fail "PAM module path mismatch"
grep -Eq "^account[[:space:]]+include[[:space:]]+$account[[:space:]]*$" "$service" || fail "PAM account policy mismatch"
[[ -f /etc/pam.d/$account || -f /usr/lib/pam.d/$account ]] || fail "missing distribution account policy $account"
grep -aqF "$bundle/recognize" "$bundle/pam_facelock.so" || fail "PAM module points at incorrect worker"
for dir in /etc/pam.d /usr/lib/pam.d; do
    if [[ -d $dir ]] && grep -REl --exclude=facelock-local 'pam_facelock\.so|facelock-local' "$dir"; then
        fail "modified another service to activate face authentication"
    fi
done
[[ ! -s $pam_snapshot ]] || sha256sum -c "$pam_snapshot"

# No camera or real enrollment. Simulate data written after package installation.
config=/etc/facelock/config.ini
enrollment=/var/lib/facelock/models/test-fixture.dat
mkdir -p "$(dirname "$config")" "$(dirname "$enrollment")"
printf '[video]\ndevice_path=/dev/null\n' > "$config"
printf 'synthetic preservation marker\n' > "$enrollment"
chmod 0600 "$enrollment"
sha256sum "$config" "$enrollment" > "$tmp/user.sha256"
# A simple local service explicitly opted in by its administrator must be
# restored on final removal. Only create this fixture on a fresh image.
fixture_service=/etc/pam.d/hyprlock
[[ ! -e "$fixture_service" ]] || fail "expected fresh test image without hyprlock"
printf 'auth sufficient pam_unix.so\n' > "$fixture_service"
sha256sum "$fixture_service" > "$tmp/prior-policy.sha256"
python3 -I "$bundle/desktop_policy.py" hyprland enable
grep -Fq 'desktop=hyprlock' "$fixture_service" || fail "desktop opt-in missing"
edited_service=/etc/pam.d/kde
[[ ! -e "$edited_service" ]] || fail "expected fresh test image without KScreenLocker"
printf 'auth sufficient pam_unix.so\n' > "$edited_service"
python3 -I "$bundle/desktop_policy.py" kde enable
printf '# administrator-edited test policy\n' >> "$edited_service"
sha256sum "$edited_service" > "$tmp/edited-policy.sha256"
case $distro in
    fedora) dnf reinstall -y "$package" ;;
    ubuntu|debian) apt-get install -y --reinstall "$package" ;;
    arch) pacman -U --noconfirm "$package" ;;
esac
sha256sum -c "$tmp/user.sha256"
facelock --help >/dev/null
case $distro in
    fedora) dnf remove -y facelock ;;
    ubuntu|debian) apt-get remove -y facelock ;;
    arch) pacman -R --noconfirm facelock ;;
esac
if installed; then fail "still registered as installed"; fi
sha256sum -c "$tmp/prior-policy.sha256" || fail "managed desktop policy survived removal"
[[ ! -f /var/backups/facelock-desktop/hyprlock ]] || fail "stale managed desktop backup"
sha256sum -c "$tmp/edited-policy.sha256" || fail "administrator edit overwritten"
[[ -f /var/backups/facelock-desktop/kde ]] || fail "lost backup for edited policy"
while IFS= read -r path; do
    [[ ! -e $path && ! -L $path ]] || fail "package file survived removal: $path"
done < "$tmp/files"
[[ ! -d $bundle ]] || fail "bundle directory survived removal"
sha256sum -c "$tmp/user.sha256"
[[ ! -s $pam_snapshot ]] || sha256sum -c "$pam_snapshot"
echo "PASS $distro $version: bootstrap integrity, install, runtime, PAM isolation, reinstall, removal, enrollment preservation"
