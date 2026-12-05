#!/usr/bin/env bash
# SPDX-License-Identifier: BSL-1.0
# Package a completed generic standalone build inside the target distribution.
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")/.."
root=$PWD
distro=${1:?Usage: build-package.sh DISTRO VERSION}
series=${2:?Usage: build-package.sh DISTRO VERSION}
version=${FACELOCK_VERSION:-0.2.0}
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
release=${FACELOCK_ARTIFACT_DIR:-$root/release}
mkdir -p "$bundle" "$stage/usr/bin" "$stage/etc/pam.d" "$release"
for unit in integration/systemd/facelock-models@.{socket,service}; do
    install -Dm0644 "$unit" "$stage/usr/lib/systemd/system/${unit##*/}"
done
install -m 0755 dist/recognize "$bundle/"
install -m 0644 dist/frontal_face_detector.dat dist/paths.json dist/libfacefast_native.so "$bundle/"
install -m0755 integration/systemd/stop-modes.sh "$bundle/stop-modes"
install -Dm0644 desktop/org.facelock.Setup.desktop "$stage/usr/share/applications/org.facelock.Setup.desktop"
install -m 0644 desktop/{desktop_setup,desktop_policy}.py integration/restore-desktops.py integration/desktops.md tools/{camera_bench,execution_mode}.py "$bundle/"
install -m 0755 enrollment/{setup,enroll,protect}.py "$bundle/"
install -m 0644 enrollment/{camera_binding,template_store}.py "$bundle/"
sed 's|/usr/local/libexec/facelock|/usr/lib/facelock|g' cli/facelock > "$stage/usr/bin/facelock"
chmod 0755 "$stage/usr/bin/facelock"
install -m 0755 dist/facelock-fetch-weights "$stage/usr/bin/"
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
    shlibs=$(cd "$work" && dpkg-shlibdeps -O "$stage/usr/bin/facelock-fetch-weights" "$bundle/recognize" \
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
Depends: $deps, curl, bzip2, python3, sudo, acl, ca-certificates, v4l-utils, libpam-runtime
Recommends: python3-gi, gir1.2-gtk-4.0
Homepage: https://github.com/Edson-Edwin/linux-face-unlock
Description: On-demand infrared face recognition for local Linux screen lockers
 Includes standalone enrollment and an isolated Linux-PAM service.
CONTROL
    cat > "$stage/DEBIAN/prerm" <<'SCRIPT'
#!/bin/sh
set -e
if [ "$1" = remove ]; then
    /usr/bin/python3 -I /usr/lib/facelock/restore-desktops.py && /usr/lib/facelock/stop-modes
fi
SCRIPT
    chmod 0755 "$stage/DEBIAN/prerm"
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
URL: https://github.com/Edson-Edwin/linux-face-unlock
Source0: files.tar.gz
BuildArch: x86_64
Recommends: python3-gobject
Recommends: gtk4
Requires: /usr/bin/curl, bzip2, python3, sudo, acl, ca-certificates, v4l-utils, pam, authselect
%global debug_package %{nil}

%description
Standalone face enrollment and recognition with an isolated PAM service.

%prep

%build

%install
mkdir -p %{buildroot}
tar -xzf %{SOURCE0} -C %{buildroot}

%preun
if [ "\$1" -eq 0 ]; then
    /usr/bin/python3 -I /usr/lib/facelock/restore-desktops.py && /usr/lib/facelock/stop-modes
fi

%files
/usr/bin/facelock
/usr/bin/facelock-fetch-weights
/usr/lib/facelock
/etc/pam.d/facelock-local
/usr/share/applications/org.facelock.Setup.desktop
/usr/lib/systemd/system/facelock-models@.service
/usr/lib/systemd/system/facelock-models@.socket
%license /usr/share/licenses/facelock
%doc /usr/share/doc/facelock
SPEC
    rpmbuild -bb --define "_buildhost localhost" --define "_tmppath $work" --define "_topdir $work/rpm" "$work/facelock.spec"
    install -m0644 "$work"/rpm/RPMS/x86_64/facelock-*.rpm "$release/facelock-fedora-$series-x86_64.rpm"
    ;;
arch)
    # Arch ships OpenCV 5. Embed the pinned ABI-4 modules privately and verify
    # that every consumer resolves both modules from the installed bundle.
    prefix=${FACELOCK_OPENCV_PREFIX:?build the Arch release with ci-build.sh}
    for module in core imgproc; do
        soname=libopencv_${module}.so.413
        install -m0644 "$prefix/lib/$soname" "$bundle/$soname"
    done
    for elf in "$bundle"/{recognize,libfacefast_native.so,libopencv_*.so.413}; do
        patchelf --set-rpath '$ORIGIN' "$elf"
        env -u LD_LIBRARY_PATH ldd "$elf" > "$work/linked"
        if grep -q 'not found' "$work/linked"; then cat "$work/linked"; exit 1; fi
        if awk -v here="$bundle/" '$1 ~ /^libopencv_/ && index($3,here)!=1 {bad=1} END {exit !bad}' "$work/linked"; then
            echo 'OpenCV resolved outside the private bundle' >&2; exit 1
        fi
    done
    cp -R "$prefix/share/licenses/opencv4" "$stage/usr/share/licenses/facelock/opencv4"
    cat > "$stage/.PKGINFO" <<INFO
pkgname = facelock
pkgbase = facelock
pkgver = $version-1
pkgdesc = On-demand infrared face recognition for local Linux screen lockers
url = https://github.com/Edson-Edwin/linux-face-unlock
builddate = $(date +%s)
packager = FaceLock maintainers
size = $(du -sb "$stage" | cut -f1)
arch = x86_64
license = BSL-1.0
license = Apache-2.0
optdepend = python-gobject: graphical setup
optdepend = gtk4: graphical setup
INFO
    for dep in curl bzip2 python sudo acl ca-certificates v4l-utils pam pambase glibc libgcc libstdc++ zlib; do
        echo "depend = $dep" >> "$stage/.PKGINFO"
    done
    cat > "$stage/.INSTALL" <<'SCRIPT'
pre_remove() {
    /usr/bin/python3 -I /usr/lib/facelock/restore-desktops.py && /usr/lib/facelock/stop-modes
}
SCRIPT
    (cd "$stage" && bsdtar --format=mtree --options='!all,use-set,type,uid,gid,mode,time,size,sha256' \
       --uid 0 --gid 0 -czf "$work/mtree" .PKGINFO .INSTALL etc usr)
    mv "$work/mtree" "$stage/.MTREE"
    (cd "$stage" && bsdtar --uid 0 --gid 0 --uname root --gname root --zstd \
        -cf "$release/facelock-arch-x86_64.pkg.tar.zst" .PKGINFO .INSTALL .MTREE etc usr)
    ;;
esac
