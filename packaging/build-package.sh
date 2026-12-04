#!/usr/bin/env bash
# SPDX-License-Identifier: BSL-1.0
# Package a completed generic standalone build inside the target distribution.
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")/.."
root=$PWD
distro=${1:?Usage: build-package.sh DISTRO VERSION}
series=${2:?Usage: build-package.sh DISTRO VERSION}
version=${FACELOCK_VERSION:-0.1.0}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && $(uname -m) == x86_64 ]] ||
  { echo 'Expected a numeric x.y.z version and an x86-64 build host.' >&2; exit 2; }

. /etc/os-release
[[ $ID == "$distro" && ( $distro == arch || ${VERSION_ID:-} == "$series" ) ]] ||
  { echo 'Build this artifact in its matching distribution image.' >&2; exit 2; }
case "$distro/$series" in
    fedora/44) policy=password-auth ;;
    debian/13|ubuntu/24.04|ubuntu/26.04) policy=common-account ;;
    arch/rolling) policy=system-local-login ;;
    *) echo 'Unsupported packaging target.' >&2; exit 2 ;;
esac
python3 - <<'PY'
import json
from pathlib import Path
if json.loads(Path('dist/paths.json').read_text())['mode'] != 'standalone':
    raise SystemExit('Distribution packages require a standalone build.')
PY

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
stage=$work/stage
bundle=$stage/usr/lib/facelock
release=$root/release
mkdir -p "$bundle" "$stage/usr/bin" "$stage/etc/pam.d" "$release"
install -m 0755 dist/recognize "$bundle/"
install -m 0644 dist/frontal_face_detector.dat dist/paths.json dist/libfacefast_native.so "$bundle/"
install -m 0755 enrollment/{setup,enroll}.py "$bundle/"
sed 's|/usr/local/libexec/facelock|/usr/lib/facelock|g' cli/facelock > "$stage/usr/bin/facelock"
sed "s|Path(__file__).resolve().parents\[1\] / 'dist' / 'weights'|Path.cwd() / 'weights'|" tools/fetch-weights.py > "$stage/usr/bin/facelock-fetch-weights"
chmod 0755 "$stage/usr/bin"/facelock*
grep -Fq "Path.cwd() / 'weights'" "$stage/usr/bin/facelock-fetch-weights"
cc -O2 -Wall -Wextra -fPIC -shared -DRECOGNIZER='"/usr/lib/facelock/recognize"' \
    integration/pam_facelock.c -lpam -o "$bundle/pam_facelock.so"
sed -e 's|/usr/local/libexec/facelock|/usr/lib/facelock|' -e "s/password-auth/$policy/" \
    integration/facelock-local > "$stage/etc/pam.d/facelock-local"
install -Dm0644 LICENSE "$stage/usr/share/licenses/facelock/LICENSE"
install -Dm0644 NOTICE "$stage/usr/share/licenses/facelock/NOTICE"
install -Dm0644 README.md "$stage/usr/share/doc/facelock/README.md"

case $distro in
debian|ubuntu)
    # Generate dependencies against this exact suite. OpenCV package names and
    # versioned glibc/libstdc++ symbols vary across Debian and Ubuntu releases.
    mkdir -p "$work/debian" "$stage/DEBIAN"
    cat > "$work/debian/control" <<CONTROL
Source: facelock
Section: utils
Priority: optional
Maintainer: FaceLock maintainers <226702932+Edson-Edwin@users.noreply.github.com>
Standards-Version: 4.6.2

Package: facelock
Architecture: amd64
Description: On-demand infrared face recognition for local Linux screen lockers
CONTROL
    shlibs=$(cd "$work" && dpkg-shlibdeps -O "$bundle/recognize" \
        "$bundle/libfacefast_native.so" "$bundle/pam_facelock.so")
    deps=${shlibs#shlibs:Depends=}
    [[ -n $deps && $deps != "$shlibs" ]]
    cat > "$stage/DEBIAN/control" <<CONTROL
Package: facelock
Version: $version-1
Architecture: amd64
Section: utils
Priority: optional
Maintainer: FaceLock maintainers <226702932+Edson-Edwin@users.noreply.github.com>
Depends: $deps, python3, sudo, acl, ca-certificates, v4l-utils, libpam-runtime
Homepage: https://github.com/Edson-Edwin/facelock
Description: On-demand infrared face recognition for local Linux screen lockers
 Includes standalone enrollment and an isolated Linux-PAM service.
CONTROL
    dpkg-deb --root-owner-group --build "$stage" "$release/facelock-$distro-$series-amd64.deb"
    ;;
fedora)
    # Let rpmbuild's ELF scanner generate exact versioned runtime requirements.
    mkdir -p "$work/rpm/SOURCES"
    tar -C "$stage" -czf "$work/rpm/SOURCES/files.tar.gz" .
    cat > "$work/facelock.spec" <<SPEC
Name: facelock
Version: $version
Release: 1%{?dist}
Summary: On-demand infrared face recognition for local Linux screen lockers
License: BSL-1.0
URL: https://github.com/Edson-Edwin/facelock
Source0: files.tar.gz
BuildArch: x86_64
Requires: python3, sudo, acl, ca-certificates, v4l-utils, pam, authselect
%global debug_package %{nil}

%description
Standalone face enrollment and recognition with an isolated PAM service.

%prep

%build

%install
mkdir -p %{buildroot}
tar -xzf %{SOURCE0} -C %{buildroot}

%files
/usr/bin/facelock
/usr/bin/facelock-fetch-weights
/usr/lib/facelock
/etc/pam.d/facelock-local
%license /usr/share/licenses/facelock
%doc /usr/share/doc/facelock
SPEC
    rpmbuild -bb --define "_tmppath $work" --define "_topdir $work/rpm" "$work/facelock.spec"
    install -m0644 "$work"/rpm/RPMS/x86_64/facelock-*.rpm "$release/facelock-fedora-$series-x86_64.rpm"
    ;;
arch)
    # Query the installed split package owners and bound the OpenCV minor ABI.
    # A rolling-release library upgrade can otherwise leave an unusable worker.
    ldd "$bundle/recognize" > "$work/linked"
    mapfile -t opencv_libs < <(awk '$1 ~ /^libopencv_/ && $2 == "=>" {print $3}' "$work/linked")
    (( ${#opencv_libs[@]} >= 2 ))
    opencv_ver=$(pkg-config --modversion opencv4)
    IFS=. read -r major minor patch <<< "$opencv_ver"
    [[ $major =~ ^[0-9]+$ && $minor =~ ^[0-9]+$ ]]
    cat > "$stage/.PKGINFO" <<INFO
pkgname = facelock
pkgbase = facelock
pkgver = $version-1
pkgdesc = On-demand infrared face recognition for local Linux screen lockers
url = https://github.com/Edson-Edwin/facelock
builddate = $(date +%s)
packager = FaceLock maintainers
size = $(du -sb "$stage" | cut -f1)
arch = x86_64
license = BSL-1.0
INFO
    for dep in python sudo acl ca-certificates v4l-utils pam pambase glibc gcc-libs; do
        echo "depend = $dep" >> "$stage/.PKGINFO"
    done
    pacman -Qqo -- "${opencv_libs[@]}" | sort -u > "$work/opencv-owners"
    [[ -s $work/opencv-owners ]]
    while read -r owner; do
        echo "depend = $owner>=$major.$minor"
        echo "depend = $owner<$major.$((minor + 1))"
    done < "$work/opencv-owners" >> "$stage/.PKGINFO"

    (cd "$stage" && bsdtar --format=mtree --options='!all,use-set,type,uid,gid,mode,time,size,sha256' \
       --uid 0 --gid 0 -czf "$work/mtree" .PKGINFO etc usr)
    mv "$work/mtree" "$stage/.MTREE"
    (cd "$stage" && bsdtar --uid 0 --gid 0 --uname root --gname root --zstd \
        -cf "$release/facelock-arch-x86_64.pkg.tar.zst" .PKGINFO .MTREE etc usr)
    ;;
esac
