#!/usr/bin/env bash
# Resilience and security-contract checks on a single installed Secure Boot disk:
#   1. Live sshd contract: locked root password, ephemeral Ed25519 key accepted
#      via ssh.authorized_keys.root SMBIOS credential, wrong key rejected, and
#      only publickey auth offered (no password auth) over 127.0.0.1.
#   2. Mid-systemd-sysupdate recovery: interrupting a transfer with a truncated
#      HTTP response leaves the active slot healthy (bless=good/clean, failed=0)
#      and does not corrupt boot entries.
#   3. Hardware watchdog (i6300esb): module autoloads, /dev/watchdog0 exists,
#      RuntimeWatchdogUSec is 1min, and an un-petted watchdog reset recovers
#      cleanly on the next boot with failed=0.
#
# Usage: dogfood-resilience.sh <dir with the release set>
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
dir="$(realpath "${1:?usage: $0 <dir with the release set>}")"
# shellcheck disable=SC2012 # release file names have no odd characters
uki="$(ls "${dir}"/bluefin-server-[0-9]*.efi "${dir}"/bluefin-server-netboot_*.esp.raw 2>/dev/null | tail -n1 || true)"
[ -f "${uki}" ] || { echo "ERROR: no bluefin-server-<ver>.efi or netboot ESP in ${dir}" >&2; exit 1; }
ver="${uki##*/bluefin-server-}"; ver="${ver#netboot_}"; ver="${ver%.efi}"; ver="${ver%.esp.raw}"

export DOGFOOD_STATE="${DOGFOOD_STATE:-dist/dogfood-resilience}"
state="$(realpath -m "${DOGFOOD_STATE}")"
rm -rf "${state}"
mkdir -p "${state}/creds" "${state}/serve"

export DOGFOOD_PORT="${DOGFOOD_PORT:-8765}"
export DOGFOOD_STATE_DISK="${state}/disk.raw"
export DOGFOOD_VARS="${state}/vars.fd"
export DOGFOOD_BOOT=disk

echo "==> 1/4 install ${dir##*/} to disk"
truncate -s 16G "${state}/disk.raw"
cat > "${state}/install.probe" <<'EOF'
systemctl start run-bluefin-boot.mount
kernel="$(ls /run/bluefin/boot/EFI/Linux/bluefin-server-[0-9]*.efi)"
rc=0
systemd-sysinstall --erase=yes --confirm=no --variables=yes --reboot=no \
    --definitions=/run/bluefin/boot/bluefin/repart.d \
    --kernel="${kernel}" /dev/vdb > /run/sysinstall.log 2>&1 || rc=$?
echo "PROBE install=${rc}"
EOF
DOGFOOD_BOOT=netboot DOGFOOD_EXTRA_PROBE="${state}/install.probe" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${state}/1-install.log"
grep -q 'PROBE install=0' "${state}/1-install.log"

echo "==> 2/4 live sshd auth contract (key ok, wrong key & password refused)"
ssh-keygen -q -t ed25519 -N '' -f "${state}/good_key"
ssh-keygen -q -t ed25519 -N '' -f "${state}/bad_key"
cp "${state}/good_key.pub" "${state}/creds/ssh.authorized_keys.root"

cat > "${state}/sshd.probe" <<EOF
set +e
pw_state="\$(passwd -S root 2>&1 | cut -d' ' -f2)"
systemctl start sshd.service
for _ in \$(seq 30); do
    ss -tln | grep -q ':22 ' && break
    sleep 1
done
cat > /run/good_key <<'GOODKEY'
$(cat "${state}/good_key")
GOODKEY
cat > /run/bad_key <<'BADKEY'
$(cat "${state}/bad_key")
BADKEY
chmod 0600 /run/good_key /run/bad_key
ssh_opts=(-o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5)
ssh "\${ssh_opts[@]}" -i /run/good_key root@127.0.0.1 true >/run/ssh-good.log 2>&1
good_rc=\$?
ssh "\${ssh_opts[@]}" -i /run/bad_key root@127.0.0.1 true >/run/ssh-bad.log 2>&1
bad_rc=\$?
ssh "\${ssh_opts[@]}" -o PreferredAuthentications=none root@127.0.0.1 true >/run/ssh-pass.log 2>&1
pass_methods="\$(sed -n 's/.*Permission denied (\([^)]*\)).*/\1/p' /run/ssh-pass.log | head -n1)"
[ "\${good_rc}" = 0 ] || sed 's/^/PROBE-LOG ssh-good: /' /run/ssh-good.log 2>/dev/null || true
[ "\${pass_methods}" = publickey ] || sed 's/^/PROBE-LOG ssh-pass: /' /run/ssh-pass.log 2>/dev/null || true
rm -f /run/good_key /run/bad_key
echo "PROBE sshd=pw:\${pw_state} good:\${good_rc} bad:\${bad_rc} offered:\${pass_methods}"
EOF
DOGFOOD_CREDS="${state}/creds" DOGFOOD_EXTRA_PROBE="${state}/sshd.probe" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${state}/2-sshd.log"
grep -q 'PROBE sshd=pw:L good:0 bad:[1-9][0-9]* offered:publickey$' "${state}/2-sshd.log"
grep -q 'PROBE failed=0' "${state}/2-sshd.log"

echo "==> 3/4 interrupted systemd-sysupdate recovery"
# Serve a complete higher version matching the enabled transfers, but with
# truncated payloads whose bytes do not match SHA256SUMS. Disable manifest
# signature verification only in the temporary /etc/sysupdate.d overrides so
# sysupdate actually starts downloading a payload and aborts on checksum
# mismatch; the active slot must stay intact and blessed.
fake_ver="99.99.9999"
fake_usr_uuid="11111111-2222-4333-8444-555555555555"
fake_verity_uuid="66666666-7777-4888-9999-aaaaaaaaaaaa"
head -c 1M /dev/urandom > "${state}/full-payload"
sha256_full="$(sha256sum "${state}/full-payload" | cut -d' ' -f1)"
for f in "bluefin-server_${fake_ver}_${fake_usr_uuid}.usr.raw" \
         "bluefin-server_${fake_ver}_${fake_verity_uuid}.usr-verity.raw" \
         "bluefin-server-${fake_ver}.efi"; do
    head -c 512K "${state}/full-payload" > "${state}/serve/${f}"
    printf '%s *%s\n' "${sha256_full}" "${f}"
done > "${state}/serve/SHA256SUMS"

cat > "${state}/interrupt.probe" <<EOF
set +e
mkdir -p /etc/sysupdate.d
for f in /usr/lib/sysupdate.d/*.transfer; do
    sed -e 's|^Path=https://.*|Path=http://10.0.2.2:${DOGFOOD_PORT}/|' \\
        -e 's|^\[Transfer\]|&\nVerify=no|' "\${f}" > "/etc/sysupdate.d/\${f##*/}"
done
systemctl start --wait systemd-sysupdate.service
upd_rc=\$?
journalctl -b -o cat --no-pager -u systemd-sysupdate.service | tail -n 15 | sed 's/^/PROBE-LOG /'
systemctl reset-failed systemd-sysupdate.service >/dev/null 2>&1 || true
rm -rf /etc/sysupdate.d
echo "PROBE interrupt-rc=\${upd_rc}"
echo "PROBE interrupt-os=\$(. /usr/lib/os-release; echo "\${IMAGE_ID} \${IMAGE_VERSION}")"
echo "PROBE interrupt-bless=\$(/usr/lib/systemd/systemd-bless-boot status 2>/dev/null)"
EOF
DOGFOOD_SERVE_EXTRA="${state}/serve" DOGFOOD_EXTRA_PROBE="${state}/interrupt.probe" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${state}/3-interrupt.log"
grep -q 'PROBE interrupt-rc=[1-9][0-9]*' "${state}/3-interrupt.log"
# The payload itself was requested and served, so the failure is not a refused manifest.
grep -Eq "\"GET /bluefin-server[_-]${fake_ver}[^ ]* HTTP/1\.[01]\" 200 " "${dir}/dogfood-http.log"
grep -q "PROBE interrupt-os=bluefin-server ${ver}" "${state}/3-interrupt.log"
grep -qE 'PROBE interrupt-bless=(good|clean)' "${state}/3-interrupt.log"
grep -q 'PROBE failed=0' "${state}/3-interrupt.log"

echo "==> 4/4 hardware watchdog (i6300esb) autoload and live reset recovery"
cat > "${state}/watchdog.probe" <<'EOF'
set +e
drv="$(test -d /sys/module/i6300esb && echo loaded || echo missing)"
dev="$(test -c /dev/watchdog0 && echo present || echo missing)"
rt="$(systemctl show -P RuntimeWatchdogUSec 2>/dev/null)"
recovered=""
if [ ! -f /var/lib/dogfood-wdt-triggered ]; then
    echo "PROBE-LOG wdt=first-boot drv=${drv} dev=${dev} rt=${rt}"
    touch /var/lib/dogfood-wdt-triggered
    sync
    # Re-exec PID 1 with RuntimeWatchdogSec=0 (in tmpfs /run so boot #2 keeps
    # the real 1min config) so we can open /dev/watchdog0 directly, arm a 5s
    # timeout, and starve it to prove i6300esb really hardware-resets QEMU.
    mkdir -p /run/systemd/system.conf.d
    printf '[Manager]\nRuntimeWatchdogSec=0\n' > /run/systemd/system.conf.d/99-wdt-test.conf
    systemctl daemon-reexec
    sleep 3
    python3 - <<'PY'
import fcntl, os, struct, time
WDIOC_SETTIMEOUT = 0xC0045706
fd = os.open("/dev/watchdog0", os.O_WRONLY)
fcntl.ioctl(fd, WDIOC_SETTIMEOUT, struct.pack("I", 5))
os.write(fd, b"1")
time.sleep(60)
PY
    sleep 60
    recovered=no # still the first boot: the watchdog never reset the guest
fi
echo "PROBE watchdog=drv:${drv} dev:${dev} rt:${rt} recovered:${recovered:-yes}"
EOF
DOGFOOD_WATCHDOG=i6300esb \
    DOGFOOD_EXTRA_PROBE="${state}/watchdog.probe" \
    DOGFOOD_TIMEOUT="${DOGFOOD_WATCHDOG_TIMEOUT:-420}" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${state}/4-watchdog.log"
grep -q 'PROBE-LOG wdt=first-boot' "${state}/4-watchdog.log"
grep -q 'PROBE watchdog=drv:loaded dev:present rt:1min recovered:yes' "${state}/4-watchdog.log"
grep -q 'PROBE failed=0' "${state}/4-watchdog.log"

echo "PASS: resilience checks (sshd auth, interrupted sysupdate, i6300esb watchdog reset) verified"
