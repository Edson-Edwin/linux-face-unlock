#!/usr/bin/env bash
# Build in the official target distribution. Run from its mounted checkout.
set -euo pipefail
distro=${1:?distribution required}
version=${2:?distribution version required}
: "${FACELOCK_VERSION:?release version required}"
[[ "$FACELOCK_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
    echo 'Expected a three-part numeric release version.' >&2; exit 2;
}
source /etc/os-release
if [[ $ID != "$distro" || ( $ID != arch && ${VERSION_ID:-} != "$version" ) ]]; then
    echo "Wrong build container for $distro $version" >&2; exit 2
fi
case "$distro" in
    debian|ubuntu)
        export DEBIAN_FRONTEND=noninteractive
        apt-get -o Acquire::Retries=3 update
        apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
            build-essential cmake pkg-config ca-certificates python3 libopencv-dev \
            libpam0g-dev dpkg-dev libdpkg-perl
        ;;
    fedora)
        dnf -y --setopt=install_weak_deps=False install \
            gcc gcc-c++ make cmake pkgconf-pkg-config ca-certificates python3 \
            opencv-devel kernel-headers pam-devel rpm-build tar gzip findutils
        ;;
    arch)
        pacman -Syu --needed --noconfirm \
            base-devel cmake pkgconf ca-certificates python linux-api-headers pam \
            libarchive zstd git ninja patchelf zlib
        export FACELOCK_OPENCV_PREFIX=/opt/facelock-opencv4
        packaging/arch-opencv.sh "$FACELOCK_OPENCV_PREFIX"
        export CMAKE_PREFIX_PATH="$FACELOCK_OPENCV_PREFIX"
        export RUSTFLAGS="-L native=$FACELOCK_OPENCV_PREFIX/lib"
        export LD_LIBRARY_PATH="$FACELOCK_OPENCV_PREFIX/lib"
        ;;
    *) echo "Unknown build distribution: $distro" >&2; exit 2 ;;
esac
# The host mounts the official Rust toolchain read-only. All target linking and
# compilation use this container's C compiler, system headers and libraries.
export PATH="/opt/rust/bin:$PATH"
export FACELOCK_CPU=generic
rustc --version
cargo --version
./build.sh
cargo test --locked --manifest-path controller/Cargo.toml --lib
cargo test --locked --manifest-path controller/Cargo.toml --features native --bin howdy-native
packaging/build-package.sh "$distro" "$version"
