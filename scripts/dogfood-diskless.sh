#!/usr/bin/env bash
# Boot a Bluefin Server build diskless in QEMU, the way a PXE/HTTP-booted
# node would: firmware -> signed systemd-boot -> signed UKI -> initrd pulls
# bluefin-server_<ver>.raw over HTTP into RAM -> dm-verity /usr, tmpfs root.
#
# Secure Boot firmware starts in setup mode; systemd-boot enrolls the dev
# keys from the ESP (secure-boot-enroll if-safe) and reboots, so every
# later boot is verified. The UKI's cmdline is locked, so the download URL
# is handed over as the import.pull system credential via SMBIOS.
#
# Usage: dogfood-diskless.sh <dir with .raw/.efi/.esp.raw> [--check]
#   --check  headless: boot, run a probe, exit 0 if Secure Boot was enforced and no
#            unit failed. With DOGFOOD_TAMPER set, exit 0 only if the initrd
#            refuses the image.
# Environment:
#   DOGFOOD_PORT=<port>        HTTP port for the built-in server (default 8765)
#   DOGFOOD_MEM=<MiB>          guest memory (default 4096)
#   DOGFOOD_TIMEOUT=<seconds>  --check deadline (default 600)
#   DOGFOOD_EXPECT=<ERE>       --check also requires the probe output to match
#   DOGFOOD_RETRY_OK=<ERE>     --check ignores [FAILED] console lines matching <ERE>: a
#                              unit that retries (Restart=on-failure) may fail once while
#                              the node comes up. The probe's own failed=0 still has to
#                              hold at the end, so a unit that never recovers fails the run.
#   DOGFOOD_ALLOW_ANOMALIES=1  --check ignores kernel/systemd anomaly patterns (BUG:, Oops:,
#                              Call Trace:, OOM, segfault, dm-verity corruption, ordering
#                              cycles) in the guest journal and serial log. Secure Boot
#                              lockdown is still required.
#   DOGFOOD_WATCHDOG=i6300esb  attach an Intel 6300ESB PCI hardware watchdog with reset action
#   DOGFOOD_MAX_BOOT_FAILURES=<n>  --check stops early after <n> "BOOT FAILED"
#                                  summaries (default 2; 0 disables, e.g. for
#                                  boot-counted rollback tests that allow 3 tries)
#   DOGFOOD_IGNITION=<file>    pass an Ignition config as the ignition.config credential
#   DOGFOOD_CREDS=<dir>        pass every file in <dir> as a system credential named after it
#   DOGFOOD_STATE_DISK=<file>  attach a persistent second disk (/dev/vdb), created if missing
#   DOGFOOD_EXTRA_PROBE=<file> shell snippet appended to the in-guest probe
#   DOGFOOD_PROBE_LOG=<file>   write the probe's output there while it runs (default: a
#                              temporary file), for a caller that reacts to it
#   DOGFOOD_VARS=<file>        persistent UEFI variable store (keeps enrolled keys)
#   DOGFOOD_BOOT=disk          boot DOGFOOD_STATE_DISK instead of the netboot ESP
#   DOGFOOD_BOOT=http          UEFI HTTP boot the netboot UKI (the initrd derives the
#                              /usr image URL from the boot URL); enrolls keys first
#   DOGFOOD_KERNEL=lts|mainline  kernel UKI for DOGFOOD_BOOT=http (default: lts)
#   DOGFOOD_BOOT_URL=<url>     HTTP boot from another server (e.g. Booty) instead
#   DOGFOOD_NODE_IGN=<file>    serve it as bluefin-node.ign next to the UKI (HTTP boot);
#                              unsigned (the .gpg is a 404) unless DOGFOOD_NODE_IGN_SIG is
#                              set, which only the netboot UKI's transitional
#                              bluefin.ignition.allow-unsigned (ignition_allow_unsigned) accepts
#   DOGFOOD_NODE_IGN_SIG=<file> serve it as bluefin-node.ign.gpg (scripts/sign-node-config.sh)
#   DOGFOOD_REFUSAL=<ERE>      --check passes only if the boot is refused before the probe
#                              runs, with a console line matching <ERE>; with
#                              DOGFOOD_NODE_IGN, only after bluefin-node.ign and its .gpg
#                              were requested
#   DOGFOOD_SERVE_EXTRA=<dir>  also serve the files in <dir>
#   DOGFOOD_NET="<qemu args>"  network devices instead of one user-net NIC (not with
#                              DOGFOOD_BOOT=http); e.g. a hub joining user-net and
#                              dgram links to other guests (dogfood-homelab-cluster.sh)
#   DOGFOOD_TAMPER=raw|sums    serve a corrupted image (raw), or a corrupted image with
#                              SHA256SUMS re-hashed to match it but no longer matching
#                              SHA256SUMS.gpg (sums); --check then passes only if the
#                              initrd's pull refuses it for that reason
#   DOGFOOD_FIRMWARE=foreign-keys  (--check, netboot, no DOGFOOD_VARS) start from a
#                              variable store already in user mode with someone else's
#                              Secure Boot keys (the distribution's pre-enrolled vendor
#                              keys, OVMF_VARS_FOREIGN) instead of a blank one: --check
#                              passes only if the firmware itself refuses the netboot
#                              ESP's boot loader, so neither systemd-boot nor the kernel
#                              runs
set -euo pipefail

dir="$(realpath "${1:?usage: $0 <artifact dir> [--check]}")"
mode="${2:-interactive}"
port="${DOGFOOD_PORT:-8765}"
mem="${DOGFOOD_MEM:-4096}"
timeout_s="${DOGFOOD_TIMEOUT:-600}"

boot="${DOGFOOD_BOOT:-netboot}"
kernel="${DOGFOOD_KERNEL:-lts}"
case "${kernel}" in
    lts) ;;
    mainline)
        [ "${boot}" = http ] || { echo "ERROR: DOGFOOD_KERNEL=mainline requires DOGFOOD_BOOT=http" >&2; exit 1; } ;;
    *) echo "ERROR: DOGFOOD_KERNEL must be lts or mainline (got ${kernel})" >&2; exit 1 ;;
esac
esp=""
if [ "${boot}" = disk ]; then
    # Disk boots never read the netboot ESP or OS DDI, so derive the version
    # from the disk UKI or fall back to the netboot ESP name (trimmed
    # image-broken sets omit the netboot files; CI install/sysexts buckets
    # omit image-set-sysupdate).
    # shellcheck disable=SC2012 # release file names have no odd characters
    uki="$(ls "${dir}"/bluefin-server-[0-9]*.efi "${dir}"/bluefin-server-netboot_*.esp.raw 2>/dev/null | tail -n1 || true)"
    [ -f "${uki}" ] || { echo "ERROR: no bluefin-server-<ver>.efi or netboot ESP in ${dir}" >&2; exit 1; }
    ver="${uki##*/bluefin-server-}"; ver="${ver#netboot_}"; ver="${ver%.efi}"; ver="${ver%.esp.raw}"
    image="bluefin-server_${ver}.raw"
else
    # shellcheck disable=SC2012 # release file names have no odd characters
    esp="$(ls "${dir}"/bluefin-server-netboot_*.esp.raw | tail -n1)"
    ver="${esp##*/bluefin-server-netboot_}"; ver="${ver%.esp.raw}"
    image="bluefin-server_${ver}.raw"
    [ -f "${dir}/${image}" ] || { echo "ERROR: ${dir}/${image} missing" >&2; exit 1; }
fi

# shellcheck source=scripts/dogfood-firmware.sh
. "$(dirname "${BASH_SOURCE[0]}")/dogfood-firmware.sh"
code="$(ovmf_code)" || exit 1
vars_tmpl="$(ovmf_vars)" || exit 1
firmware="${DOGFOOD_FIRMWARE:-}"
case "${firmware}" in
    '') ;;
    foreign-keys)
        if [ "${mode}" != --check ] || [ "${DOGFOOD_BOOT:-netboot}" != netboot ] || [ -n "${DOGFOOD_VARS:-}" ] \
            || [ -n "${DOGFOOD_REFUSAL:-}${DOGFOOD_TAMPER:-}" ]; then
            echo "ERROR: DOGFOOD_FIRMWARE=foreign-keys is a --check of a netboot boot, without DOGFOOD_VARS, DOGFOOD_REFUSAL or DOGFOOD_TAMPER" >&2
            exit 1
        fi
        vars_tmpl="$(ovmf_vars_foreign)" || exit 1 ;;
    *) echo "ERROR: DOGFOOD_FIRMWARE must be foreign-keys" >&2; exit 1 ;;
esac

work="$(mktemp -d /tmp/bluefin-dogfood.XXXXXX)"
probe_log="${DOGFOOD_PROBE_LOG:-${work}/probe.log}"
# Never leave a guest behind: an orphaned QEMU keeps its port and the caller's
# locks. Only kill PIDs that are set; `kill 0` signals the whole process group.
# shellcheck disable=SC2329 # the EXIT trap below runs it
cleanup() {
    local pid
    for pid in ${qemu_pid:-} ${enroll_pid:-} ${http_pid:-}; do kill "${pid}" 2>/dev/null || true; done
    rm -rf "${work}"
}
trap cleanup EXIT
vars="${DOGFOOD_VARS:-${work}/vars.fd}"
[ -f "${vars}" ] || cp "${vars_tmpl}" "${vars}"
[ -z "${esp}" ] || cp "${esp}" "${work}/esp.raw"

# Serve a symlink farm so per-run extras never land in the artifact directory.
srv="${work}/srv"
mkdir -p "${srv}"
for f in "${dir}"/*; do ln -s "${f}" "${srv}/"; done
[ -n "${DOGFOOD_NODE_IGN:-}" ] && cp "${DOGFOOD_NODE_IGN}" "${srv}/bluefin-node.ign"
[ -n "${DOGFOOD_NODE_IGN_SIG:-}" ] && cp "${DOGFOOD_NODE_IGN_SIG}" "${srv}/bluefin-node.ign.gpg"
if [ -n "${DOGFOOD_SERVE_EXTRA:-}" ]; then for f in "${DOGFOOD_SERVE_EXTRA}"/*; do ln -sf "$(realpath "${f}")" "${srv}/"; done; fi
image_re="${image//./\\.}"
refusal_re="${DOGFOOD_REFUSAL:-}"
# OVMF reports each boot option it cannot load on the firmware console; an
# image Secure Boot rejects fails to load with Access Denied (or, under a
# deferring policy, Security Violation).
[ "${firmware}" != foreign-keys ] \
    || refusal_re='BdsDxe: failed to load Boot[0-9A-F]{4} .*: (Access Denied|Security Violation)'
case "${DOGFOOD_TAMPER:-}" in
    raw|sums)
        rm "${srv}/${image}"; cp "${dir}/${image}" "${srv}/${image}"
        printf 'X' | dd of="${srv}/${image}" bs=1 seek=4096 conv=notrunc status=none ;;&
    raw)
        refusal_re="DOWNLOAD INVALID: Checksum of ${image_re} file did not check out" ;;
    sums)
        # What an attacker without the signing key can do: make the manifest
        # match the modified image. Only the signature check can catch it.
        rm "${srv}/SHA256SUMS"
        sum="$(sha256sum "${srv}/${image}" | cut -d' ' -f1)"
        sed -E "s/^[0-9a-f]{64}( [ *]${image_re})$/${sum}\1/" "${dir}/SHA256SUMS" > "${srv}/SHA256SUMS"
        grep -q "^${sum} " "${srv}/SHA256SUMS" || { echo "ERROR: ${image} not in SHA256SUMS" >&2; exit 1; }
        refusal_re="DOWNLOAD INVALID: Signature verification failed" ;;
    '') ;;
    *) echo "ERROR: DOGFOOD_TAMPER must be raw or sums" >&2; exit 1 ;;
esac
(cd "${srv}" && exec python3 -m http.server --bind 127.0.0.1 "${port}" >"${work}/http.log" 2>&1) &
http_pid=$!

cred() { printf 'type=11,value=io.systemd.credential.binary:%s=%s' "$1" "$(base64 -w0 < "$2")"; }
countme_off="$(dogfood_countme_off "${work}/no-countme.conf")"

# wait_for <seconds> <pid> <command...>: poll the command once a second until
# it succeeds (0), or the process exits or the time runs out (1).
wait_for() {
    local deadline=$(( $(date +%s) + $1 )) pid="$2"
    shift 2
    while [ "$(date +%s)" -lt "${deadline}" ]; do
        "$@" && return 0
        kill -0 "${pid}" 2>/dev/null || { "$@"; return; }
        sleep 1
    done
    return 1
}

printf 'raw,machine,verify=signature,blockdev:rootdisk:http://10.0.2.2:%s/%s\n' "${port}" "${image}" > "${work}/import.pull"
# shellcheck disable=SC2054 # commas belong to the QEMU options
qemu=(qemu-system-x86_64
    -machine q35,smm=on,accel=kvm -cpu host -m "${mem}" -smp 2
    -global driver=cfi.pflash01,property=secure,value=on
    -drive if=pflash,format=raw,unit=0,readonly=on,file="${code}"
    -drive if=pflash,format=raw,unit=1,file="${vars}"
    -smbios "$(cred systemd.unit-dropin.projectbluefin-countme.service "${countme_off}")"
    )
if [ "${boot}" = http ] && [ ! -s "${vars}.enrolled" ]; then
    # HTTP boot starts the UKI directly, with no systemd-boot to enroll the
    # Secure Boot keys; enroll them once from the netboot ESP.
    echo "Enrolling Secure Boot keys from the netboot ESP"
    "${qemu[@]}" -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
        -drive "if=none,id=esp,format=raw,file=${work}/esp.raw" -device virtio-blk-pci,drive=esp,bootindex=1 \
        -display none -monitor none \
        -serial "file:${work}/enroll.log" </dev/null >/dev/null 2>&1 &
    enroll_pid=$!
    # systemd-boot resets the machine after enrolling; the firmware loading a
    # boot option again proves the variable store has the keys.
    # shellcheck disable=SC2329 # wait_for runs it by name
    enrolled_and_reset() { sed -n '/successfully enrolled/,$p' "${work}/enroll.log" 2>/dev/null | grep -aq 'BdsDxe: loading'; }
    rc=0
    wait_for 90 "${enroll_pid}" enrolled_and_reset || rc=$?
    kill "${enroll_pid}" 2>/dev/null || true
    wait "${enroll_pid}" 2>/dev/null || true
    cp "${work}/enroll.log" "${dir}/dogfood-enroll.log" 2>/dev/null || true
    [ "${rc}" = 0 ] || { echo "ERROR: key enrollment failed (log: ${dir}/dogfood-enroll.log)" >&2; exit 1; }
    echo enrolled > "${vars}.enrolled"
fi
if [ "${boot}" = http ]; then
    netboot_uki="bluefin-server-netboot_${ver}.efi"
    if [ "${kernel}" = mainline ]; then
        netboot_uki="bluefin-server-netboot-mainline_${ver}.efi"
    fi
    [ -f "${dir}/${netboot_uki}" ] || { echo "ERROR: ${dir}/${netboot_uki} missing" >&2; exit 1; }
    # shellcheck disable=SC2054 # commas belong to the QEMU options
    qemu+=(-netdev "user,id=n0,bootfile=${DOGFOOD_BOOT_URL:-http://10.0.2.2:${port}/${netboot_uki}}"
           -device virtio-net-pci,netdev=n0,bootindex=1)
elif [ -n "${DOGFOOD_NET:-}" ]; then
    read -r -d "" -a net_args <<<"${DOGFOOD_NET}" || true
    qemu+=("${net_args[@]}")
else
    # shellcheck disable=SC2054 # commas belong to the QEMU options
    qemu+=(-netdev user,id=n0 -device virtio-net-pci,netdev=n0)
fi
if [ "${boot}" = netboot ]; then
    qemu+=(-drive "if=virtio,format=raw,file=${work}/esp.raw"
           -smbios "$(cred import.pull "${work}/import.pull")")
elif [ "${boot}" = disk ] && [ -z "${DOGFOOD_STATE_DISK:-}" ]; then
    echo "ERROR: DOGFOOD_BOOT=disk needs DOGFOOD_STATE_DISK" >&2; exit 1
fi

if [ -n "${DOGFOOD_STATE_DISK:-}" ]; then
    [ -f "${DOGFOOD_STATE_DISK}" ] || truncate -s 8G "${DOGFOOD_STATE_DISK}"
    qemu+=(-drive "if=virtio,format=raw,file=${DOGFOOD_STATE_DISK}")
fi
if [ -n "${DOGFOOD_WATCHDOG:-}" ]; then
    case "${DOGFOOD_WATCHDOG}" in
        i6300esb) qemu+=(-device i6300esb -watchdog-action reset) ;;
        *) echo "ERROR: DOGFOOD_WATCHDOG must be i6300esb (got ${DOGFOOD_WATCHDOG})" >&2; exit 1 ;;
    esac
fi
if [ -n "${DOGFOOD_IGNITION:-}" ]; then
    qemu+=(-smbios "$(cred ignition.config "${DOGFOOD_IGNITION}")")
fi
tamper="${DOGFOOD_TAMPER:-}"
refusal="${tamper:+tamper=${tamper}}"
[ -z "${firmware}" ] || refusal="firmware=${firmware}"
[ -n "${refusal_re}" ] && refusal="${refusal:-refusal}"
if [ -n "${tamper}" ]; then
    # The initrd's console shows only that the download unit failed; copy the
    # pull's own messages (from the unit and from systemd-importd, which runs
    # the transfer) there so the log names why the image was refused. systemd
    # tools log natively to the journal when they can, bypassing the stream
    # journald forwards, so make them write to stderr.
    printf '[Service]\nEnvironment=SYSTEMD_LOG_TARGET=console\nStandardOutput=journal+console\nStandardError=journal+console\n' > "${work}/import-console.conf"
    qemu+=(-smbios "$(cred systemd.unit-dropin.systemd-import@.service "${work}/import-console.conf")"
           -smbios "$(cred systemd.unit-dropin.systemd-importd.service "${work}/import-console.conf")")
fi
if [ -n "${DOGFOOD_CREDS:-}" ]; then
    for f in "${DOGFOOD_CREDS}"/*; do
        if [ -f "${f}" ]; then qemu+=(-smbios "$(cred "${f##*/}" "${f}")"); fi
    done
fi

echo "Serving ${dir} on :${port}; ${boot} boot of ${ver} (Secure Boot)"
if [ "${mode}" != "--check" ]; then
    "${qemu[@]}" -nographic
    exit
fi

cat > "${work}/probe.sh" <<'PROBE'
echo "PROBE secureboot=$(bootctl status 2>/dev/null | sed -n 's/.*Secure Boot: *//p' | head -n1)"
echo "PROBE lockdown=$(cat /sys/kernel/security/lockdown)"
anomalies="$(journalctl -b --no-pager -o cat 2>/dev/null | grep -E 'BUG:|Oops:|Call Trace:|Out of memory:|Killed process [0-9]+|segfault at |dm-verity:.*corrupted|Ordering cycle found' || true)"
echo "PROBE anomalies=$(printf '%s\n' "${anomalies}" | grep -c . || true) $(printf '%s' "${anomalies}" | head -n 3 | tr '\n' ' ')"
echo "PROBE usr=$(findmnt -no SOURCE,FSTYPE,OPTIONS /usr)"
echo "PROBE root=$(findmnt -no FSTYPE /)"
echo "PROBE verity=$(veritysetup status usr | sed -n 's/^ *status: *//p')"
echo "PROBE os=$(. /usr/lib/os-release; echo "${IMAGE_ID} ${IMAGE_VERSION}")"
echo "PROBE kernel=$(uname -r)"
echo "PROBE var=$(findmnt -no SOURCE,FSTYPE /var)"
echo "PROBE root-passwd=$(passwd -S root 2>&1 | cut -d' ' -f2)"
# Appliance identity: a static hostname that is not localhost, mDNS (and no
# LLMNR) on the wired link, <hostname>.local resolving once DHCP is done, and
# the interactive bash prompt with a blue @.
host="$(hostname)"
for _ in $(seq 90); do
    self="$(resolvectl query -4 --legend=no "${host}.local" 2>/dev/null | sed -n '1s/^[^ ]* \([0-9.]*\).*/\1/p')"
    [ -n "${self}" ] && break
    sleep 1
done
static="$(hostnamectl --static 2>/dev/null)"
mdns="$(resolvectl mdns 2>/dev/null | grep -c '^Link .*: yes$')"
llmnr="$(resolvectl llmnr 2>/dev/null | grep -c ': yes$')"
identity=ok
case "${host}" in ''|localhost|localhost.*) identity=FAIL ;; esac
[ "${static}" = "${host}" ] && [ "${mdns}" -ge 1 ] && [ "${llmnr}" = 0 ] && [ -n "${self}" ] || identity=FAIL
echo "PROBE identity=${identity} hostname=${host} static=${static} mdns-links=${mdns} llmnr=${llmnr} self=${self:-none} unit=$(systemctl show -P Result bluefin-hostname.service)"
resolvectl status 2>&1 | grep -E '^Link|Protocols' | sed 's/^/PROBE-LOG resolved: /'
echo "PROBE prompt=$(cd / && TERM=xterm bash -lic '__bluefin_prompt; printf "%s" "${PS1@P}"' 2>/dev/null | cat -v) hook=$(TERM=xterm bash -lic 'printf "%s\\n" "${PROMPT_COMMAND[@]}"' 2>/dev/null | grep -cx __bluefin_prompt)"
etc_writable=$(shopt -s globstar dotglob nullglob; for p in /etc /etc/**; do
    [ -L "${p}" ] && continue
    case "$(stat -c %A "${p}")" in [d-]????w????|[d-]???????w?) ;; *) continue ;; esac
    [ -k "${p}" ] || echo "${p}"
done)
echo "PROBE etc-writable=$(printf '%s' "${etc_writable}" | grep -c .) $(printf '%s' "${etc_writable}" | head -n 5 | tr '\n' ' ')"
boots=$(( $(cat /var/lib/dogfood-boots 2>/dev/null || echo 0) + 1 ))
echo "${boots}" > /var/lib/dogfood-boots
echo "PROBE boots=${boots}"
echo "PROBE update-timers=$(systemctl is-active systemd-sysupdate.timer systemd-sysupdate-reboot.timer | tr '\n' ' ')"
want="$(ls /usr/lib/sysupdate.d | sed -n 's/\.feature$//p' | sort | tr '\n' ' ')"
got="$(updatectl --no-pager --no-legend features 2>/run/dogfood-updatectl.err | sed -E 's/^[^ ]+ +([^ ]+).*/\1/' | sort | tr '\n' ' ')"
if [ -n "${want}" ] && [ "${got}" = "${want}" ]; then echo "PROBE updatectl-features=ok ${got}"
else echo "PROBE updatectl-features=FAIL want=${want}got=${got}$(tr '\n' ' ' < /run/dogfood-updatectl.err)"; fi
PROBE
[ -n "${DOGFOOD_EXTRA_PROBE:-}" ] && cat "${DOGFOOD_EXTRA_PROBE}" >> "${work}/probe.sh"
echo 'sync' >> "${work}/probe.sh"
# shellcheck disable=SC2016,SC2028 # a line of the guest's probe
echo 'echo "PROBE failed=$(systemctl --failed --no-legend | wc -l) $(systemctl --failed --no-legend --plain | cut -d" " -f1 | tr "\n" " ")"' >> "${work}/probe.sh"

cat > "${work}/probe.service" <<'UNIT'
[Unit]
Description=Dogfood boot probe
After=multi-user.target
[Service]
Type=oneshot
ImportCredential=dogfood.probe
TimeoutStartSec=infinity
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS1
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/dogfood.probe
[Install]
WantedBy=multi-user.target
UNIT

# The probe reports on a second serial port: the getty on ttyS0 hangs up the
# console (vhangup) and would cut off a probe still writing to it.
"${qemu[@]}" -display none -monitor none -serial "file:${work}/serial.log" -serial "file:${probe_log}" \
    -smbios "$(cred dogfood.probe "${work}/probe.sh")" \
    -smbios "$(cred systemd.extra-unit.dogfood-probe.service "${work}/probe.service")" \
    </dev/null >/dev/null 2>&1 &
qemu_pid=$!
probe_done() { grep -aq 'PROBE failed=' "${probe_log}" 2>/dev/null; }
# A node whose boot fails prints the initrd's failure summary and reboots
# (initrd emergency.service.d/10-reboot.conf), then tries again. A failure
# that does not depend on timing, such as a refused download, fails every
# attempt the same way, so waiting out --check's deadline only delays the
# failure by minutes to hours. Two summaries mean the retry failed too.
max_boot_failures="${DOGFOOD_MAX_BOOT_FAILURES:-2}"
boot_failed() {
    [ "${max_boot_failures}" -gt 0 ] || return 1
    local n
    n="$(grep -ac 'BOOT FAILED' "${work}/serial.log" 2>/dev/null || true)"
    [ "${n:-0}" -ge "${max_boot_failures}" ]
}
# Console output interleaves CSI, OSC and DCS escape sequences, sometimes in the
# middle of a line (the initrd's failure summary writes to the console while
# systemd-importd logs), so strip all three before matching.
clean_log() { sed -E 's/\x1b\][^\x07\x1b]*(\x07|\x1b\\)//g; s/\x1bP[^\x1b]*\x1b\\//g; s/\x1b\[[0-9;?]*[a-zA-Z]//g' | tr -d '\r'; }
refused() { { clean_log < "${work}/serial.log"; } 2>/dev/null | grep -aqE "${refusal_re}"; }
status=1
if [ -n "${refusal}" ]; then
    # shellcheck disable=SC2329 # wait_for runs it by name
    stop() { probe_done || refused; }
else
    # shellcheck disable=SC2329 # wait_for runs it by name
    stop() { probe_done || boot_failed; }
fi
wait_for "${timeout_s}" "${qemu_pid}" stop && status=0
kill "${qemu_pid}" 2>/dev/null || true
wait "${qemu_pid}" 2>/dev/null || true
cat "${work}/serial.log" "${probe_log}" 2>/dev/null \
    | clean_log > "${dir}/dogfood-serial.log"
grep -a 'GET ' "${work}/http.log" > "${dir}/dogfood-http.log" || true
grep -aoE 'PROBE[ -].*' "${dir}/dogfood-serial.log" || true

if [ -n "${refusal}" ]; then
    served() { grep -aqE "\"GET /$1 HTTP/1.1\" ${2:-200} " "${dir}/dogfood-http.log"; }
    if probe_done; then
        echo "FAIL: ${refusal}: the node booted instead (serial log: ${dir}/dogfood-serial.log)" >&2
        status=1
    elif ! refused; then
        echo "FAIL: ${refusal}: no refusal within ${timeout_s}s (serial log: ${dir}/dogfood-serial.log)" >&2
        tail -n 40 "${dir}/dogfood-serial.log" >&2
        status=1
    elif [ -n "${tamper}" ] && { ! served "${image}" || ! served SHA256SUMS || ! served SHA256SUMS.gpg; }; then
        # Refused before it had the image and the signed manifest: that is a
        # transport failure, not a verification failure.
        echo "FAIL: ${refusal}: the pull failed before fetching ${image}, SHA256SUMS and SHA256SUMS.gpg" >&2
        status=1
    elif [ -n "${DOGFOOD_NODE_IGN:-}" ] && { ! served bluefin-node.ign || ! served bluefin-node.ign.gpg '[0-9]+'; }; then
        echo "FAIL: ${refusal}: refused before fetching bluefin-node.ign and requesting its .gpg" >&2
        status=1
    elif [ -n "${firmware}" ] && grep -aqE 'successfully enrolled|Secure boot enabled' "${dir}/dogfood-serial.log"; then
        # systemd-boot enrolls the Bluefin keys only into a store in setup mode.
        echo "FAIL: ${refusal}: refused, but systemd-boot or the kernel ran first" >&2
        status=1
    elif [ -z "${firmware}" ] && ! grep -aq 'Secure boot enabled' "${dir}/dogfood-serial.log"; then
        echo "FAIL: ${refusal}: refused, but the kernel did not run with Secure Boot enabled" >&2
        status=1
    else
        grep -aE "${refusal_re}|Failed to start " "${dir}/dogfood-serial.log" | sed 's/^/REFUSED /' | head -n 5
        echo "PASS: ${refusal}: refused as expected (serial log: ${dir}/dogfood-serial.log)"
        status=0
    fi
    if [ "${status}" = 0 ] && [ -n "${DOGFOOD_EXPECT:-}" ] && ! grep -aqE -- "${DOGFOOD_EXPECT}" "${dir}/dogfood-serial.log"; then
        echo "FAIL: ${refusal}: serial log does not match DOGFOOD_EXPECT=${DOGFOOD_EXPECT}" >&2
        status=1
    fi
    exit "${status}"
fi

if ! probe_done && boot_failed; then
    if [ "${max_boot_failures}" = 2 ]; then
        echo "FAIL: the boot failed twice, so the node is retrying a failure that does not go away (serial log: ${dir}/dogfood-serial.log)" >&2
    else
        echo "FAIL: the boot failed ${max_boot_failures} times, so the node is retrying a failure that does not go away (serial log: ${dir}/dogfood-serial.log)" >&2
    fi
    tail -n 40 "${dir}/dogfood-serial.log" >&2
    exit 1
fi

failed="$(grep -a '\[FAILED\]' "${dir}/dogfood-serial.log" || true)"
if [ -n "${DOGFOOD_RETRY_OK:-}" ]; then
    failed="$(printf '%s\n' "${failed}" | grep -avE -- "${DOGFOOD_RETRY_OK}" || true)"
fi
anomaly_re='BUG:|Oops:|Call Trace:|Out of memory:|Killed process [0-9]+|segfault at |dm-verity:.*corrupted|Ordering cycle found'
serial_anomalies=""
if [ "${DOGFOOD_ALLOW_ANOMALIES:-0}" != 1 ] && [ "${max_boot_failures}" -gt 0 ] && [ "${max_boot_failures}" -le 2 ]; then
    serial_anomalies="$(grep -aE "${anomaly_re}" "${dir}/dogfood-serial.log" | grep -av '^PROBE anomalies=' | head -n 5 || true)"
fi
if [ "${status}" = 0 ] && [ -n "${DOGFOOD_EXPECT:-}" ] && ! grep -aqE -- "${DOGFOOD_EXPECT}" "${dir}/dogfood-serial.log"; then
    echo "FAIL: booted, but the probe output does not match DOGFOOD_EXPECT=${DOGFOOD_EXPECT}" >&2
    status=1
elif [ "${status}" = 0 ] && ! grep -aq 'PROBE updatectl-features=ok ' "${dir}/dogfood-serial.log"; then
    echo "FAIL: updatectl features does not list the image's optional features: $(grep -aoE 'PROBE updatectl-features=.*' "${dir}/dogfood-serial.log" | head -n1)" >&2
    status=1
elif [ "${status}" = 0 ] && ! grep -aq 'PROBE etc-writable=0' "${dir}/dogfood-serial.log"; then
    echo "FAIL: group- or world-writable paths under /etc: $(grep -aoE 'PROBE etc-writable=.*' "${dir}/dogfood-serial.log" | head -n1)" >&2
    status=1
elif [ "${status}" = 0 ] && ! grep -aq 'PROBE identity=ok ' "${dir}/dogfood-serial.log"; then
    echo "FAIL: no unique hostname reachable as <hostname>.local over mDNS: $(grep -aoE 'PROBE identity=.*' "${dir}/dogfood-serial.log" | head -n1)" >&2
    status=1
elif [ "${status}" = 0 ] && ! grep -aqE 'PROBE prompt=root\^A\^\[\[34m\^B@\^A\^\[\[0m\^B[^:]+:/# +hook=1' "${dir}/dogfood-serial.log"; then
    echo "FAIL: the login shell prompt is not root@host:/# with a blue @: $(grep -aoE 'PROBE prompt=.*' "${dir}/dogfood-serial.log" | head -n1)" >&2
    status=1
elif [ "${status}" = 0 ] && ! grep -aq 'PROBE secureboot=enabled' "${dir}/dogfood-serial.log"; then
    # Firmware that refuses the enrollment payloads boots on in setup mode,
    # where nothing is verified; that is not a Secure Boot boot.
    echo "FAIL: booted without Secure Boot ($(grep -aoE 'PROBE secureboot=.*' "${dir}/dogfood-serial.log" | head -n1)); see the enrollment messages in the serial log" >&2
    status=1
elif [ "${status}" = 0 ] && ! grep -aqE 'PROBE lockdown=.*\[(integrity|confidentiality)\]' "${dir}/dogfood-serial.log"; then
    echo "FAIL: booted under Secure Boot without kernel lockdown enforced ($(grep -aoE 'PROBE lockdown=.*' "${dir}/dogfood-serial.log" | head -n1))" >&2
    status=1
elif [ "${status}" = 0 ] && [ "${DOGFOOD_ALLOW_ANOMALIES:-0}" != 1 ] && ! grep -aq 'PROBE anomalies=0' "${dir}/dogfood-serial.log"; then
    echo "FAIL: guest journal reported kernel/systemd anomalies: $(grep -aoE 'PROBE anomalies=.*' "${dir}/dogfood-serial.log" | head -n1)" >&2
    status=1
elif [ "${status}" = 0 ] && [ -n "${serial_anomalies}" ]; then
    echo "FAIL: serial log reported kernel/systemd anomalies:" >&2
    echo "${serial_anomalies}" >&2
    status=1
elif [ "${status}" = 0 ] && [ -z "${failed}" ] && grep -aq 'PROBE failed=0' "${dir}/dogfood-serial.log"; then
    echo "PASS: ${boot} boot with no failed units (serial log: ${dir}/dogfood-serial.log)"
elif [ "${status}" = 0 ]; then
    echo "FAIL: booted, but units failed:" >&2
    echo "${failed}" >&2
    status=1
else
    echo "FAIL: boot probe did not report within ${timeout_s}s (serial log: ${dir}/dogfood-serial.log)" >&2
    tail -n 40 "${dir}/dogfood-serial.log" >&2
fi
exit "${status}"
