#!/usr/bin/env bash
# Advisory aarch64 diskless boot smoke under QEMU TCG + AAVMF.
#
# GitHub's hosted ubuntu-24.04-arm runners do not expose /dev/kvm, so this
# runs pure software emulation (TCG) with a generous timeout and stays
# non-blocking in build-aarch64.yml until measured runtime and stability
# justify graduating it to blocking.
#
#   bash scripts/ci/boot-smoke-aarch64.sh <dist-dir>
#   bash scripts/ci/boot-smoke-aarch64.sh --check-host-tools
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/dogfood-firmware.sh
source "${here}/../dogfood-firmware.sh"

host_tools=(qemu-system-aarch64 python3 base64 truncate realpath mktemp grep sed)

if [ "${1:-}" = "--check-host-tools" ]; then
    missing=0
    for t in "${host_tools[@]}"; do
        if ! command -v "${t}" >/dev/null 2>&1; then
            echo "ERROR: missing host tool: ${t}" >&2
            missing=1
        fi
    done
    exit "${missing}"
fi

dir="${1:?usage: $0 <dist-dir> | --check-host-tools}"
[ -d "${dir}" ] || { echo "ERROR: no such directory: ${dir}" >&2; exit 1; }
dir="$(realpath "${dir}")"

port="${DOGFOOD_PORT:-8765}"
mem="${DOGFOOD_MEM:-4096}"
boot_timeout="${BOOT_TIMEOUT:-1200}"
state="$(realpath -m "${DOGFOOD_STATE:-dist/boot-smoke-aarch64}")"
mkdir -p "${state}"

aavmf_code="${AAVMF_CODE:-}"
if [ -z "${aavmf_code}" ]; then
    aavmf_code="$(first_existing \
        /usr/share/AAVMF/AAVMF_CODE.no-secboot.fd \
        /usr/share/AAVMF/AAVMF_CODE.fd \
        /usr/share/edk2/aarch64/QEMU_EFI-pflash.raw \
        || { echo "ERROR: no AAVMF_CODE firmware found (set AAVMF_CODE)" >&2; exit 1; })"
fi
aavmf_vars="${AAVMF_VARS:-}"
if [ -z "${aavmf_vars}" ]; then
    aavmf_vars="$(first_existing \
        /usr/share/AAVMF/AAVMF_VARS.fd \
        /usr/share/edk2/aarch64/vars-template-pflash.raw \
        || { echo "ERROR: no AAVMF_VARS firmware found (set AAVMF_VARS)" >&2; exit 1; })"
fi

# shellcheck disable=SC2012 # release file names have no odd characters
image="$(ls "${dir}"/bluefin-server_[0-9]*.raw 2>/dev/null | head -n1)"
# shellcheck disable=SC2012 # release file names have no odd characters
esp="$(ls "${dir}"/bluefin-server-netboot_*.esp.raw 2>/dev/null | head -n1)"
[ -n "${image}" ] || { echo "ERROR: no bluefin-server_<ver>.raw in ${dir}" >&2; exit 1; }
[ -n "${esp}" ] || { echo "ERROR: no bluefin-server-netboot_<ver>.esp.raw in ${dir}" >&2; exit 1; }

ver="$(basename "${image}" .raw)"
ver="${ver#bluefin-server_}"

work="$(mktemp -d)"
http_pid=""
qemu_pid=""
cleanup() {
    [ -z "${qemu_pid}" ] || { kill "${qemu_pid}" 2>/dev/null || true; wait "${qemu_pid}" 2>/dev/null || true; }
    [ -z "${http_pid}" ] || { kill "${http_pid}" 2>/dev/null || true; wait "${http_pid}" 2>/dev/null || true; }
    if [ -f "${work}/serial.log" ]; then
        cp "${work}/serial.log" "${state}/serial.log" 2>/dev/null || true
    fi
    if [ -f "${work}/qemu.log" ]; then
        cp "${work}/qemu.log" "${state}/qemu.log" 2>/dev/null || true
    fi
    rm -rf "${work}"
}
trap cleanup EXIT

cp "${aavmf_vars}" "${work}/vars.fd"
cp "${esp}" "${work}/esp.raw"
(cd "${dir}" && exec python3 -m http.server --bind 127.0.0.1 "${port}" >"${work}/http.log" 2>&1) &
http_pid=$!

cred() { printf 'type=11,value=io.systemd.credential.binary:%s=%s' "$1" "$(base64 -w0 < "$2")"; }
countme_off="$(dogfood_countme_off "${work}/no-countme.conf")"

printf 'raw,machine,verify=signature,blockdev:rootdisk:http://10.0.2.2:%s/%s\n' "${port}" "$(basename "${image}")" > "${work}/import.pull"

cat > "${work}/smoke.probe" <<'EOF'
echo "PROBE os=$(. /usr/lib/os-release; echo "${IMAGE_ID} ${IMAGE_VERSION}")"
echo "PROBE arch=$(uname -m)"
echo "PROBE kernel=$(uname -r)"
echo "PROBE sysupdate-transfers=$(ls /usr/lib/sysupdate.d/*.transfer 2>/dev/null | wc -l)"
echo "PROBE failed=$(systemctl --failed --no-legend | wc -l)"
echo "PROBE ok"
systemctl poweroff --no-block 2>/dev/null || poweroff -f 2>/dev/null || true
EOF

cat > "${work}/smoke.service" <<'EOF'
[Unit]
Description=aarch64 TCG boot smoke probe
After=multi-user.target
[Service]
Type=oneshot
ImportCredential=dogfood.probe
TimeoutStartSec=infinity
StandardOutput=journal+console
StandardError=journal+console
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/dogfood.probe
[Install]
WantedBy=multi-user.target
EOF

echo "Serving ${dir} on :${port}; aarch64 TCG boot smoke of ${ver} (timeout ${boot_timeout}s)"
started=${SECONDS}
qemu-system-aarch64 \
    -machine virt -cpu max -accel tcg -m "${mem}" -smp 2 \
    -drive "if=pflash,format=raw,unit=0,readonly=on,file=${aavmf_code}" \
    -drive "if=pflash,format=raw,unit=1,file=${work}/vars.fd" \
    -drive "if=virtio,format=raw,file=${work}/esp.raw" \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0,romfile= \
    -smbios "$(cred systemd.unit-dropin.projectbluefin-countme.service "${countme_off}")" \
    -smbios "$(cred import.pull "${work}/import.pull")" \
    -smbios "$(cred dogfood.probe "${work}/smoke.probe")" \
    -smbios "$(cred systemd.extra-unit.dogfood-probe.service "${work}/smoke.service")" \
    -display none -monitor none \
    -serial "file:${work}/serial.log" </dev/null >"${work}/qemu.log" 2>&1 &
qemu_pid=$!

# The probe logs through journald (StandardOutput=journal+console), so its lines
# reach the console as "[   72.1] bash[123]: PROBE ok\r": never anchor on them.
deadline=$(( $(date +%s) + boot_timeout ))
while [ "$(date +%s)" -lt "${deadline}" ]; do
    if [ -f "${work}/serial.log" ] && grep -aq 'PROBE ok' "${work}/serial.log"; then
        break
    fi
    if [ -f "${work}/serial.log" ] && [ "$(grep -ac 'BOOT FAILED' "${work}/serial.log" 2>/dev/null || true)" -ge 2 ]; then
        break
    fi
    if ! kill -0 "${qemu_pid}" 2>/dev/null; then
        break
    fi
    sleep 5
done

elapsed=$((SECONDS - started))
echo "aarch64 TCG boot smoke ran for ${elapsed}s"
if [ -f "${work}/serial.log" ]; then
    grep -aoE 'PROBE .*' "${work}/serial.log" || true
fi

if [ ! -f "${work}/serial.log" ] || ! grep -aq 'PROBE ok' "${work}/serial.log"; then
    echo "ERROR: aarch64 boot smoke did not reach PROBE ok within ${elapsed}s (serial log: ${state}/serial.log)" >&2
    if [ -s "${work}/qemu.log" ]; then
        echo "--- qemu.log ---" >&2
        tail -n 40 "${work}/qemu.log" >&2
    fi
    if [ -s "${work}/serial.log" ]; then
        echo "--- serial.log ---" >&2
        tail -n 40 "${work}/serial.log" >&2
    fi
    exit 1
fi
if grep -aq 'PROBE failed=[1-9]' "${work}/serial.log"; then
    echo "ERROR: aarch64 boot smoke reported failed systemd units (serial log: ${state}/serial.log)" >&2
    exit 1
fi
echo "PASS: aarch64 TCG boot smoke (${ver}) in ${elapsed}s"
