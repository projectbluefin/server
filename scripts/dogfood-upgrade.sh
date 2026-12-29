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
#   DOGFOOD_PORT             HTTP port for the built-in server (default 8765)
#   DOGFOOD_STATE            working directory for disk, vars and logs (default dist/dogfood-upgrade)
#   DOGFOOD_UPGRADE_SYSEXTS  1 to enable zfs, the first shared nvidia-open-*, podman and an operator /etc override
#   DOGFOOD_UPGRADE_ROLLBACK 1 to also corrupt the upgraded <testing> usr slot on a copy and assert rollback to <stable>
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
stable="$(realpath "${1:?usage: $0 <stable-dir> <testing-dir>}")"
testing="$(realpath "${2:?usage: $0 <stable-dir> <testing-dir>}")"
state="$(realpath -m "${DOGFOOD_STATE:-dist/dogfood-upgrade}")"
rm -rf "${state}"
mkdir -p "${state}"
truncate -s 16G "${state}/disk.raw"

with_sysexts="${DOGFOOD_UPGRADE_SYSEXTS:-0}"
with_rollback="${DOGFOOD_UPGRADE_ROLLBACK:-0}"

# shellcheck disable=SC2012 # release file names have no odd characters
old_ver="$(ls "${stable}"/bluefin-server-[0-9]*.efi | sed -n 's|.*/bluefin-server-\(.*\)\.efi$|\1|p')"
# shellcheck disable=SC2012 # release file names have no odd characters
new_ver="$(ls "${testing}"/bluefin-server-[0-9]*.efi | sed -n 's|.*/bluefin-server-\(.*\)\.efi$|\1|p')"

features=()
nvidia_flavours=()
if [ "${with_sysexts}" = 1 ]; then
    features+=(zfs podman)
    for f in "${stable}"/nvidia-open-[0-9]*_*.raw.zst; do
        [ -e "${f}" ] || continue
        flavour="${f##*/}"; flavour="${flavour%_*}"
        if compgen -G "${testing}/${flavour}_*.raw.zst" > /dev/null; then
            nvidia_flavours+=("${flavour}")
        fi
    done
    # Enable the first shared NVIDIA flavour (sysext flavour guard enforces one active flavour).
    if [ "${#nvidia_flavours[@]}" -gt 0 ]; then
        features+=("${nvidia_flavours[0]}")
    fi
fi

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

if [ "${with_sysexts}" = 1 ]; then
    mkdir -p "${state}/serve-extra"
    if [ -f "${stable}/zfs_${old_ver}.raw.zst" ]; then
        ln -sf "${stable}/zfs_${old_ver}.raw.zst" "${state}/serve-extra/zfs_${old_ver}.raw.zst"
    fi
    enable_block=""
    if [ -f "${stable}/zfs_${old_ver}.raw.zst" ]; then
        enable_block+="mkdir -p /var/lib/extensions"$'\n'
        enable_block+="curl -sSf http://10.0.2.2:${DOGFOOD_PORT}/zfs_${old_ver}.raw.zst | zstd -dq -o /var/lib/extensions/zfs_${old_ver}.raw"$'\n'
        # Seed a real loopback-backed ZFS pool and sentinel file before the upgrade
        # so both the upgraded and rolled-back boots prove pool and data survival.
        enable_block+="zfs_seed=fail"$'\n'
        enable_block+="if systemd-sysext refresh && /usr/libexec/bluefin-sysext-modules zfs; then"$'\n'
        enable_block+="  rm -f /var/lib/dogfood-zpool.img && truncate -s 256M /var/lib/dogfood-zpool.img"$'\n'
        enable_block+="  if zpool create -f -m /var/lib/dogfood-zpool dogfoodpool /var/lib/dogfood-zpool.img && printf 'dogfood-zfs-sentinel-${old_ver}\\n' > /var/lib/dogfood-zpool/sentinel.txt && sync && zpool export dogfoodpool; then zfs_seed=ok; fi"$'\n'
        enable_block+="fi"$'\n'
        enable_block+="echo \"PROBE zfs-seed=\${zfs_seed}\""$'\n'
    fi
    for feat in "${features[@]}"; do
        enable_block+="mkdir -p /etc/sysupdate.d/${feat}.feature.d"$'\n'
        enable_block+="printf '[Feature]\\nEnabled=true\\n' > /etc/sysupdate.d/${feat}.feature.d/enable.conf"$'\n'
    done
    # Seed an operator /etc override that must survive the A/B upgrade.
    enable_block+="mkdir -p /etc/sysctl.d"$'\n'
    enable_block+="printf '# dogfood-operator=preserved\\n' > /etc/sysctl.d/99-dogfood-operator.conf"$'\n'
    enable_block+="echo \"PROBE seed-features=${features[*]}\""$'\n'
    python3 - "${state}/update.probe" "${enable_block}" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
p.write_text(s.replace("mkdir -p /etc/sysupdate.d\n", "mkdir -p /etc/sysupdate.d\n" + sys.argv[2], 1))
PY
fi

cat > "${state}/verify.probe" <<'EOF'
systemctl start boot-complete.target 2>/dev/null || true
echo "PROBE os=$(. /usr/lib/os-release; echo "${IMAGE_ID} ${IMAGE_VERSION}")"
echo "PROBE bless=$(/usr/lib/systemd/systemd-bless-boot status 2>/dev/null)"
EOF

if [ "${with_sysexts}" = 1 ]; then
    cat >> "${state}/verify.probe" <<EOF
for _ in \$(seq 120); do
    systemctl list-jobs --no-legend | grep -qE 'zfs-load-module|nvidia-load' || break
    sleep 1
done
echo "PROBE zfs-module=\$(test -d /sys/module/zfs && echo loaded || echo missing)"
zfs_pool=fail
if zpool import -d /var/lib dogfoodpool >/run/zfs-import.log 2>&1; then
    if zpool status -x dogfoodpool | grep -q 'is healthy' && [ "\$(cat /var/lib/dogfood-zpool/sentinel.txt 2>/dev/null)" = "dogfood-zfs-sentinel-${old_ver}" ]; then
        zfs_pool=ok
    fi
    zpool export dogfoodpool >/dev/null 2>&1 || true
fi
echo "PROBE zfs-pool=\${zfs_pool}"
echo "PROBE podman-merged=\$(test -e /usr/lib/extension-release.d/extension-release.podman_${new_ver} && echo yes || echo no)"
echo "PROBE etc-preserved=\$(grep -c 'dogfood-operator=preserved' /etc/sysctl.d/99-dogfood-operator.conf 2>/dev/null || echo 0)"
EOF
    if [ "${#nvidia_flavours[@]}" -gt 0 ]; then
        nv="${nvidia_flavours[0]}"
        cat >> "${state}/verify.probe" <<EOF
echo "PROBE nvidia-merged=\$(test -e /usr/lib/extension-release.d/extension-release.${nv}_${new_ver} && echo yes || echo no)"
kmods="\$(/usr/libexec/bluefin-sysext-modules --basedir 2>/dev/null)"
echo "PROBE nvidia-sig=\$(for m in nvidia nvidia-uvm nvidia-modeset nvidia-drm; do modinfo -b "\${kmods}" -F sig_hashalgo "\${m}"; done | tr '\n' ' ')"
/usr/libexec/bluefin-sysext-modules nvidia > /run/nvidia-upgrade.log 2>&1 || true
echo "PROBE nvidia-no-gpu=\$(journalctl -k -b -o cat --no-pager | grep -c 'NVRM: No NVIDIA GPU found')"
echo "PROBE nvidia-rejected=\$(journalctl -k -b -o cat --no-pager | cat - /run/nvidia-upgrade.log | grep -ciE 'module verification failed|key was rejected|unsigned module|required key not available|unknown symbol')"
EOF
    fi
fi

echo "==> 1/3 diskless install of $(basename "${stable}")"
run "${stable}" "${state}/install.probe" | tee "${state}/1-install.log"
grep -q 'PROBE install=0' "${state}/1-install.log"

echo "==> 2/3 systemd-sysupdate stable -> $(basename "${testing}")"
if [ "${with_sysexts}" = 1 ] && [ -d "${state}/serve-extra" ]; then
    DOGFOOD_SERVE_EXTRA="${state}/serve-extra" DOGFOOD_TIMEOUT="${DOGFOOD_UPDATE_TIMEOUT:-900}" DOGFOOD_BOOT=disk \
        run "${testing}" "${state}/update.probe" | tee "${state}/2-update.log"
else
    DOGFOOD_TIMEOUT="${DOGFOOD_UPDATE_TIMEOUT:-900}" DOGFOOD_BOOT=disk run "${testing}" "${state}/update.probe" | tee "${state}/2-update.log"
fi
grep -q 'PROBE override=0 count=[1-9]' "${state}/2-update.log"
grep -q 'PROBE update=0' "${state}/2-update.log"
if [ "${with_sysexts}" = 1 ] && [ -f "${stable}/zfs_${old_ver}.raw.zst" ]; then
    grep -q 'PROBE zfs-seed=ok' "${state}/2-update.log"
fi

if [ "${with_rollback}" = 1 ]; then
    # Snapshot right after staging (before booting new_ver) so the rollback
    # leg still has the boot-counted +3-0 UKI and unblessed slot B.
    cp --sparse=always "${state}/disk.raw" "${state}/rollback-disk.raw"
    cp "${state}/vars.fd" "${state}/rollback-vars.fd"
fi

echo "==> 3/3 boot updated $(basename "${testing}")"
DOGFOOD_BOOT=disk run "${testing}" "${state}/verify.probe" | tee "${state}/3-verify.log"
grep -q "PROBE os=bluefin-server ${new_ver}" "${state}/3-verify.log"
grep -q 'PROBE bless=good' "${state}/3-verify.log"
grep -q 'PROBE failed=0' "${state}/3-verify.log"
if [ "${with_sysexts}" = 1 ]; then
    grep -q 'PROBE zfs-module=loaded' "${state}/3-verify.log"
    grep -q 'PROBE zfs-pool=ok' "${state}/3-verify.log"
    grep -q 'PROBE podman-merged=yes' "${state}/3-verify.log"
    grep -q 'PROBE etc-preserved=1' "${state}/3-verify.log"
    if [ "${#nvidia_flavours[@]}" -gt 0 ]; then
        grep -q 'PROBE nvidia-merged=yes' "${state}/3-verify.log"
        grep -q 'PROBE nvidia-sig=sha512 sha512 sha512 sha512 ' "${state}/3-verify.log"
        grep -q 'PROBE nvidia-no-gpu=1' "${state}/3-verify.log"
        grep -q 'PROBE nvidia-rejected=0' "${state}/3-verify.log"
    fi
fi

if [ "${with_rollback}" = 1 ]; then
    echo "==> 4/4 release-signed rollback ${new_ver} -> ${old_ver}"
    export DOGFOOD_STATE_DISK="${state}/rollback-disk.raw"
    export DOGFOOD_VARS="${state}/rollback-vars.fd"
    # Corrupt the staged (unmounted) usr slot directly in rollback-disk.raw
    # from the host, then boot it so systemd-boot exhausts the 3 tries on
    # dm-verity failure and falls back to the signed stable slot.
    python3 - "${state}/rollback-disk.raw" "bluefin_usr_${new_ver}" <<'PY'
import json, os, subprocess, sys
disk, label = sys.argv[1], sys.argv[2]
table = json.loads(subprocess.check_output(["sfdisk", "--json", disk], text=True))
part = next(p for p in table["partitiontable"]["partitions"] if p.get("name") == label)
off = int(part["start"]) * 512
with open(disk, "r+b") as f:
    f.seek(off)
    f.write(os.urandom(64 * 1024 * 1024))
print(f"corrupted {label} at byte offset {off}")
PY

    cat > "${state}/rollback-verify.probe" <<'EOF'
systemctl start boot-complete.target 2>/dev/null || true
echo "PROBE os=$(. /usr/lib/os-release; echo "${IMAGE_ID} ${IMAGE_VERSION}")"
echo "PROBE bless=$(/usr/lib/systemd/systemd-bless-boot status 2>/dev/null)"
EOF
    if [ "${with_sysexts}" = 1 ]; then
        cat >> "${state}/rollback-verify.probe" <<EOF
for _ in \$(seq 120); do
    systemctl list-jobs --no-legend | grep -qE 'zfs-load-module' || break
    sleep 1
done
echo "PROBE zfs-module=\$(test -d /sys/module/zfs && echo loaded || echo missing)"
zfs_pool=fail
if zpool import -d /var/lib dogfoodpool >/run/zfs-import-rb.log 2>&1; then
    if zpool status -x dogfoodpool | grep -q 'is healthy' && [ "\$(cat /var/lib/dogfood-zpool/sentinel.txt 2>/dev/null)" = "dogfood-zfs-sentinel-${old_ver}" ]; then
        zfs_pool=ok
    fi
    zpool export dogfoodpool >/dev/null 2>&1 || true
fi
echo "PROBE zfs-pool=\${zfs_pool}"
EOF
    fi
    DOGFOOD_MAX_BOOT_FAILURES=4 DOGFOOD_TIMEOUT="${DOGFOOD_ROLLBACK_TIMEOUT:-1800}" DOGFOOD_BOOT=disk \
        run "${stable}" "${state}/rollback-verify.probe" | tee "${state}/5-rollback.log"
    grep -q "PROBE os=bluefin-server ${old_ver}" "${state}/5-rollback.log"
    grep -q 'PROBE failed=0' "${state}/5-rollback.log"
    if [ "${with_sysexts}" = 1 ]; then
        grep -q 'PROBE zfs-module=loaded' "${state}/5-rollback.log"
        grep -q 'PROBE zfs-pool=ok' "${state}/5-rollback.log"
    fi
    echo "PASS: live upgrade stable (${old_ver}) -> ${new_ver} and rollback -> ${old_ver} verified"
    exit 0
fi

echo "PASS: live upgrade stable -> ${new_ver} verified"
