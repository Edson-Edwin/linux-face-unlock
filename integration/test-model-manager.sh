#!/usr/bin/env bash
# Exercise the shipped units in a disposable Fedora systemd container built
# with a standalone worker, public weights and a synthetic config. No camera or
# user enrollments. This script replaces the *container's* test binary once.
set -euo pipefail
[[ $(id -u) == 0 && -f /run/facelock-disposable-fixture ]] || {
    echo "Requires an explicitly marked disposable model-service test fixture." >&2; exit 2;
}
systemd-detect-virt --container --quiet
worker=/usr/lib/facelock/recognize
name=synthetic-model-service-test
[[ ! -e /var/lib/facelock/models/$name.dat ]]
attempt_missing() {
    local code=0
    "$worker" "$name" "$$" || code=$?
    [[ $code == 10 ]]
}
persistent=facelock-models@persistent
ondemand=facelock-models@ondemand
systemctl start "$persistent.service"
systemctl is-active "$persistent.service" "$persistent.socket"
attempt_missing
old_pid=$(systemctl show --value -p MainPID "$persistent.service")
cp --preserve=all -- "$worker" "$worker.upgrade-test"
mv -fT -- "$worker.upgrade-test" "$worker"
attempt_missing
new_pid=$(systemctl show --value -p MainPID "$persistent.service")
[[ $old_pid != "$new_pid" && $new_pid != 0 ]]
systemctl stop "$persistent.socket" "$persistent.service"
[[ ! -e /run/facelock-models-persistent.sock ]]
systemctl start "$ondemand.socket"
[[ $(systemctl is-active "$ondemand.service") == inactive ]]
attempt_missing
systemctl is-active "$ondemand.service"
sleep 31
[[ $(systemctl is-active "$ondemand.service") == inactive ]]
systemctl is-active "$ondemand.socket"
attempt_missing
systemctl is-active "$ondemand.service"
systemctl stop "$ondemand.socket" "$ondemand.service"
echo "PASS readiness, same-request upgrade handover, idle exit and reactivation"
