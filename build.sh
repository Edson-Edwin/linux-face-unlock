#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ $(uname -s) != Linux ]]; then
    echo "FaceLock requires Linux and a V4L2 camera." >&2
    exit 1
fi
if [[ ! -f vendor/dlib/dlib/CMakeLists.txt ]]; then
    echo "Run git submodule update --init first." >&2
    exit 1
fi
case "$#" in
    0) mode=standalone ;;
    1) case "$1" in
        --howdy) mode=howdy ;;
        --help|-h) echo 'Usage: ./build.sh [--howdy]'; exit 0 ;;
        *) echo 'Usage: ./build.sh [--howdy]' >&2; exit 2 ;;
    esac ;;
    *) echo 'Usage: ./build.sh [--howdy]' >&2; exit 2 ;;
esac

export FACE_BUILD_MODE="$mode"
if [[ $mode == standalone ]]; then
    export FACE_CONFIG=/etc/facelock/config.ini
    export FACE_MODELS_DIR=/var/lib/facelock/models
    export FACE_DLIB_DIR=/usr/local/share/facelock/weights
else
    export FACE_CONFIG="${FACE_CONFIG:-/usr/local/etc/howdy/config.ini}"
    export FACE_MODELS_DIR="${FACE_MODELS_DIR:-/usr/local/etc/howdy/models}"
    export FACE_DLIB_DIR="${FACE_DLIB_DIR:-/usr/local/share/dlib-data}"
fi
for path in "$FACE_CONFIG" "$FACE_MODELS_DIR" "$FACE_DLIB_DIR"; do
    [[ $path == /* ]] || { echo 'Recognition paths must be absolute.' >&2; exit 2; }
done
# Package only the native engine built here and its sibling detector.
unset FACE_NATIVE_DIR FACE_HOG_PATH

./native/build.sh
cargo build --manifest-path controller/Cargo.toml --locked --release --features native -j1
cargo build --manifest-path tools/fetch-weights/Cargo.toml --locked --release -j1
mkdir -p dist
install -m755 tools/fetch-weights/target/release/facelock-fetch-weights dist/
install -m755 controller/target/release/howdy-native dist/recognize
native/build/export_hog dist/frontal_face_detector.dat
install -m755 native/build/libfacefast_native.so dist/libfacefast_native.so
python3 - "$mode" <<'PYTHON'
import json
import os
import sys
from pathlib import Path

paths = {"config": os.environ["FACE_CONFIG"], "models": os.environ["FACE_MODELS_DIR"],
         "weights": os.environ["FACE_DLIB_DIR"], "mode": sys.argv[1]}
Path("dist/paths.json").write_text(json.dumps(paths, indent=2) + "\n")
PYTHON
