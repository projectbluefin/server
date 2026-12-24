#!/usr/bin/env bash
# Stable-contract live upgrade check in QEMU with Secure Boot:
#   1. boot <stable-dir> diskless and install to a blank 16G disk
#   2. boot the installed <stable-dir> disk and run systemd-sysupdate against
#      <testing-dir> over HTTP (Verify=yes against the installed keyring)
#   3. boot the updated <testing-dir> disk and assert only the stable contract:
#      matching IMAGE_VERSION, blessed boot, and zero failed units
#
# Unlike scripts/dogfood-install.sh, this script intentionally avoids
# evolving testing-branch feature probes so new checks added on main never
# deadlock promotion of an older stable baseline.
#
# Usage: dogfood-upgrade.sh <stable-dir> <testing-dir>
# Environment:
#   DOGFOOD_PORT   HTTP port for the built-in server (default 8765)
#   DOGFOOD_STATE  working directory for disk, vars and logs (default dist/dogfood-upgrade)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
stable="$(realpath "${1:?usage: $0 <stable-dir> <testing-dir>}")"
testing="$(realpath "${2:?usage: $0 <stable-dir> <testing-dir>}")"
state="$(realpath "${DOGFOOD_STATE:-dist/dogfood-upgrade}")"
rm -rf "${state}"
mkdir -p "${state}"
truncate -s 16G "${state}/disk.raw"

export DOGFOOD_PORT="${DOGFOOD_PORT:-8765}"
export DOGFOOD_STATE_DISK="${state}/disk.raw"
export DOGFOOD_VARS="${state}/vars.fd"
run() { DOGFOOD_EXTRA_PROBE="$2" bash "${here}/dogfood-diskless.sh" "$1" --check; }

cat > "${state}/install.probe" <<'EOF'
systemctl start run-bluefin-boot.mount
kernel="$(ls /run/bluefin/boot/EFI/Linux/bluefin-server-[0-9]*.efi)"
rc=0
systemd-sysinstall --erase=yes --confirm=no --variables=yes --reboot=no \
    --definitions=/run/bluefin/boot/bluefin/repart.d \
    --kernel="${kernel}" /dev/vdb > /run/sysinstall.log 2>&1 || rc=$?
echo "PROBE install=${rc}"
tail -n 15 /run/sysinstall.log | sed 's/^/PROBE-LOG /'
EOF

cat > "${state}/update.probe" <<'EOF'
mkdir -p /etc/sysupdate.d
override_rc=0
for f in /usr/lib/sysupdate.d/*.transfer; do
    sed -e 's|^Path=https://.*|Path=http://10.0.2.2:@DOGFOOD_PORT@/|' \
        "${f}" > "/etc/sysupdate.d/${f##*/}" || override_rc=$?
done
override_count="$(ls /etc/sysupdate.d/*.transfer 2>/dev/null | wc -l)"
echo "PROBE override=${override_rc} count=${override_count}"
rc=0
if [ "${override_rc}" -eq 0 ] && [ "${override_count}" -gt 0 ]; then
    systemctl start --wait systemd-sysupdate.service || rc=$?
else
    rc=1
fi
echo "PROBE update=${rc}"
journalctl -b -o cat --no-pager -u systemd-sysupdate.service | tail -n 20 | sed 's/^/PROBE-LOG /'
EOF
sed -i "s|@DOGFOOD_PORT@|${DOGFOOD_PORT}|g" "${state}/update.probe"

cat > "${state}/verify.probe" <<'EOF'
systemctl start boot-complete.target 2>/dev/null || true
echo "PROBE os=$(. /usr/lib/os-release; echo "${IMAGE_ID} ${IMAGE_VERSION}")"
echo "PROBE bless=$(/usr/lib/systemd/systemd-bless-boot status 2>/dev/null)"
echo "PROBE failed=$(systemctl --failed --no-legend --plain | wc -l)"
EOF

echo "==> 1/3 diskless install of $(basename "${stable}")"
run "${stable}" "${state}/install.probe" | tee "${state}/1-install.log"
grep -q 'PROBE install=0' "${state}/1-install.log"

echo "==> 2/3 systemd-sysupdate stable -> $(basename "${testing}")"
DOGFOOD_TIMEOUT="${DOGFOOD_UPDATE_TIMEOUT:-900}" DOGFOOD_BOOT=disk run "${testing}" "${state}/update.probe" | tee "${state}/2-update.log"
grep -q 'PROBE override=0 count=[1-9]' "${state}/2-update.log"
grep -q 'PROBE update=0' "${state}/2-update.log"

echo "==> 3/3 boot updated $(basename "${testing}")"
# shellcheck disable=SC2012 # release file names have no odd characters
new_ver="$(ls "${testing}"/bluefin-server-[0-9]*.efi | sed -n 's|.*/bluefin-server-\(.*\)\.efi$|\1|p')"
DOGFOOD_BOOT=disk run "${testing}" "${state}/verify.probe" | tee "${state}/3-verify.log"
grep -q "PROBE os=bluefin-server ${new_ver}" "${state}/3-verify.log"
grep -q 'PROBE bless=good' "${state}/3-verify.log"
grep -q 'PROBE failed=0' "${state}/3-verify.log"

echo "PASS: live upgrade stable -> ${new_ver} verified"
