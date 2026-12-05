#!/usr/bin/env bash
# Optional Linux integration test using a private software TPM and credentials service.
# Run as an ordinary user with subordinate UID mappings, bwrap and the TPM2 tools.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
root=$PWD
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
cargo test --offline --locked --manifest-path controller/Cargo.toml --features native --bin howdy-native \
    --no-run --message-format=json > "$fixture/build.json"
testbin=$(python3 -c 'import json,sys; print(next(e["executable"] for e in map(json.loads,open(sys.argv[1])) if e.get("executable")))' "$fixture/build.json")
# Inject only the virtual device choice. Production always invokes /usr/bin/systemd-creds.
cat > "$fixture/creds" <<'EOF'
#!/bin/sh
if [ "$(id -u)" = 0 ]; then
    exec /run/facelock-test/real-creds --tpm2-device=swtpm:path=/run/facelock-test/tpm "$@"
fi
exec /run/facelock-test/real-creds "$@"
EOF
chmod 0755 "$fixture/creds"
unshare --user --map-auto --map-root-user bwrap --cap-add ALL --unshare-pid --unshare-net \
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
    --ro-bind /etc /etc --dev /dev --proc /proc --tmpfs /sys --tmpfs /tmp --tmpfs /var \
    --dir /var/lib/systemd --tmpfs /run --dir /run/systemd --dir /run/facelock-test \
    --ro-bind "$root/enrollment/template_store.py" /run/facelock-test/template_store.py \
    --ro-bind "$testbin" /run/facelock-test/testbin \
    --ro-bind /usr/bin/systemd-creds /run/facelock-test/real-creds \
    --ro-bind "$fixture/creds" /usr/bin/systemd-creds \
    --chdir /run/facelock-test -- /bin/bash -se <<'TEST'
set -eu -o pipefail
fixture=/run/facelock-test
mkdir -m 700 state
swtpm socket --tpm2 --tpmstate dir="$fixture/state" --server type=unixio,path="$fixture/tpm" \
    --ctrl type=unixio,path="$fixture/tpm.ctrl" --flags not-need-init,startup-clear --pid file="$fixture/pid" --daemon
export TPM2TOOLS_TCTI=swtpm:path="$fixture/tpm"
# Give PCR7 a nonzero initial value like measured boot firmware would.
tpm2_pcrextend "7:sha256=$(printf '1%.0s' {1..64})"
systemd-creds setup
systemd-socket-activate --accept --fdname=varlink -E SYSTEMD_TPM2_DEVICE="$TPM2TOOLS_TCTI" \
    -l /run/systemd/io.systemd.Credentials "$fixture/real-creds" > /tmp/service.log 2>&1 &
broker=$!
trap 'kill "$broker" "$(cat "$fixture/pid")" || true' EXIT
for i in {1..40}; do [[ -S /run/systemd/io.systemd.Credentials ]] && break; sleep 0.05; done
chmod 666 /run/systemd/io.systemd.Credentials
python3 - <<'PY'
import os, pwd
from pathlib import Path
from template_store import protect_existing
p = Path("enrollment")
p.write_bytes(b"[synthetic enrollment]")
p.chmod(0o600)
uid = pwd.getpwnam("nobody").pw_uid
assert protect_existing(p, uid)
assert not protect_existing(p, uid)
assert b"synthetic enrollment" not in p.read_bytes()
PY
check=(./testbin --exact protected_template::tests::disposable_tpm_template --ignored)
"${check[@]}"
setpriv --reuid=nobody --regid="$(id -g nobody)" --clear-groups "${check[@]}"
tpm2_pcrextend "7:sha256=$(printf '2%.0s' {1..64})"
EXPECT_DENIAL=1 "${check[@]}"
echo "PASS: same-account and root decryption, verified migration, PCR mismatch denial"
TEST
