#!/usr/bin/env sh
# Called during final package removal while its unit files are still installed.
set -eu
test -d /run/systemd/system || exit 0
command -v systemctl >/dev/null || exit 0
for profile in persistent ondemand; do
    for suffix in socket service; do
        unit="facelock-models@$profile.$suffix"
        if systemctl is-enabled --quiet "$unit"; then
            systemctl disable --no-reload "$unit"
        fi
        if systemctl is-active --quiet "$unit"; then
            systemctl stop "$unit"
        fi
    done
done
