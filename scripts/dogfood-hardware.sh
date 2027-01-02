#!/usr/bin/env bash
# Offline QEMU check of the hardware/firmware sysexts on a single installed
# Secure Boot disk (no GPU required in QEMU):
#   - amd-gpu, intel-gpu, firmware-server-nic, and drbd sysexts merge cleanly
#   - each extension-release matches the booted image version and architecture
#   - amd-gpu (amdgpu, amdxdna) and intel-gpu (xe, intel_vpu) modules are
#     signed (sha512) and load units succeed with zero signature/symbol errors
#   - drbd (drbd, drbd_transport_tcp) modules are signed (sha512), load with
#     usermode_helper=disabled, and report DRBD 9 in /proc/drbd
#   - amd-gpu ships libamd_smi.so, libdrm_amdgpu.so.1, amd-smi CLI, and
#     /usr/lib/firmware/{amdgpu,amdnpu}
#   - intel-gpu ships /usr/lib/firmware/{i915,xe,intel/vpu}
#   - firmware-server-nic ships all curated server NIC firmware
#     directories/blobs and runs firmware-server-nic-rebind.service cleanly
#   - unmerging all 4 sysexts succeeds with zero failed units
#
# With --with-nvidia (or DOGFOOD_HARDWARE_INCLUDE_NVIDIA=1), also delegates
# to scripts/dogfood-nvidia.sh for every nvidia-open-*_<ver>.raw.zst in <dir>.
#
# Usage: dogfood-hardware.sh <dir with the release set> [--with-nvidia]
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
with_nvidia="${DOGFOOD_HARDWARE_INCLUDE_NVIDIA:-0}"
dir=""
for arg in "$@"; do
    case "${arg}" in
        --with-nvidia) with_nvidia=1 ;;
        -h|--help)
            echo "usage: $0 <dir> [--with-nvidia]"
            exit 0
            ;;
        -*)
            echo "ERROR: unknown option: ${arg}" >&2
            exit 2
            ;;
        *)
            [ -z "${dir}" ] || { echo "ERROR: unexpected argument: ${arg}" >&2; exit 2; }
            dir="$(realpath "${arg}")"
            ;;
    esac
done
[ -n "${dir}" ] || { echo "usage: $0 <dir> [--with-nvidia]" >&2; exit 2; }

# shellcheck disable=SC2012 # release file names have no odd characters
uki="$(ls "${dir}"/bluefin-server-[0-9]*.efi "${dir}"/bluefin-server-netboot_*.esp.raw 2>/dev/null | tail -n1 || true)"
[ -f "${uki}" ] || { echo "ERROR: no bluefin-server-<ver>.efi or netboot ESP in ${dir}" >&2; exit 1; }
ver="${uki##*/bluefin-server-}"; ver="${ver#netboot_}"; ver="${ver%.efi}"; ver="${ver%.esp.raw}"

sysexts=(amd-gpu intel-gpu firmware-server-nic drbd)
export DOGFOOD_STATE="${DOGFOOD_STATE:-dist/dogfood-hardware}"
state="$(realpath -m "${DOGFOOD_STATE}")"

echo "==> 1/2 install ${dir##*/} to disk"
bash "${here}/dogfood-install.sh" "${dir}"

export DOGFOOD_PORT="${DOGFOOD_PORT:-8765}"
export DOGFOOD_STATE_DISK="${state}/disk.raw"
export DOGFOOD_VARS="${state}/vars.fd"
export DOGFOOD_BOOT=disk

mkdir -p "${state}/serve"
for s in "${sysexts[@]}"; do
    src="${dir}/${s}_${ver}.raw.zst"
    [ -f "${src}" ] || { echo "ERROR: missing ${src}" >&2; exit 1; }
    ln -sf "${src}" "${state}/serve/${s}_${ver}.raw.zst"
done

cat > "${state}/hardware.probe" <<EOF
ver="${ver}"
port="${DOGFOOD_PORT}"
set +e

# 1. Fetch and merge all 4 image-locked hardware sysexts.
mkdir -p /var/lib/extensions
fetch_ok=1
for s in amd-gpu intel-gpu firmware-server-nic drbd; do
    if ! curl -sSf "http://10.0.2.2:\${port}/\${s}_\${ver}.raw.zst" | zstd -dq -o "/var/lib/extensions/\${s}_\${ver}.raw"; then
        echo "PROBE-LOG fetch failed: \${s}"
        fetch_ok=0
    fi
done
systemd-sysext refresh
systemctl daemon-reload
merged_count=0
for s in amd-gpu intel-gpu firmware-server-nic drbd; do
    [ -e "/usr/lib/extension-release.d/extension-release.\${s}_\${ver}" ] && merged_count=\$((merged_count + 1))
done
echo "PROBE hw-merged=fetch:\${fetch_ok} count:\${merged_count}/4"

# 2. Verify extension-release metadata for each sysext.
echo "PROBE amd-release=\$(tr '\n' ' ' < "/usr/lib/extension-release.d/extension-release.amd-gpu_\${ver}")"
echo "PROBE intel-release=\$(tr '\n' ' ' < "/usr/lib/extension-release.d/extension-release.intel-gpu_\${ver}")"
echo "PROBE nic-release=\$(tr '\n' ' ' < "/usr/lib/extension-release.d/extension-release.firmware-server-nic_\${ver}")"
echo "PROBE drbd-release=\$(tr '\n' ' ' < "/usr/lib/extension-release.d/extension-release.drbd_\${ver}")"

# 3. Verify module signatures via bluefin-sysext-modules --basedir.
kmods="\$(/usr/libexec/bluefin-sysext-modules --basedir 2>/dev/null)"
echo "PROBE amd-sig=\$(for m in amdgpu amdxdna; do modinfo -b "\${kmods}" -F sig_hashalgo "\${m}"; done | tr '\n' ' ')"
echo "PROBE intel-sig=\$(for m in xe intel_vpu; do modinfo -b "\${kmods}" -F sig_hashalgo "\${m}"; done | tr '\n' ' ')"
echo "PROBE drbd-sig=\$(for m in drbd drbd_transport_tcp; do modinfo -b "\${kmods}" -F sig_hashalgo "\${m}"; done | tr '\n' ' ')"

# 4. Start and inspect the sysext units.
systemctl start amd-gpu-ldconfig.service amd-gpu-load.service intel-gpu-load.service firmware-server-nic-rebind.service drbd-load-module.service
for _ in \$(seq 30); do
    if ! systemctl list-jobs --no-legend | grep -qE 'amd-gpu-|intel-gpu-|firmware-server-nic-|drbd-'; then
        break
    fi
    sleep 1
done
echo "PROBE amd-load=\$(systemctl show -P Result amd-gpu-load.service) \$(systemctl show -P ActiveState amd-gpu-load.service)"
echo "PROBE amd-ldconfig=\$(systemctl show -P Result amd-gpu-ldconfig.service) \$(systemctl show -P ActiveState amd-gpu-ldconfig.service)"
echo "PROBE intel-load=\$(systemctl show -P Result intel-gpu-load.service) \$(systemctl show -P ActiveState intel-gpu-load.service)"
echo "PROBE nic-rebind=\$(systemctl show -P Result firmware-server-nic-rebind.service) \$(systemctl show -P ActiveState firmware-server-nic-rebind.service)"
echo "PROBE drbd-load=\$(systemctl show -P Result drbd-load-module.service) \$(systemctl show -P ActiveState drbd-load-module.service)"
echo "PROBE drbd-helper=\$(cat /sys/module/drbd/parameters/usermode_helper 2>/dev/null || echo missing)"
echo "PROBE drbd-ver=\$(head -n1 /proc/drbd 2>/dev/null || echo missing)"
echo "PROBE sig-rejected=\$(journalctl -k -b -o cat --no-pager | grep -ciE 'module verification failed|key was rejected|unsigned module|required key not available|unknown symbol')"

# 5. Verify amd-gpu userspace libraries and amd-smi wrapper/CLI.
lib_smi="\$(ldconfig -p | grep -c 'libamd_smi\.so')"
lib_drm="\$(ldconfig -p | grep -c 'libdrm_amdgpu\.so\.1 ')"
echo "PROBE amd-libs=smi:\${lib_smi} drm:\${lib_drm}"
amd_smi_ok=fail
if [ -x /usr/bin/amd-smi ] \
    && [ -f /usr/share/libdrm/amdgpu.ids ] \
    && python3 -c 'import sys; sys.path.append("/usr/share/amd_smi"); from amdsmi import amdsmi_interface; print(amdsmi_interface.amdsmi_get_lib_version())' >/tmp/amdsmi.log 2>&1; then
    # amd-smi initializes libamd_smi even for --help and prints "Unable to
    # detect any GPU devices" in QEMU (no GPU), so verify the CLI binary loads
    # cleanly without Python/symbol/amdgpu.ids errors.
    /usr/bin/amd-smi --help >>/tmp/amdsmi.log 2>&1 || true
    if grep -q 'AMDSMI Tool:' /tmp/amdsmi.log && ! grep -qE 'Traceback|ModuleNotFoundError|AttributeError|amdgpu\.ids' /tmp/amdsmi.log; then
        amd_smi_ok=ok
    fi
fi
if [ "\${amd_smi_ok}" != ok ]; then
    sed 's/^/PROBE-LOG amd-smi: /' /tmp/amdsmi.log 2>/dev/null || true
fi
rm -f /tmp/amdsmi.log
echo "PROBE amd-smi=\${amd_smi_ok}"

# 6. Verify curated firmware trees are present and non-empty.
check_fw_dirs() {
    local ok=1 d
    for d in "\$@"; do
        if [ ! -d "/usr/lib/firmware/\${d}" ] || [ -z "\$(ls -A "/usr/lib/firmware/\${d}" 2>/dev/null)" ]; then
            echo "PROBE-LOG missing or empty firmware dir: \${d}"
            ok=0
        fi
    done
    echo "\${ok}"
}
echo "PROBE amd-fw=\$(check_fw_dirs amdgpu amdnpu)"
echo "PROBE intel-fw=\$(check_fw_dirs i915 xe intel/vpu)"
check_nic_fw() {
    local ok
    ok="\$(check_fw_dirs rtl_nic intel/ice bnx2 bnx2x qed tigon cxgb4 netronome)"
    if [ -e /usr/lib/firmware/amd ]; then
        echo "PROBE-LOG unexpected AMD SEV firmware dir in /usr/lib/firmware/amd"
        ok=0
    fi
    for pat in '/usr/lib/firmware/phanfw.bin*' '/usr/lib/firmware/myri10ge_*.dat*'; do
        matched=0
        for f in \${pat}; do
            [ -e "\${f}" ] || [ -L "\${f}" ] || continue
            matched=1
            break
        done
        if [ "\${matched}" -eq 0 ]; then
            echo "PROBE-LOG missing firmware matching \${pat}"
            ok=0
        fi
    done
    echo "\${ok}"
}
echo "PROBE nic-fw=\$(check_nic_fw)"

# 7. Clean teardown and unmerge.
rm -f /var/lib/extensions/amd-gpu_*.raw /var/lib/extensions/intel-gpu_*.raw /var/lib/extensions/firmware-server-nic_*.raw /var/lib/extensions/drbd_*.raw
systemd-sysext refresh
left=0
for s in amd-gpu intel-gpu firmware-server-nic drbd; do
    [ -e "/usr/lib/extension-release.d/extension-release.\${s}_\${ver}" ] && left=\$((left + 1))
done
echo "PROBE unmerge=left:\${left}"
EOF

echo "==> 2/2 boot installed disk, merge and verify amd-gpu, intel-gpu, firmware-server-nic, drbd"
log="${state}/2-hardware.log"
DOGFOOD_SERVE_EXTRA="${state}/serve" DOGFOOD_EXTRA_PROBE="${state}/hardware.probe" \
DOGFOOD_TIMEOUT="${DOGFOOD_TIMEOUT:-900}" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${log}"

rc=0
check() { grep -qE "$@" "${log}" || { echo "FAIL: no match in ${log}: ${*: -1}" >&2; rc=1; }; }
check 'PROBE hw-merged=fetch:1 count:4/4'
check "PROBE amd-release=NAME=amd-gpu ID=bluefin-server EXTENSION_RELOAD_MANAGER=1 VERSION_ID=${ver} ARCHITECTURE=x86-64 "
check "PROBE intel-release=NAME=intel-gpu ID=bluefin-server EXTENSION_RELOAD_MANAGER=1 VERSION_ID=${ver} ARCHITECTURE=x86-64 "
check "PROBE nic-release=NAME=firmware-server-nic ID=bluefin-server EXTENSION_RELOAD_MANAGER=1 VERSION_ID=${ver} ARCHITECTURE=x86-64 "
check "PROBE drbd-release=NAME=drbd ID=bluefin-server EXTENSION_RELOAD_MANAGER=1 VERSION_ID=${ver} ARCHITECTURE=x86-64 "
check 'PROBE amd-sig=sha512 sha512 '
check 'PROBE intel-sig=sha512 sha512 '
check 'PROBE drbd-sig=sha512 sha512 '
check 'PROBE amd-load=success active'
check 'PROBE amd-ldconfig=success active'
check 'PROBE intel-load=success active'
check 'PROBE nic-rebind=success active'
check 'PROBE drbd-load=success active'
check 'PROBE drbd-helper=disabled'
check 'PROBE drbd-ver=version: 9\.'
check 'PROBE sig-rejected=0'
check 'PROBE amd-libs=smi:[1-9][0-9]* drm:[1-9][0-9]*'
check 'PROBE amd-smi=ok'
check 'PROBE amd-fw=1'
check 'PROBE intel-fw=1'
check 'PROBE nic-fw=1'
check 'PROBE unmerge=left:0'
check 'PROBE failed=0'
[ "${rc}" = 0 ] || exit 1

if [ "${with_nvidia}" = 1 ]; then
    nv_found=0
    for nv_sysext in "${dir}"/nvidia-open-[0-9]*_*.raw.zst; do
        [ -e "${nv_sysext}" ] || continue
        nv_name="${nv_sysext##*/}"; nv_name="${nv_name%.raw.zst}"
        nv_flavour="${nv_name%_*}"
        echo "==> NVIDIA delegation: ${nv_name}"
        DOGFOOD_STATE="${state}/nvidia-${nv_flavour}" bash "${here}/dogfood-nvidia.sh" "${dir}" "${nv_sysext}"
        nv_found=1
    done
    [ "${nv_found}" = 1 ] || { echo "ERROR: --with-nvidia set but no nvidia-open-*_<version>.raw.zst in ${dir}" >&2; exit 1; }
fi

echo "PASS: amd-gpu, intel-gpu, and firmware-server-nic sysexts verified offline on a disk install"
