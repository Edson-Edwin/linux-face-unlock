#!/usr/bin/env bash
# Build only the two OpenCV 4 modules used by FaceLock in Arch release CI.
set -euo pipefail
prefix=${1:?install prefix required}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
# Annotated upstream 4.13.0 release, peeled to this immutable commit.
revision=fe38fc608f6acb8b68953438a62305d8318f4fcd
git -C "$work" init -q source
git -C "$work/source" fetch --quiet --depth=1 https://github.com/opencv/opencv.git "$revision"
git -C "$work/source" checkout --quiet --detach FETCH_HEAD
[[ $(git -C "$work/source" rev-parse HEAD) == "$revision" ]]
cmake -G Ninja -S "$work/source" -B "$work/build" \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" -DOPENCV_LIB_INSTALL_PATH=lib \
    -DBUILD_LIST=core,imgproc -DBUILD_SHARED_LIBS=ON -DBUILD_TESTS=OFF \
    -DBUILD_PERF_TESTS=OFF -DBUILD_EXAMPLES=OFF -DBUILD_opencv_apps=OFF \
    -DWITH_IPP=OFF -DWITH_ITT=OFF -DWITH_OPENCL=OFF -DWITH_TBB=OFF \
    -DWITH_LAPACK=OFF -DWITH_EIGEN=OFF -DWITH_OPENEXR=OFF -DWITH_FFMPEG=OFF \
    -DWITH_GSTREAMER=OFF -DWITH_V4L=OFF -DWITH_GTK=OFF -DWITH_VTK=OFF \
    -DWITH_JPEG=OFF -DWITH_PNG=OFF -DWITH_TIFF=OFF -DWITH_WEBP=OFF \
    -DWITH_OPENJPEG=OFF -DWITH_JASPER=OFF -DWITH_PROTOBUF=OFF \
    -DCPU_BASELINE=SSE2 -DCPU_DISPATCH=
cmake --build "$work/build" --parallel 2
cmake --install "$work/build" --strip
install -Dm644 "$work/source/LICENSE" "$prefix/share/licenses/opencv4/LICENSE"
