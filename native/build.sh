#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "$0")" && pwd)"
case "${FACELOCK_CPU:-auto}" in
    auto)
        avx=OFF
        if [[ $(uname -m) == x86_64 ]] && grep -qw avx /proc/cpuinfo; then
            avx=ON
        fi
        ;;
    generic) avx=OFF ;;
    *) echo 'FACELOCK_CPU accepts auto or generic.' >&2; exit 2 ;;
esac
cmake -S "$root" -B "$root/build" -DCMAKE_BUILD_TYPE=Release -DFACELOCK_AVX="$avx"
cmake --build "$root/build" --parallel 1
