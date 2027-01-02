#!/usr/bin/env bash
# End-to-end check of the offline USB installer in QEMU with Secure Boot:
#   1. boot bluefin-server-installer_<ver>.raw once so systemd-boot enrolls
#      the dev keys (secure-boot-enroll if-safe)
#   2. boot it with the target disk (blank, or not empty: DOGFOOD_TARGET) and
#      no network; the shipped systemd-sysinstall.service runs unattended,
#      erases the disk, installs exactly the ESP and usr slot A (+ verity),
#      and reboots
#   3. boot the target disk on its own: /usr must come from its
#      bluefin_usr_<ver> slot, the first boot creates slot B and the xfs root,
#      and no unit may fail
#   4. boot the target again with the installer still attached: /usr must
#      still come from the target, never from the installer's
#      bluefin-installer-usr partition
#   with <next> (the out-of-the-box update contract):
#   5. boot the target with a network: the update timers are on, the keyring
#      is the image's, and the login banner shows the version and "never"
#      checked. systemd-sysupdate.service (the unit the timer starts) must
#      then fail against an unreachable source and against a set signed by a
#      foreign key, each a failed unit and a banner error line, and finally
#      stage <next> from a local HTTP server; the banner shows it staged
#   6. boot the target: it must run <next> from slot B, bless the
#      boot-counted UKI, and the banner must show <next> with the persisted
#      last check and no error
#   DOGFOOD_SECURE_BOOT=off (no <next>, not prior-install) runs on firmware
#   without Secure Boot (OVMF_CODE_INSECURE) and skips step 1; step 2 then
#   boots the stick twice: the unattended install must be refused before any
#   disk write (#309), and then installs with the
#   bluefin.install-allow-insecure-boot credential
#   DOGFOOD_TARGET=prior-install (no <next>) instead adds:
#   5. install again from the stick onto that installed disk (ESP, both usr
#      slots, xfs root), which must erase it like a blank one (#359)
#   6. boot the reinstalled disk: a new root (boot 1), and step 3's checks
#   DOGFOOD_INSTALL=console (no <next>, not prior-install, Secure Boot on)
#   instead installs the way a person at the monitor does (#311): no
#   unattended credential; the test types on the guest keyboard (QEMU
#   monitor sendkey) and reads the monitor (tty1, mirrored to a virtio port):
#   2. stop the stock stick's systemd-boot countdown and pick the profile's
#      entry with the arrow keys (screendumps of each step; #450), then
#      pick the target among two disks by its number in the installer's disk
#      list (size, model, by-id name; a number not in the list, a word and
#      an empty answer are asked again), type "yes" at sysinstall's
#      confirmation, and see "installed ... remove the USB stick" before the
#      restart; the other disk stays untouched. Each of these screens is
#      also a screendump while it waits for its answer (#876):
#      <name>.screen-{disk-question,install-summary,install-done}.png
#      (plus home-server-options for DOGFOOD_PROFILE=home-server)
#   3. the first boot asks for a root password on tty1: an empty answer is
#      refused and asked again, twice in a row, and so are two different
#      passwords, then a password typed twice; the tty1 login
#      banner shows the hostname and IP address, a wrong password is refused,
#      and root logs in at tty1 with the password typed; screendumps
#      <name>.screen-{root-password,login-prompt,first-login}.png (#876)
#   DOGFOOD_CONSOLE_NOISE=1 adds bounded concurrent kernel/userspace errors
#   during the disk, summary and done prompts. DOGFOOD_CONSOLE_FAILURE=kernel
#   instead selects a nonexistent guest disk UKI: the real sysinstall fails
#   before its summary and any disk write; step 2 proves the error stays
#   visible and the machine stays up, then retains the logs and disposable
#   target without trying to boot it. DOGFOOD_CONSOLE_FAILURE=declined
#   answers "no" at the summary instead and proves the same, and
#   DOGFOOD_CONSOLE_FAILURE=unanswered presses Enter alone there;
#   DOGFOOD_CONSOLE_FAILURE=cancelled answers "q" at the disk question, so
#   sysinstall must never start. DOGFOOD_CONSOLE_FAILURE=no-disk attaches the
#   stick alone: the installer must say that it found no disk, without asking
#   for one or offering the stick, and sysinstall must never start.
#   DOGFOOD_CONSOLE_FAILURE=too-small makes the target 8G, less than the
#   install and its second usr slot need: sysinstall must refuse it before its
#   summary and any disk write. DOGFOOD_CONSOLE_FAILURE=home-server-cancelled
#   (DOGFOOD_PROFILE=home-server) answers the first Home Server question with a
#   word, which must be asked again, and then with "q": neither the disk
#   question nor sysinstall may start.
#   DOGFOOD_CONSOLE_DISKS=1 leaves the second disk out: the disk list must
#   then hold the target alone, Enter alone must pick it, and steps 2 to 4 go
#   on as above.
#   Every install also checks the "installed" screen, and every first boot
#   the serial console's login banner (hostname and IP address).
#   DOGFOOD_INSTALL=diskless-console (no <next>, blank target, Secure Boot on,
#   minimal profile) installs from a diskless boot instead of the stick, the
#   way a person at the monitor of a netbooted node does (#450). <dir> then
#   needs the netboot ESP and the OS DDI, which a local HTTP server serves:
#   1. enroll the Secure Boot keys from the netboot ESP
#   2. boot it diskless with the target and a second disk; root's password,
#      random for this run, reaches the node only hashed (the
#      passwd.hashed-password.root credential; masked in the CI log), and
#      the image keeps root locked otherwise. Log in as root at tty1, type
#      the commands "From a diskless node" in docs/skills/ddi-installer.md,
#      and answer systemd-sysinstall's questions: the target by its number
#      in the disk list, erase, register in the firmware, and "yes" after
#      the summary; then power off. The target must hold exactly the ESP and
#      usr slot A (+ verity), and the other disk stay blank; screendumps
#      <name>.screen-{diskless-install,diskless-summary}.png (#876)
#   3. boot the target on its own, as step 3 above
#   DOGFOOD_CONSOLE_FAILURE=declined answers "no" after the summary instead:
#   sysinstall must refuse, the shell must come back and both disks must stay
#   blank; screendump <name>.screen-diskless-declined.png. Step 3 is left out.
#   <next> is an image set with a higher version signed by the same key (dev
#   keys locally, as in CI), or "release": the transfers stay on the image's
#   own source (GitHub Releases) and the newest release must be found, staged
#   and booted; only an official stick proves the official contract this way.
#
# The kernel still has partition devices for a disk that is not empty when
# systemd-repart erases it; stock v261 then fails with "Device or resource
# busy" after wiping the disk (#359); the image's
# 90-bluefin-installer-forget-partitions.rules udev rule works around it.
#
# systemd-sysinstall is interactive on /dev/console. The test makes it
# unattended with a systemd.unit-dropin.systemd-sysinstall.service SMBIOS
# credential (installed as 50-credential.conf, after the image's
# 10-bluefin-installer.conf) that re-runs the image drop-in's ExecStart= with
# the target disk and --confirm=no appended (the image drop-in already passes
# --erase=yes --variables=yes), and with StandardInput=null: no prompt is left
# (the image drop-in also skips the erase question and reboots via
# SuccessAction=), so any prompt a regression adds fails at once instead of
# hanging.
#
# Usage: dogfood-installer.sh <dir with bluefin-server-installer_<ver>.raw> [<next dir>|release]
#        (DOGFOOD_INSTALL=diskless-console: <dir> with bluefin-server-netboot_<ver>.esp.raw
#        and bluefin-server_<ver>.raw)
# Environment:
#   DOGFOOD_PORT=<port>        HTTP port serving <next>, or <dir> to the diskless
#                              boot of DOGFOOD_INSTALL=diskless-console (default 8765)
#   DOGFOOD_STATE=<dir>        logs, target disk and UEFI vars (default dist/dogfood-installer)
#   DOGFOOD_TARGET_DISK=<file> target disk image, recreated (default <state>/target.raw)
#   DOGFOOD_TARGET=<kind>      what the target holds before the install:
#                              blank (default); foreign-gpt (another OS: GPT
#                              with a vfat ESP, ext4 /boot, swap, ext4 root);
#                              ext4 or xfs (one filesystem on the whole disk,
#                              no partition table); prior-install (steps 5-6:
#                              reinstall over the Bluefin install of steps 2-4;
#                              not with <next>)
#   DOGFOOD_TARGET_DEV=<path>  target device the installer is told to use
#                              (default /dev/disk/by-id/virtio-bluefin-target)
#   DOGFOOD_SYSINSTALL_ARGS=.. extra systemd-sysinstall arguments
#                              (default --confirm=no)
#   DOGFOOD_SYSINSTALL_CRED=0  do not pass the unattended drop-in credential
#   DOGFOOD_SECURE_BOOT=<mode> enforcing (default: the keys from step 1) or
#                              off (firmware without Secure Boot)
#   DOGFOOD_INSTALL=<mode>     unattended (default: the drop-in credential),
#                              console (typed at the monitor, see above) or
#                              diskless-console (from a diskless boot, see above)
#   DOGFOOD_CONSOLE_NOISE=0|1  concurrent error noise (default 0; console only)
#   DOGFOOD_CONSOLE_FAILURE=.. none (default), kernel (a wrong guest kernel
#                              payload path), declined ("no" at the summary),
#                              unanswered (Enter alone at the summary),
#                              cancelled ("q" at the disk question),
#                              no-disk (no disk but the stick attached),
#                              too-small (an 8G target; blank DOGFOOD_TARGET) or
#                              home-server-cancelled ("q" at the first Home
#                              Server question; DOGFOOD_PROFILE=home-server);
#                              console only (declined also with
#                              diskless-console), all before any disk write
#   DOGFOOD_CONSOLE_DISKS=2|1  disks the installer can offer (default 2); with 1,
#                              Enter alone picks it; console only, not with
#                              DOGFOOD_CONSOLE_FAILURE
#   DOGFOOD_CONSOLE_HOLD=<s>   hold each installer prompt (default 3; 2-8)
#   DOGFOOD_PROFILE=<id>      minimal (existing root scenarios) or home-server
#   DOGFOOD_MEM=<MiB>          guest memory (default 4096)
#   DOGFOOD_TIMEOUT=<s>        per-boot timeout (default 600; key enrollment: 120)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
dir="$(realpath "${1:?usage: $0 <artifact dir> [<next dir>|release]}")"
next="${2:-}"
next_ver=""
case "${next}" in
    "" | release) ;;
    *)
        next="$(realpath "${next}")"
        for f in "${next}"/bluefin-server-[0-9]*.efi; do
            [ -e "${f}" ] && { next_ver="${f##*/bluefin-server-}"; next_ver="${next_ver%.efi}"; }
        done
        [ -n "${next_ver}" ] || { echo "ERROR: no bluefin-server-<ver>.efi in ${next}" >&2; exit 1; } ;;
esac
port="${DOGFOOD_PORT:-8765}"
target_kind="${DOGFOOD_TARGET:-blank}"
case "${target_kind}" in
    blank|foreign-gpt|ext4|xfs|prior-install) ;;
    *) echo "ERROR: DOGFOOD_TARGET must be blank, foreign-gpt, ext4, xfs or prior-install, not '${target_kind}'" >&2; exit 1 ;;
esac
[ "${target_kind}" != prior-install ] || [ -z "${next}" ] \
    || { echo "ERROR: DOGFOOD_TARGET=prior-install does not combine with <next>" >&2; exit 1; }
secure_boot="${DOGFOOD_SECURE_BOOT:-enforcing}"
case "${secure_boot}" in
    enforcing) ;;
    off) [ -z "${next}" ] && [ "${target_kind}" != prior-install ] \
        || { echo "ERROR: DOGFOOD_SECURE_BOOT=off does not combine with <next> or prior-install" >&2; exit 1; } ;;
    *) echo "ERROR: DOGFOOD_SECURE_BOOT must be enforcing or off, not '${secure_boot}'" >&2; exit 1 ;;
esac
install_mode="${DOGFOOD_INSTALL:-unattended}"
case "${install_mode}" in
    unattended) ;;
    console) [ -z "${next}" ] && [ "${target_kind}" != prior-install ] && [ "${secure_boot}" = enforcing ] \
        || { echo "ERROR: DOGFOOD_INSTALL=console does not combine with <next>, prior-install or DOGFOOD_SECURE_BOOT=off" >&2; exit 1; } ;;
    diskless-console) [ -z "${next}" ] && [ "${target_kind}" = blank ] && [ "${secure_boot}" = enforcing ] \
        || { echo "ERROR: DOGFOOD_INSTALL=diskless-console needs a blank DOGFOOD_TARGET, Secure Boot and no <next>" >&2; exit 1; } ;;
    *) echo "ERROR: DOGFOOD_INSTALL must be unattended, console or diskless-console, not '${install_mode}'" >&2; exit 1 ;;
esac
console_noise="${DOGFOOD_CONSOLE_NOISE:-0}"
console_failure="${DOGFOOD_CONSOLE_FAILURE:-none}"
console_hold="${DOGFOOD_CONSOLE_HOLD:-3}"
console_disks="${DOGFOOD_CONSOLE_DISKS:-2}"
case "${console_noise}" in
    0|1) ;;
    *) echo "ERROR: DOGFOOD_CONSOLE_NOISE must be 0 or 1" >&2; exit 1 ;;
esac
case "${console_failure}" in
    none|kernel|declined|unanswered|cancelled|no-disk|too-small|home-server-cancelled) ;;
    *) echo "ERROR: DOGFOOD_CONSOLE_FAILURE must be none, kernel, declined, unanswered, cancelled, no-disk, too-small or home-server-cancelled" >&2; exit 1 ;;
esac
case "${console_hold}" in
    [2-8]) ;;
    *) echo "ERROR: DOGFOOD_CONSOLE_HOLD must be 2-8 seconds" >&2; exit 1 ;;
esac
case "${install_mode}/${console_noise}/${console_failure}" in
    console/*|*/0/none|diskless-console/0/declined) ;;
    *) echo "ERROR: console noise/failure requires DOGFOOD_INSTALL=console (diskless-console takes DOGFOOD_CONSOLE_FAILURE=declined only)" >&2; exit 1 ;;
esac
target_size=16G
if [ "${console_failure}" = too-small ]; then
    [ "${target_kind}" = blank ] \
        || { echo "ERROR: DOGFOOD_CONSOLE_FAILURE=too-small needs a blank DOGFOOD_TARGET" >&2; exit 1; }
    # Below the summed SizeMinBytes= of files/os/repart.d (about 9.3G), but
    # enough without slot B: an installer that may leave the slot out accepts it.
    target_size=8G
fi
case "${console_disks}" in
    2) ;;
    1) [ "${install_mode}" = console ] && [ "${console_failure}" = none ] \
        || { echo "ERROR: DOGFOOD_CONSOLE_DISKS=1 requires DOGFOOD_INSTALL=console and no DOGFOOD_CONSOLE_FAILURE" >&2; exit 1; } ;;
    *) echo "ERROR: DOGFOOD_CONSOLE_DISKS must be 1 or 2" >&2; exit 1 ;;
esac
# Monitor sockets must fit sun_path even when DOGFOOD_STATE is deeply nested.
monitor_socket_dir=""
profile="${DOGFOOD_PROFILE:-minimal}"
case "${profile}" in
    minimal|home-server) ;;
    *) echo "ERROR: DOGFOOD_PROFILE must be minimal or home-server" >&2; exit 1 ;;
esac
[ "${console_failure}" != home-server-cancelled ] || [ "${profile}" = home-server ] \
    || { echo "ERROR: DOGFOOD_CONSOLE_FAILURE=home-server-cancelled needs DOGFOOD_PROFILE=home-server" >&2; exit 1; }
[ "${install_mode}" != diskless-console ] || [ "${profile}" = minimal ] \
    || { echo "ERROR: DOGFOOD_INSTALL=diskless-console installs the minimal profile only" >&2; exit 1; }
steps=4
[ -z "${next}" ] || steps=6
[ "${target_kind}" != prior-install ] || steps=6
[ "${install_mode}" != diskless-console ] || steps=3
[ "${console_failure}" = none ] || steps=2
state="$(realpath -m "${DOGFOOD_STATE:-dist/dogfood-installer}")"
# Never recreate proof state inside, or above, the exported source image set.
[[ "${dir}/" != "${state}/"* ]] \
    || { echo "ERROR: DOGFOOD_STATE contains the source image set" >&2; exit 1; }
mem="${DOGFOOD_MEM:-4096}"
timeout_s="${DOGFOOD_TIMEOUT:-600}"
target_serial=bluefin-target
target_dev="${DOGFOOD_TARGET_DEV:-/dev/disk/by-id/virtio-${target_serial}}"
install_args="${DOGFOOD_SYSINSTALL_ARGS:---confirm=no}"
dropin_src="${here}/../files/os/systemd/system/systemd-sysinstall.service.d/10-bluefin-installer.conf"

if [ "${install_mode}" = diskless-console ]; then
    # shellcheck disable=SC2012 # release file names have no odd characters
    esp="$(ls "${dir}"/bluefin-server-netboot_*.esp.raw 2>/dev/null | tail -n1)" \
        || { echo "ERROR: no bluefin-server-netboot_<ver>.esp.raw in ${dir}" >&2; exit 1; }
    ver="${esp##*/bluefin-server-netboot_}"; ver="${ver%.esp.raw}"
    [ -f "${dir}/bluefin-server_${ver}.raw" ] || { echo "ERROR: no bluefin-server_${ver}.raw in ${dir}" >&2; exit 1; }
else
    # shellcheck disable=SC2012 # release file names have no odd characters
    installer="$(ls "${dir}"/bluefin-server-installer_*.raw 2>/dev/null | tail -n1)" \
        || { echo "ERROR: no bluefin-server-installer_<ver>.raw in ${dir}" >&2; exit 1; }
    ver="${installer##*/bluefin-server-installer_}"; ver="${ver%.raw}"
fi

# shellcheck source=scripts/dogfood-firmware.sh
. "${here}/dogfood-firmware.sh"
code="$(ovmf_code)" || exit 1
vars_tmpl="$(ovmf_vars)" || exit 1
machine=(-machine "q35,smm=on,accel=kvm" -global "driver=cfi.pflash01,property=secure,value=on")
if [ "${secure_boot}" = off ]; then
    code="$(ovmf_code_insecure)" || exit 1
    machine=(-machine "q35,accel=kvm")
fi

rm -rf "${state}"
mkdir -p "${state}"
target="$(realpath -m "${DOGFOOD_TARGET_DISK:-${state}/target.raw}")"
[[ "${target}" != "${dir}/"* ]] \
    || { echo "ERROR: DOGFOOD_TARGET_DISK is inside the source image set" >&2; exit 1; }
[ -b "${target}" ] && { echo "ERROR: ${target} is a block device; use a disk image file" >&2; exit 1; }
[ "${console_failure}" = none ] || [[ "${target}" == "${state}/"* ]] \
    || { echo "ERROR: forced failure requires a disposable target inside DOGFOOD_STATE" >&2; exit 1; }
rm -f "${target}"
truncate -s "${target_size}" "${target}"
vars="${state}/vars.fd"
cp "${vars_tmpl}" "${vars}"

# Unattended runs reuse the Homelab harness's default selection on a scratch
# copy of the stick; signed UKIs and release artifacts stay intact. Console
# runs boot the stock stick and pick the profile in its menu (boot_menu).
if [ "${install_mode}" = unattended ]; then
    cp --reflink=auto "${installer}" "${state}/installer.raw"
    installer="${state}/installer.raw"
    esp_offset="$(sfdisk --json "${installer}" | python3 -c 'import json,sys; print(next(p["start"] for p in json.load(sys.stdin)["partitiontable"]["partitions"] if p.get("name") == "bluefin-installer") * 512)')"
    printf 'timeout 3\nconsole-mode keep\nsecure-boot-enroll if-safe\ndefault bluefin-server-installer_*@%s\n' "${profile}" > "${state}/loader.conf"
    mcopy -o -i "${installer}@@${esp_offset}" "${state}/loader.conf" ::/loader/loader.conf
fi

fail() {
    echo "FAIL: $* (logs: ${state})" >&2
    [ -z "${qemu_pid:-}" ] || kill "${qemu_pid}" 2>/dev/null || true
    exit 1
}
# Never leave a guest or the release server behind, whatever ends the script
# (fail, set -e, an early PASS, a signal): an orphaned QEMU keeps its disks
# and port. Only kill PIDs that are set; `kill 0` signals the process group.
# shellcheck disable=SC2329 # the EXIT trap below runs it
cleanup() {
    local pid
    for pid in ${qemu_pid:-} ${http_pid:-}; do
        kill "${pid}" 2>/dev/null || true
        wait "${pid}" 2>/dev/null || true
    done
    [ -z "${monitor_socket_dir:-}" ] || rm -rf "${monitor_socket_dir}"
}
trap cleanup EXIT

# put_fs <start MiB> <size MiB> <mkfs command...>: make a filesystem in a
# scratch file and write it into the target at that offset.
put_fs() {
    local start="$1" size="$2" img="${state}/part.img"; shift 2
    rm -f "${img}"
    truncate -s "${size}M" "${img}"
    chmod 0600 "${img}"
    "$@" "${img}" >/dev/null 2>"${state}/part.err" || { cat "${state}/part.err" >&2; fail "$*"; }
    dd if="${img}" of="${target}" bs=1M seek="${start}" conv=notrunc,sparse status=none
    rm -f "${img}"
}

case "${target_kind}" in
    foreign-gpt)
        mkdir -p "${state}/foreign-root/etc"
        printf 'ID=foreign\nNAME="Another OS"\n' > "${state}/foreign-root/etc/os-release"
        sfdisk -q "${target}" <<'EOF'
label: gpt
start=1MiB, size=600MiB, type=uefi, name="EFI System Partition"
start=601MiB, size=1024MiB, type=linux, name=boot
start=1625MiB, size=1024MiB, type=swap, name=swap
start=2649MiB, size=8192MiB, type=linux, name=root
EOF
        put_fs 1 600 mkfs.vfat -F 32 -n EFI
        put_fs 601 1024 mkfs.ext4 -q -F -L boot
        put_fs 1625 1024 mkswap -L swap
        put_fs 2649 8192 mkfs.ext4 -q -F -L root -d "${state}/foreign-root"
        ;;
    ext4) mkfs.ext4 -q -F -L data "${target}" >/dev/null ;;
    xfs) mkfs.xfs -q -f -L data "${target}" >/dev/null ;;
esac
echo "==> target disk: ${target_kind}"
blkid -p "${target}" 2>/dev/null | sed 's/^/    /' || true
sfdisk -l "${target}" 2>/dev/null | sed -n '/^Device/,$p' | sed 's/^/    /' || true

cred() { printf 'type=11,value=io.systemd.credential.binary:%s=%s' "$1" "$(base64 -w0 < "$2")"; }
countme_off="$(dogfood_countme_off "${state}/no-countme.conf")"

# shellcheck disable=SC2054 # commas belong to the QEMU options
qemu=(qemu-system-x86_64
    "${machine[@]}" -cpu host -m "${mem}" -smp 2
    -drive if=pflash,format=raw,unit=0,readonly=on,file="${code}"
    -drive if=pflash,format=raw,unit=1,file="${vars}"
    -display none -no-reboot
    -smbios "$(cred systemd.unit-dropin.projectbluefin-countme.service "${countme_off}")"
    )
# shellcheck disable=SC2054 # commas belong to the QEMU options
disk=(-drive "if=none,id=target,format=raw,file=${target}"
      -device "virtio-blk-pci,drive=target,serial=${target_serial}")
# The medium step 1 enrolls the Secure Boot keys from: the stick, or the
# netboot ESP that diskless-console then boots, as the disk the firmware
# boots first. snapshot=on keeps the release artifact untouched.
if [ "${install_mode}" = diskless-console ]; then
    medium_name="netboot ESP"
    # shellcheck disable=SC2054 # commas belong to the QEMU options
    medium=(-drive "if=none,id=esp,format=raw,snapshot=on,file=${esp}"
            -device virtio-blk-pci,drive=esp,serial=bluefin-netboot,bootindex=1)
else
    medium_name="installer"
    # shellcheck disable=SC2054 # commas belong to the QEMU options
    stick=(-drive "if=none,id=stick,format=raw,snapshot=on,file=${installer}"
           -device virtio-blk-pci,drive=stick,serial=bluefin-installer)
    medium=("${stick[@]}")
fi

# boot_start <name> <qemu args...>: start QEMU in the background. Serial logs
# land in ${state}/<name>.*.log; the monitor (what a person sees on tty1)
# in <name>.screen.log, through a virtio port the dogfood-screen.service
# credential writes to. One private short socket serves every boot's QEMU
# monitor, including guest keyboard input (type_keys).
boot_start() {
    local name="$1"; shift
    local log="${state}/${name}"
    [ -n "${monitor_socket_dir:-}" ] || monitor_socket_dir="$(mktemp -d /tmp/bluefin-console.XXXXXX)"
    monitor_path="${monitor_socket_dir}/qemu.mon"
    rm -f "${monitor_path}"
    "${qemu[@]}" "$@" \
        -serial "file:${log}.ttyS0" -serial "file:${log}.ttyS1" -serial "file:${log}.ttyS2" \
        -monitor "unix:${monitor_path},server=on,wait=off" \
        -device virtio-serial-pci,id=dogfood-vser \
        -chardev "file,id=dogfood-screen,path=${log}.screen.log" \
        -device virtserialport,bus=dogfood-vser.0,chardev=dogfood-screen,name=dogfood.screen \
        </dev/null >"${log}.qemu.log" 2>&1 &
    qemu_pid=$! qemu_deadline=$(( $(date +%s) + timeout_s )) screen_seen=0
}

# boot_wait <name> <done-regex> [<serial>]: wait until QEMU exits (-no-reboot
# turns every reboot into an exit), <done-regex> shows up in the <serial> log
# (default ttyS1), or the timeout hits.
boot_wait() {
    local name="$1" done_re="$2" serial="${3:-ttyS1}"
    local log="${state}/${name}"
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${qemu_deadline}" ]; do
        # A few seconds of grace so the journal mirror catches up.
        [ -n "${done_re}" ] && grep -aqE "${done_re}" "${log}.${serial}" 2>/dev/null && { sleep 3; break; }
        sleep 2
    done
    local timed_out=0 shutdown_failed=0
    if kill -0 "${qemu_pid}" 2>/dev/null; then
        if [ "$(date +%s)" -ge "${qemu_deadline}" ]; then
            timed_out=1
        elif [ "${serial}" = ttyS0 ]; then
            # Enrollment is a firmware-only reset; no guest filesystem is open.
            kill "${qemu_pid}" 2>/dev/null || true
        else
            # A result is not a power cut: let the guest flush and stop normally.
            python3 - "${monitor_path:-${log}.mon}" <<'PY' || fail "${name}: cannot request orderly shutdown"
import socket, sys
with socket.socket(socket.AF_UNIX) as monitor:
    monitor.settimeout(5)
    monitor.connect(sys.argv[1])
    monitor.recv(4096)
    monitor.sendall(b"system_powerdown\n")
PY
            local shutdown_deadline=$(( $(date +%s) + 120 ))
            while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${shutdown_deadline}" ]; do
                sleep 1
            done
            kill -0 "${qemu_pid}" 2>/dev/null && shutdown_failed=1
        fi
        if [ "${timed_out}" = 1 ] || [ "${shutdown_failed}" = 1 ]; then
            kill "${qemu_pid}" 2>/dev/null || true
        fi
    fi
    wait "${qemu_pid}" 2>/dev/null || true
    for s in ttyS0 ttyS1 ttyS2; do
        sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g; s/\x1bP[^\x1b]*\x1b\\//g' "${log}.${s}" 2>/dev/null \
            | tr -d '\r' > "${log}.${s}.log" || true
        rm -f "${log}.${s}"
    done
    rm -f "${monitor_path:-${log}.mon}"
    grep -aoE 'PROBE[ -].*' "${log}.ttyS1.log" || true
    [ "${timed_out}" = 0 ] || { tail -n 40 "${log}.ttyS0.log" >&2; fail "${name}: no result within ${timeout_s}s"; }
    [ "${shutdown_failed}" = 0 ] || fail "${name}: guest ignored orderly ACPI shutdown"
}

# boot <name> <done-regex> <qemu args...>
boot() {
    local name="$1" done_re="$2"; shift 2
    boot_start "${name}" "$@"
    boot_wait "${name}" "${done_re}"
}

# wait_screen <name> <ERE> [<seconds>]: wait until a snapshot of the monitor
# taken since the last wait_screen shows <ERE> (each snapshot is the whole
# screen, so text still on screen shows up again in the next one).
wait_screen() {
    local f="${state}/$1.screen.log" deadline=$(( $(date +%s) + ${3:-300} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        if tail -c "+$(( screen_seen + 1 ))" "${f}" 2>/dev/null | grep -aqE -- "$2"; then
            screen_seen="$(stat -c %s "${f}")"
            return 0
        fi
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${f}" >&2 || true
    fail "$1: the monitor never showed '$2'"
}

# wait_prompt <name> <ERE> [<seconds>] [console]: wait until the cursor line
# matches <ERE>; console requires a completed screen+metadata frame.
wait_prompt() {
    local deadline=$(( $(date +%s) + ${3:-300} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        awk -v framed="${4:-}" '/^=== screen /{y=$NF; n=0; line=""; next} /^=== console .* noise=[0-9]+$/{last=line; complete=1; next} {n++; if (n == y + 1) line=$0} END{if (complete) print last; else if (framed != "console") print line}' \
            "${state}/$1.screen.log" 2>/dev/null | grep -aqE -- "$2" && return 0
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the monitor never asked '$2'"
}

# last_screen <name>: the newest snapshot of the monitor.
last_screen() { awk '/^=== screen /{buf=""; next} /^=== console .* noise=[0-9]+$/{last=buf; complete=1; next} {buf=buf $0 "\n"} END{printf "%s", complete ? last : buf}' "${state}/$1.screen.log"; }

# wait_question <name> <text> [<seconds>]: wait until the newest snapshot of
# the monitor shows <text>, however the console wrapped it: systemd-sysinstall
# asks questions wider than the screen. Whitespace is ignored on both sides,
# since a wrapped line loses its trailing blanks.
wait_question() {
    local want="${2//[[:space:]]/}" deadline=$(( $(date +%s) + ${3:-300} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        [[ "$(last_screen "$1" 2>/dev/null | tr -d '[:space:]')" == *"${want}"* ]] && return 0
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the monitor never showed '$2'"
}

# Commit text and metadata together only when a full console trailer arrives.
last_console_frame() {
    awk '/^=== screen /{buf=""; next} /^=== console .* noise=[0-9]+$/{last=$0 "\n" buf; complete=1; next} {buf=buf $0 "\n"} END{if (complete) printf "%s", last}' \
        "${state}/$1.screen.log"
}

# Hold the actual foreground VT, not a substring retained from an older
# snapshot, while kernel/userspace errors are emitted concurrently.
hold_console() {
    local name="$1" phase="$2" prompt="$3" deadline=$(( $(date +%s) + console_hold ))
    local frame screen proof tick last_tick="" samples=0 first_noise="" noise="" first_tick=""
    while [ "$(date +%s)" -lt "${deadline}" ]; do
        kill -0 "${qemu_pid}" 2>/dev/null || fail "${name}: machine exited at ${phase}"
        frame="$(last_console_frame "${name}")"
        proof="${frame%%$'\n'*}"; screen="${frame#*$'\n'}"
        printf '%s\n' "${screen}" | grep -qE -- "${prompt}" || fail "${name}: ${phase} prompt left the current screen"
        ! printf '%s\n' "${screen}" | grep -qF 'DOGFOOD-CONSOLE-NOISE' || fail "${name}: injected errors reached the ${phase} screen"
        if [ "${phase}" = disk ]; then
            ! printf '%s\n' "${screen}" | grep -qE 'systemd-gpt-auto-generator|No root/usr partition|failed with exit status|Failed to preset' \
                || fail "${name}: early boot generator/preset errors remain above the disk chooser"
        fi
        # systemd-mute-console notifies READY before the kernel loglevel
        # drops, so the first frame can still show the old printk value with
        # mute=active; only a later frame proves the console is not muted.
        if [ "${phase}" != failure ] && [ "${samples}" -ge 1 ]; then
            printf '%s\n' "${proof}" | grep -qE 'printk=0 mute=active ' \
                || fail "${name}: console is not muted at ${phase}: ${proof}"
        fi
        tick="${proof#=== console }"; tick="${tick%% *}"
        noise="${proof##* noise=}"
        if [ "${tick}" != "${last_tick}" ]; then
            samples=$(( samples + 1 )); last_tick="${tick}"
            [ -n "${first_tick}" ] || first_tick="${tick}"
            [ -n "${first_noise}" ] || first_noise="${noise}"
        fi
        sleep 0.5
    done
    [ "${samples}" -ge 2 ] || fail "${name}: no live console snapshots during ${phase} hold"
    if [ "${console_noise}" = 1 ]; then
        [ "${noise}" -gt "${first_noise}" ] || fail "${name}: no concurrent errors during ${phase} hold"
        sleep 1
        # The extra grace period must not let errors replace the prompt.
        frame="$(last_console_frame "${name}")"; screen="${frame#*$'\n'}"
        printf '%s\n' "${screen}" | grep -qE -- "${prompt}" || fail "${name}: ${phase} prompt left the current screen"
        ! printf '%s\n' "${screen}" | grep -qF 'DOGFOOD-CONSOLE-NOISE' || fail "${name}: injected errors reached the ${phase} screen"
        grep -aqF "DOGFOOD-CONSOLE-NOISE kernel ${noise}" "${state}/${name}.ttyS2" \
            || fail "${name}: kernel errors at ${phase} are missing from the journal mirror"
        grep -aqF "DOGFOOD-CONSOLE-NOISE userspace ${noise}" "${state}/${name}.ttyS2" \
            || fail "${name}: userspace errors at ${phase} are missing from the journal mirror"
    fi
    printf 'PROBE console-%s=%s..%s noise=%s..%s %s\n' \
        "${phase}" "${first_tick}" "${last_tick}" "${first_noise}" "${noise}" "${proof#=== console }" | tee -a "${state}/${name}.console-proof.log"
}

# type_keys <name> <text>: type <text> on the guest's keyboard (US layout)
# through the QEMU monitor (sendkey); a newline is Enter, \x15 is Ctrl-U
# (systemd's prompts erase their preselected answer with it). Widen the
# per-key gap while console noise is active: the injected errors can make the
# guest miss a scancode, and a 16-character password typed at the default gap
# lost one keystroke under noise, so the two password prompts did not match
# (#600).
type_keys() {
    python3 - "${monitor_path:-${state}/$1.mon}" "$2" "${console_noise:-0}" <<'PY'
import socket, sys, time
keys = {" ": "spc", "\n": "ret", "\x15": "ctrl-u", "-": "minus", ".": "dot", "/": "slash", "=": "equal",
        ",": "comma", ";": "semicolon", "'": "apostrophe", "`": "grave_accent", "\\": "backslash",
        "[": "bracket_left", "]": "bracket_right"}
shifted = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
           "_": "minus", "+": "equal", ":": "semicolon", '"': "apostrophe", "~": "grave_accent", "|": "backslash",
           "{": "bracket_left", "}": "bracket_right", "<": "comma", ">": "dot", "?": "slash"}


def key(ch):
    if ch in keys:
        return keys[ch]
    if ch in shifted:
        return "shift-" + shifted[ch]
    if ch.isascii() and ch.isupper():
        return "shift-" + ch.lower()
    if ch.isascii() and ch.isalnum():
        return ch
    sys.exit(f"type_keys: no key for {ch!r}")


typed = [key(ch) for ch in sys.argv[2]]
gap = 0.35 if sys.argv[3] == "1" else 0.15
with socket.socket(socket.AF_UNIX) as s:
    s.connect(sys.argv[1])
    for k in typed:
        s.sendall(f"sendkey {k}\n".encode())
        time.sleep(gap)
    time.sleep(0.5)
PY
}

# monitor_send <name> <command>...: run QEMU monitor commands, one at a time.
monitor_send() {
    python3 - "${monitor_path:-${state}/$1.mon}" "${@:2}" <<'PY'
import socket, sys, time
with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(5)
    s.connect(sys.argv[1])
    for command in sys.argv[2:]:
        s.sendall(command.encode() + b"\n")
        time.sleep(0.3)
    time.sleep(0.5)
PY
}

# framebuffer_capture <name> <file> <what>: the machine's screen (QEMU keeps
# a framebuffer without a display), dumped as PPM by the monitor and saved as
# a PNG in <file> (the temporary PPM is removed); no file is a failure.
framebuffer_capture() {
    local f="$2" raw="${2%.png}.ppm" n
    rm -f "${f}" "${raw}"
    monitor_send "$1" "screendump ${raw}"
    for (( n=0; n<20; n++ )); do
        [ -s "${raw}" ] && break
        sleep 0.5
    done
    [ -s "${raw}" ] || fail "$1: no screendump of $3"
    python3 - "${raw}" "${f}" <<'PY'
import struct, sys, zlib

data = open(sys.argv[1], "rb").read()
i, n, tokens = 0, len(data), []
while len(tokens) < 4:
    while i < n and data[i] in b" \t\r\n":
        i += 1
    if i < n and data[i] == ord("#"):
        while i < n and data[i] != ord("\n"):
            i += 1
        continue
    j = i
    while j < n and data[j] not in b" \t\r\n#":
        j += 1
    tokens.append(data[i:j])
    i = j
magic, w, h, maxval = tokens[0], int(tokens[1]), int(tokens[2]), int(tokens[3])
i += 1 if i < n and data[i] in b" \t\r\n" else 0
if magic == b"P6":
    rgb = data[i:i + w * h * 3]
elif magic == b"P3":
    rgb = bytes(int(v) for v in data[i:].split()[:w * h * 3])
else:
    raise SystemExit(f"unsupported PPM format: {magic!r}")
if maxval != 255:
    rgb = bytes((b * 255) // maxval for b in rgb)
stride = w * 3
if len(rgb) != stride * h:
    raise SystemExit(f"truncated PPM: {len(rgb)} of {stride * h} bytes")
raw_rows = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(h))

def chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack("!I", len(payload)) + tag + payload + struct.pack("!I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

ihdr = struct.pack("!IIBBBBB", w, h, 8, 2, 0, 0, 0)
png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_rows, 9)) + chunk(b"IEND", b"")
open(sys.argv[2], "wb").write(png)
PY
    rm -f "${raw}"
    [ -s "${f}" ] || fail "$1: no screendump of $3"
}

# menu_capture <name> <step>: the firmware's boot menu in
# <name>.boot-menu-<step>.png.
menu_capture() {
    framebuffer_capture "$1" "${state}/$1.boot-menu-$2.png" "the boot menu ($2)"
}

# screen_capture <name> <step>: the screen while it waits for an answer, in
# <name>.screen-<step>.png, a picture of each installer step for the guide.
screen_capture() {
    framebuffer_capture "$1" "${state}/$1.screen-$2.png" "the screen ($2)"
}

# boot_menu <name> <entry>: pick entry <entry> (from 0) of the stick's stock
# systemd-boot menu the way a person does, within loader.conf's three-second
# timeout (#450). OVMF mirrors the menu to the firmware console (ttyS0), so
# its countdown says when the menu is up. End stops the countdown, pressed
# twice in case the key that stops it is used up. The menu must then hold
# still past the timeout, offer the installer's other profiles, and move
# with Home and Down; Enter boots the highlighted entry. The pre-Linux menu
# has no /dev/vcs, so each step is a screendump: <name>.boot-menu-*.png.
boot_menu() {
    local name="$1" entry="$2" raw="${state}/$1.ttyS0" deadline=$(( $(date +%s) + 120 )) keys=(home) n title
    until grep -aq 'Boot in [0-9]' "${raw}" 2>/dev/null; do
        kill -0 "${qemu_pid}" 2>/dev/null || fail "${name}: the machine exited before the boot menu"
        [ "$(date +%s)" -lt "${deadline}" ] || fail "${name}: systemd-boot never counted down on the firmware console"
        sleep 0.1
    done
    monitor_send "${name}" "sendkey end" "sendkey end"
    menu_capture "${name}" stopped
    # Past the timeout: a countdown still running would have booted by now.
    sleep 4
    menu_capture "${name}" held
    cmp -s "${state}/${name}.boot-menu-stopped.png" "${state}/${name}.boot-menu-held.png" \
        || fail "${name}: the boot menu did not stop its countdown"
    for title in 'Bluefin Home Server' 'Homelab: control plane' 'Homelab: node'; do
        grep -aqF "${title}" "${raw}" || fail "${name}: the boot menu does not offer '${title}'"
    done
    for (( n=0; n<entry; n++ )); do keys+=(down); done
    monitor_send "${name}" "${keys[@]/#/sendkey }"
    menu_capture "${name}" selected
    ! cmp -s "${state}/${name}.boot-menu-held.png" "${state}/${name}.boot-menu-selected.png" \
        || fail "${name}: the boot menu highlight did not move"
    monitor_send "${name}" "sendkey ret"
    printf 'PROBE boot-menu entry=%s keys=end,end,%s,ret\n' "${entry}" "$(IFS=,; echo "${keys[*]}")" \
        | tee -a "${state}/${name}.console-proof.log"
}

# The monitor (the foreground VT: the installer's /dev/console, the installed
# disk's tty1) as text on the dogfood.screen virtio port, whenever it changes.
# Started early (sysinit.target), so it sees the first-boot prompt.
cat > "${state}/screen.sh" <<'SCREEN'
export LC_ALL=C
port=/dev/virtio-ports/dogfood.screen last=""
console=0 failed_probe=0
[ ! -r "${CREDENTIALS_DIRECTORY}/dogfood.console" ] || console=1
while :; do
    if [ -w "${port}" ] && [ -r /dev/vcsa ]; then
        # vcsa starts with the screen's rows, columns and the cursor's x, y.
        read -r rows cols x y < <(od -An -tu1 -N4 /dev/vcsa)
        screen="rows ${rows} cols ${cols} x ${x} cursor ${y}
$(tr '\000-\037\177-\377' '?' < /dev/vcs | fold -w "${cols:-80}" | sed 's/ *$//')"
        if [ "${console}" = 1 ] || [ "${screen}" != "${last}" ]; then
            printf '=== screen %s %s\n' "$(cut -d' ' -f1 /proc/uptime)" "${screen}" > "${port}"
            last="${screen}"
            if [ "${console}" = 1 ]; then
                read -r printk _ < /proc/sys/kernel/printk
                mute="$(systemctl show -P ActiveState bluefin-installer-mute-console.service)"
                noise="$(cat /run/dogfood-console-noise 2>/dev/null || echo 0)"
                printf '=== console %s printk=%s mute=%s noise=%s\n' \
                    "$(cut -d' ' -f1 /proc/uptime)" "${printk}" "${mute}" "${noise}" > "${port}"
                if [ "${failed_probe}" = 0 ] && [ "$(systemctl show -P ActiveState systemd-sysinstall.service)" = failed ]; then
                    failed_probe=1
                    {
                        echo "PROBE failure-result=$(systemctl show -P Result systemd-sysinstall.service) status=$(systemctl show -P ExecMainStatus systemd-sysinstall.service) action=$(systemctl show -P FailureAction systemd-sysinstall.service)"
                        echo "PROBE failure-done-invocation=$(systemctl show -P InvocationID bluefin-installer-done.service)"
                        if journalctl -b -u systemd-sysinstall.service --no-pager -o cat | grep -qE 'Main process exited.*status=[1-9]|Failed with result .exit-code.'; then
                            echo "PROBE failure-journal=retained"
                        fi
                        journalctl -b -u systemd-sysinstall.service --no-pager -o cat | sed 's/^/PROBE-LOG failure-journal /'
                        target="$(sed -n 's/^BLUEFIN_INSTALL_TARGET=//p' /run/bluefin-installer-disk/sysinstall.env)"
                        udevadm settle -t 10 || true
                        echo "PROBE failure-parts=$(lsblk -rno TYPE "${target}" | grep -cx part) decoy-parts=$(lsblk -rno TYPE /dev/disk/by-id/virtio-bluefin-decoy | grep -cx part)"
                        sed 's/^/PROBE-LOG failure-disk-choice /' /run/bluefin-installer-disk/sysinstall.env
                    } > /dev/ttyS1 2>&1
                fi
                # Cancelled at the disk question, or at a Home Server question
                # before it: sysinstall never starts, so it never fails. The
                # failed unit's runtime directory is gone and names no target:
                # look at both disks by name, and count them, since a missing
                # disk has no partitions either.
                for unit in bluefin-installer-disk.service bluefin-home-server-install.service; do
                    [ "${failed_probe}" = 0 ] && [ "$(systemctl show -P ActiveState "${unit}")" = failed ] || continue
                    failed_probe=1
                    target=/dev/disk/by-id/virtio-bluefin-target decoy=/dev/disk/by-id/virtio-bluefin-decoy
                    {
                        echo "PROBE cancel-result=$(systemctl show -P Result "${unit}") status=$(systemctl show -P ExecMainStatus "${unit}") action=$(systemctl show -P FailureAction "${unit}")"
                        echo "PROBE cancel-sysinstall-state=$(systemctl show -P ActiveState systemd-sysinstall.service) invocation=$(systemctl show -P InvocationID systemd-sysinstall.service)"
                        echo "PROBE cancel-disk-choice=$(grep -s '^BLUEFIN_INSTALL_TARGET=' /run/bluefin-installer-disk/sysinstall.env)"
                        echo "PROBE failure-done-invocation=$(systemctl show -P InvocationID bluefin-installer-done.service)"
                        udevadm settle -t 10 || true
                        echo "PROBE cancel-disks=$(lsblk -dnro TYPE "${target}" "${decoy}" | grep -cx disk)"
                        echo "PROBE failure-parts=$(lsblk -rno TYPE "${target}" | grep -cx part) decoy-parts=$(lsblk -rno TYPE "${decoy}" | grep -cx part)"
                    } > /dev/ttyS1 2>&1
                done
            fi
        fi
    fi
    sleep 0.5
done
SCREEN
cat > "${state}/screen.service" <<'UNIT'
[Unit]
Description=Dogfood monitor mirror
DefaultDependencies=no
Conflicts=shutdown.target
Before=shutdown.target
[Service]
ImportCredential=dogfood.screen
ImportCredential=dogfood.console
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/dogfood.screen
UNIT
printf '[Unit]\nWants=dogfood-screen.service\n' > "${state}/screen-wants.conf"
screen_creds=(
    -smbios "$(cred dogfood.screen "${state}/screen.sh")"
    -smbios "$(cred systemd.extra-unit.dogfood-screen.service "${state}/screen.service")"
    -smbios "$(cred systemd.unit-dropin.sysinit.target~dogfood-screen "${state}/screen-wants.conf")"
)

if [ "${secure_boot}" = off ]; then
    echo "==> 1/${steps} firmware without Secure Boot (${code##*/}): nothing to enroll"
else
    echo "==> 1/${steps} enroll Secure Boot keys from the ${medium_name} (${ver})"
    # systemd-boot says "successfully enrolled" on the firmware console once
    # db, KEK and PK are written, then resets, which -no-reboot turns into an
    # exit; OVMF sometimes hangs in that reset instead, so the message ends
    # the boot. Enrolling takes seconds, not the per-boot timeout.
    timeout_s=120 boot_start 1-enroll "${medium[@]}" -nic none
    timeout_s=120 boot_wait 1-enroll 'successfully enrolled' ttyS0
    grep -aq 'successfully enrolled' "${state}/1-enroll.ttyS0.log" || fail "key enrollment"
fi
# Firmware state right after enrollment: no boot entry for the target yet.
cp "${vars}" "${state}/vars-enrolled.fd"

exec_start="$(sed -n 's/^ExecStart=\(..*\)$/\1/p' "${dropin_src}" | tail -n1)"
[ -n "${exec_start}" ] || fail "no ExecStart= in ${dropin_src}"
cat > "${state}/sysinstall.conf" <<EOF
[Unit]
Wants=dogfood-journal.service

[Service]
StandardInput=null
StandardError=journal+console
ExecStartPre=/bin/bash -c 'lsblk -o NAME,PARTLABEL,FSTYPE,SIZE ${target_dev} | sed "s/^/PROBE-LOG before-install /" >/dev/ttyS1'
ExecStart=
ExecStart=${exec_start} ${install_args} ${target_dev}
ExecStopPost=/bin/bash -c 'exec >/dev/ttyS1 2>&1; echo "PROBE sysinstall=\$\${SERVICE_RESULT} \$\${EXIT_STATUS}"; udevadm settle -t 10 || true; echo "PROBE installed-slot-b=\$\$(lsblk -rno PARTLABEL ${target_dev} | grep -cx _empty) installed-parts=\$\$(lsblk -rno TYPE ${target_dev} | grep -cx part)"; lsblk -o NAME,PARTLABEL,FSTYPE,SIZE ${target_dev} | sed "s/^/PROBE-LOG installed /"'
EOF
# The mirror opens the journal only after journald flushed it to /var: a
# `journalctl -f` started while /var/log/journal does not exist yet never
# watches it, and once the flush drops the runtime journal in /run it shows
# nothing more, while still running (#550). -b replays the whole boot, so
# starting a little later loses nothing.
cat > "${state}/journal.service" <<'EOF'
[Unit]
Description=Dogfood journal mirror on ttyS2
DefaultDependencies=no
After=systemd-journal-flush.service
[Service]
ExecStart=journalctl -b -f --no-pager -o short-monotonic
StandardOutput=tty
TTYPath=/dev/ttyS2
EOF
# Wanted by sysinit.target too: the console install has no sysinstall drop-in.
printf '[Unit]\nWants=dogfood-journal.service\n' > "${state}/journal-wants.conf"
journal_creds=(-smbios "$(cred systemd.extra-unit.dogfood-journal.service "${state}/journal.service")"
    -smbios "$(cred systemd.unit-dropin.sysinit.target~dogfood-journal "${state}/journal-wants.conf")")
install_creds=("${journal_creds[@]}")
# systemd-firstboot prompts on the installer console first; answer it the
# unattended way. sysinstall copies locale, keymap and timezone to the target.
# Do not pass passwd.hashed-password.root into console installs: Home Server
# forwards passwd.hashed-password.* to the target disk, which would lock root
# and suppress the first-boot root-password prompt on tty1.
printf '%s' '!*' > "${state}/passwd.hashed-password.root"
for kv in firstboot.locale=C.UTF-8 firstboot.keymap=us firstboot.timezone=UTC; do
    printf '%s' "${kv#*=}" > "${state}/${kv%%=*}"
    install_creds+=(-smbios "$(cred "${kv%%=*}" "${state}/${kv%%=*}")")
done
if [ "${install_mode}" != console ]; then
    install_creds+=(-smbios "$(cred passwd.hashed-password.root "${state}/passwd.hashed-password.root")")
fi
install_creds+=("${screen_creds[@]}")
if [ "${install_mode}" = console ]; then
    printf 1 > "${state}/console"
    install_creds+=(-smbios "$(cred dogfood.console "${state}/console")")
fi
if [ "${console_noise}" = 1 ]; then
    cat > "${state}/noise.sh" <<'NOISE'
# Bounded even if the host stops answering; preserve errors in the journal,
# never write directly to the tty that the installer is trying to protect.
for (( n=1; n<=2400; n++ )); do
    printf '<3>DOGFOOD-CONSOLE-NOISE kernel %s\n' "${n}" > /dev/kmsg
    printf 'DOGFOOD-CONSOLE-NOISE userspace %s\n' "${n}" | systemd-cat -t dogfood-console-noise -p err
    printf '%s\n' "${n}" > /run/dogfood-console-noise.next
    mv /run/dogfood-console-noise.next /run/dogfood-console-noise
    sleep 0.5
done
NOISE
    cat > "${state}/noise.service" <<'UNIT'
[Unit]
Description=Dogfood bounded concurrent console error noise
DefaultDependencies=no
After=systemd-journald.service
Before=shutdown.target
Conflicts=shutdown.target
[Service]
ImportCredential=dogfood.noise
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/dogfood.noise
RuntimeMaxSec=20min
UNIT
    printf '[Unit]\nWants=dogfood-console-noise.service\n' > "${state}/noise-wants.conf"
    install_creds+=(
        -smbios "$(cred dogfood.noise "${state}/noise.sh")"
        -smbios "$(cred systemd.extra-unit.dogfood-console-noise.service "${state}/noise.service")"
        -smbios "$(cred systemd.unit-dropin.sysinit.target~dogfood-noise "${state}/noise-wants.conf")"
        -smbios "$(cred systemd.unit-dropin.system-install.target~dogfood-noise "${state}/noise-wants.conf")"
    )
fi
if [ "${install_mode}" = unattended ] && [ "${DOGFOOD_SYSINSTALL_CRED:-1}" != 0 ]; then
    install_creds+=(-smbios "$(cred systemd.unit-dropin.systemd-sysinstall.service "${state}/sysinstall.conf")")
fi

# check_done_screen <name>: after the install, before the restart, the
# monitor said so (bluefin-installer-done.service).
check_done_screen() {
    local text
    for text in 'is installed.' 'Remove the USB stick when the screen goes blank.'; do
        grep -aqF "${text}" "${state}/$1.screen.log" \
            || fail "$1: the monitor did not show '${text}' before the restart"
    done
    grep -aq 'bluefin-installer-done: installed, restarting' "${state}/$1.ttyS2.log" \
        || fail "$1: bluefin-installer-done.service did not run"
    grep -aF -B2 -A8 'is installed.' "${state}/$1.screen.log" | tail -n 11 | sed 's/^/    screen| /'
}

# run_install <name>: boot the stick with the target attached; sysinstall must
# succeed and leave exactly the ESP and usr slot A (+ verity) on the target.
run_install() {
    local log="${state}/$1.ttyS1.log"
    # Offline (-nic none): the installer must not need a network.
    boot "$1" 'PROBE sysinstall=([^s]|s[^u])' \
        "${stick[@]}" "${disk[@]}" -nic none "${install_creds[@]}"
    grep -aq 'PROBE sysinstall=success' "${log}" \
        || { grep -aE 'sysinstall|repart' "${state}/$1.ttyS2.log" | grep -v audit | tail -n 20 >&2 || true; fail "$1: systemd-sysinstall did not succeed"; }
    grep -aq 'PROBE installed-slot-b=0 installed-parts=3' "${log}" \
        || fail "$1: the target holds more than the ESP and usr slot A (+ verity) before its first boot"
    check_done_screen "$1"
}

check_console_install() {
    local name="$1" log="${state}/$1" decoy_parts=0 others=" and the other disk untouched"
    if [ "${console_disks}" = 1 ]; then decoy_parts=none others=""; fi
    grep -aq "PROBE sysinstall=success installed-slot-b=0 installed-parts=3 decoy-parts=${decoy_parts}" "${log}.ttyS1.log" \
        || fail "${name}: expected the ESP and usr slot A (+ verity) on the target${others}: $(grep -ao 'PROBE sysinstall=.*' "${log}.ttyS1.log")"
    grep -aqF "PROBE-LOG disk-choice BLUEFIN_INSTALL_TARGET=${target_dev}" "${log}.ttyS1.log" \
        || fail "${name}: the disk question did not hand ${target_dev} to sysinstall"
    check_done_screen "${name}"
}

# disk_questions <name>: how often the newest snapshot of the monitor shows the
# installer's disk question, answered or not.
disk_questions() { last_screen "$1" | grep -cE '^Disk number \(1-2\), or q to cancel:' || true; }

# wait_disk_question <name> <count> [<seconds>]: wait until the monitor shows
# the disk question <count> times and the last one still waits for its answer.
wait_disk_question() {
    local deadline=$(( $(date +%s) + ${3:-60} )) left
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        if [ "$(disk_questions "$1")" -ge "$2" ]; then
            left=$(( deadline - $(date +%s) ))
            [ "${left}" -gt 0 ] || left=1
            wait_prompt "$1" 'Disk number \(1-2\), or q to cancel:$' "${left}" console
            return 0
        fi
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the installer did not ask for the disk again after an empty answer"
}

# confirm_asked_again <name> <answer>: whether the newest snapshot of the monitor
# shows <answer> refused and, below that, the summary's question once more. The
# question answered before stays on screen above the refusal, so it does not
# count. Whitespace is ignored: the question can wrap.
confirm_asked_again() {
    last_screen "$1" | sed -n "/Invalid input '$2'/,\$p" | tr -d '[:space:]' \
        | grep -qF "type'yes'toconfirmthechoicesabove"
}

# wait_confirm_again <name> <answer> [<seconds>]: wait until the summary's
# question is asked again after a wrong <answer>.
wait_confirm_again() {
    local deadline=$(( $(date +%s) + ${3:-60} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        confirm_asked_again "$1" "$2" && return 0
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the installer did not ask for the confirmation again after '$2'"
}

# wait_too_small <name> <message> [<seconds>]: wait until the monitor shows
# <message>, sysinstall's refusal of the chosen disk. Its summary question
# instead means that it accepted the disk: fail at once and say so.
wait_too_small() {
    local shown want="${2//[[:space:]]/}" deadline=$(( $(date +%s) + ${3:-300} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        shown="$(last_screen "$1" | tr -d '[:space:]')"
        [[ "${shown}" != *"type'yes'toconfirm"* ]] \
            || fail "$1: systemd-sysinstall accepted a disk that is too small for both usr slots"
        [[ "${shown}" != *"${want}"* ]] || return 0
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the monitor never showed '$2'"
}

# check_disk_cancelled <name>: the disk question failed without naming a disk
# and systemd-sysinstall.service never started: no invocation when the probe
# looked, and no start in the journal until the machine was powered off.
# systemd logs the unit's description ("Starting System Install Tool...") or,
# with another status format, its name first: match both. With
# DOGFOOD_CONSOLE_FAILURE=no-disk neither disk is attached and the reason says so;
# with home-server-cancelled a Home Server question failed instead, and the disk
# question after it was never asked.
check_disk_cancelled() {
    local name="$1" log="${state}/$1" disks=2 question='the disk question'
    local reason='bluefin-installer-disk: installation cancelled: no disk was chosen'
    case "${console_failure}" in
        no-disk) disks=0 reason='bluefin-installer-disk: installation cancelled: no disk to install to was found' ;;
        home-server-cancelled)
            question='the Home Server question' reason='bluefin-home-server-install: installation cancelled'
            ! grep -aqE '^Disk number ' "${log}.screen.log" \
                || fail "${name}: the installer asked for a disk after the cancel" ;;
    esac
    grep -aq 'PROBE cancel-result=exit-code status=1 action=none$' "${log}.ttyS1.log" \
        || fail "${name}: ${question} did not fail with FailureAction=none"
    grep -aq '^PROBE cancel-sysinstall-state=inactive invocation=$' "${log}.ttyS1.log" \
        || fail "${name}: systemd-sysinstall ran after the cancel"
    grep -aq '^PROBE cancel-disk-choice=$' "${log}.ttyS1.log" \
        || fail "${name}: the cancelled disk question still names a disk"
    grep -aq "^PROBE cancel-disks=${disks}\$" "${log}.ttyS1.log" \
        || fail "${name}: expected ${disks} disks besides the stick: $(grep -ao '^PROBE cancel-disks=.*' "${log}.ttyS1.log")"
    grep -aqF "${reason}" "${log}.ttyS2.log" \
        || fail "${name}: no cancellation reason in the serial journal"
    ! grep -aqF 'bluefin-installer-disk: chose ' "${log}.ttyS2.log" \
        || fail "${name}: the disk question chose a disk before the cancel"
    grep -aqE 'Dependency failed for (systemd-sysinstall\.service|System Install Tool)|systemd-sysinstall\.service: Job .* failed with result .dependency.' "${log}.ttyS2.log" \
        || fail "${name}: the cancel did not stop systemd-sysinstall from starting"
    ! grep -aqE 'Start(ing|ed) (systemd-sysinstall\.service|System Install Tool)' "${log}.ttyS2.log" \
        || fail "${name}: systemd-sysinstall started after the cancel"
    last_screen "${name}" | grep -qF 'No disk was changed.' \
        || fail "${name}: the monitor does not say that no disk was changed"
}

# check_console_failure <name> <message> [disk]: sysinstall (or, with "disk",
# the disk or Home Server question before it) ended with <message> before any
# disk write. The message stays on the monitor, the machine stays up, both
# disks stay empty and the done unit never runs.
check_console_failure() {
    local name="$1" message="$2" ended="${3:-sysinstall}" log="${state}/$1" n
    wait_screen "${name}" "${message}" "${timeout_s}"
    hold_console "${name}" failure "${message}"
    # Keep the guest alive longer than the done screen's normal reboot
    # countdown, and require fresh /dev/vcs snapshots throughout.
    for (( n=0; n<16; n++ )); do
        kill -0 "${qemu_pid}" 2>/dev/null || fail "${name}: failed install rebooted or halted"
        last_screen "${name}" | grep -q "${message}" \
            || fail "${name}: failed install error left the foreground VT"
        ! last_screen "${name}" | grep -qF 'DOGFOOD-CONSOLE-NOISE' \
            || fail "${name}: concurrent errors obscured the failed install"
        sleep 1
    done
    hold_console "${name}" failure "${message}"
    kill -0 "${qemu_pid}" 2>/dev/null || fail "${name}: failed install rebooted or halted"
    printf 'PROBE failure-alive=no-reboot-or-halt\n' | tee -a "${log}.console-proof.log"
    # This is the host intentionally powering off an observed live guest,
    # not the installer's FailureAction. boot_wait preserves all mirrors.
    kill "${qemu_pid}" 2>/dev/null || true
    boot_wait "${name}" ''
    if [ "${ended}" = disk ]; then
        check_disk_cancelled "${name}"
    else
        grep -aqE 'PROBE failure-result=exit-code status=[1-9][0-9]* action=none' "${log}.ttyS1.log" \
            || fail "${name}: real systemd-sysinstall did not fail with FailureAction=none"
        grep -aq 'PROBE failure-journal=retained' "${log}.ttyS1.log" \
            || fail "${name}: the failed sysinstall journal was not retained in the guest"
        grep -aqF "PROBE-LOG failure-disk-choice BLUEFIN_INSTALL_TARGET=${target_dev}" "${log}.ttyS1.log" \
            || fail "${name}: failed install did not use the interactively chosen disk"
        grep -aqE 'systemd-sysinstall.service: (Main process exited.*status=[1-9]|Failed with result .exit-code.)' "${log}.ttyS2.log" \
            || fail "${name}: no real sysinstall service failure in the serial journal"
    fi
    grep -aq 'PROBE failure-parts=0 decoy-parts=0' "${log}.ttyS1.log" \
        || fail "${name}: prewrite failure left partitions on the target or other disk"
    grep -aq '^PROBE failure-done-invocation=$' "${log}.ttyS1.log" \
        || fail "${name}: the done unit ran after failure"
    ! grep -aq 'bluefin-installer-done: installed, restarting' "${log}.ttyS2.log" \
        || fail "${name}: the done unit restarted a failed install"
    ! grep -aq 'is installed\.' "${log}.screen.log" \
        || fail "${name}: a failed install showed the success screen"
    last_screen "${name}" > "${log}.failure.screen.txt"
    last_screen "${name}" | grep -q "${message}" \
        || fail "${name}: the sysinstall error did not remain on the foreground VT"
}

# console_install <name>: install the way a person at the monitor does: pick
# the target by its number among two disks (or, with DOGFOOD_CONSOLE_DISKS=1,
# with Enter alone as the only disk), confirm with "yes" after a wrong
# answer, see the "installed" screen, press Enter to restart (or retain a
# genuine failure, find no disk at all, cancel the disk question or the first
# Home Server question with "q", pick a disk that is too small, or decline the
# summary with "no" or with Enter alone).
console_install() {
    local name="$1" decoy="${state}/decoy.raw" list n asked
    local target_disk=("${disk[@]}") decoy_disk=() decoy_parts=none question='Disk number \[1\], or q to cancel:'
    rm -f "${decoy}"
    if [ "${console_failure}" = no-disk ]; then
        target_disk=()
    elif [ "${console_disks}" = 2 ]; then
        truncate -s 8G "${decoy}"
        decoy_disk=(-drive "if=none,id=decoy,format=raw,file=${decoy}" -device "virtio-blk-pci,drive=decoy,serial=bluefin-decoy")
        # $$ is systemd's escape for $: the guest's shell runs this.
        # shellcheck disable=SC2016
        decoy_parts='$$(lsblk -rno TYPE /dev/disk/by-id/virtio-bluefin-decoy | grep -cx part)'
        question='Disk number \(1-2\), or q to cancel:'
    fi
    cat > "${state}/done-probe.conf" <<EOF
[Service]
ExecStartPre=/bin/bash -c 'exec >/dev/ttyS1 2>&1; udevadm settle -t 10 || true; echo "PROBE sysinstall=\$\$(systemctl show -P Result systemd-sysinstall.service) installed-slot-b=\$\$(lsblk -rno PARTLABEL ${target_dev} | grep -cx _empty) installed-parts=\$\$(lsblk -rno TYPE ${target_dev} | grep -cx part) decoy-parts=${decoy_parts}"; sed "s/^/PROBE-LOG disk-choice /" /run/bluefin-installer-disk/sysinstall.env'
EOF
    local console_creds=(-smbios "$(cred systemd.unit-dropin.bluefin-installer-done.service "${state}/done-probe.conf")")
    if [ "${console_failure}" = kernel ]; then
        # A sysinstall drop-in credential, even an instrumentation-only one,
        # makes Bluefin's helpers classify the boot as unattended. Instead
        # extend the disk chooser's existing EnvironmentFile after it exits.
        cat > "${state}/failure-kernel.conf" <<'FAILURE'
[Service]
ExecStartPost=/bin/bash -c 'echo BLUEFIN_INSTALL_KERNEL=/run/bluefin/installer/bluefin/dogfood-missing-kernel.efi >> /run/bluefin-installer-disk/sysinstall.env'
FAILURE
        console_creds+=(-smbios "$(cred systemd.unit-dropin.bluefin-installer-disk.service~dogfood-failure "${state}/failure-kernel.conf")")
    fi
    boot_start "${name}" "${stick[@]}" "${target_disk[@]}" "${decoy_disk[@]}" \
        -nic none "${install_creds[@]}" "${console_creds[@]}"
    # The installer UKI's profiles, in menu order: minimal, Home Server, Homelab.
    if [ "${profile}" = home-server ]; then boot_menu "${name}" 1; else boot_menu "${name}" 0; fi
    if [ "${profile}" = home-server ]; then
        for option in 'Podman host engine' 'Docker host engine' 'existing Homelab/KubeStellar cluster'; do
            wait_prompt "${name}" "Enable ${option}.*yes/no or q to cancel:$"
            screen_capture "${name}" home-server-options
            if [ "${console_failure}" = home-server-cancelled ]; then
                # Neither yes nor no: the same question is asked again.
                type_keys "${name}" $'maybe\n'
                wait_screen "${name}" 'Choose yes or no \(Enter accepts the displayed default\)\.'
                wait_prompt "${name}" "Enable ${option}.*yes/no or q to cancel:$" 300 console
                type_keys "${name}" $'q\n'
                # hold_console reads complete snapshots only, so wait for one
                # that shows the message.
                wait_question "${name}" 'Installation cancelled. No disk was changed.'
                check_console_failure "${name}" 'Installation cancelled\. No disk was changed\.' disk
                return 0
            fi
            type_keys "${name}" $'\n'
        done
    fi
    if [ "${console_failure}" = no-disk ]; then
        # Nothing to answer. hold_console reads complete snapshots only, so wait
        # for one that shows the message.
        wait_question "${name}" 'Installation cancelled: no disk to install to was found'
        ! grep -aqE '^Disk number ' "${state}/${name}.screen.log" || fail "${name}: the installer asked for a disk without having one"
        check_console_failure "${name}" 'Installation cancelled: no disk to install to was found' disk
        return 0
    fi
    wait_prompt "${name}" "${question}\$" 300 console
    hold_console "${name}" disk "${question}"
    screen_capture "${name}" disk-question
    list="$(last_screen "${name}" | grep -E '^  [0-9]\) ')"
    printf '%s\n' "${list}" | sed 's/^/    screen| /'
    n="$(printf '%s\n' "${list}" | sed -n 's/^  \([0-9]\)) .* virtio-bluefin-target$/\1/p')"
    [ -n "${n}" ] || fail "${name}: the target is not in the installer's disk list"
    printf '%s\n' "${list}" | grep -qE "^  ${n}\) ${target_size} +.* virtio-bluefin-target$" || fail "${name}: the disk list does not show the target's size"
    ! printf '%s\n' "${list}" | grep -q 'bluefin-installer' || fail "${name}: the installer offers its own stick"
    if [ "${console_disks}" = 1 ]; then
        [ "$(printf '%s\n' "${list}" | wc -l)" -eq 1 ] || fail "${name}: the disk list shows more than the only disk"
        # One disk is the default: type no number, so that the Enter below
        # answers alone.
        n=""
    else
        printf '%s\n' "${list}" | grep -qE '^  [0-9]\) 8G +.* virtio-bluefin-decoy$' || fail "${name}: the disk list does not show the other disk"
        type_keys "${name}" $'9\n'
        wait_screen "${name}" 'There is no disk 9\.'
        wait_prompt "${name}" 'Disk number \(1-2\), or q to cancel:$' 300 console
        type_keys "${name}" $'disk\n'
        wait_screen "${name}" 'Not a disk number: disk$'
        wait_prompt "${name}" 'Disk number \(1-2\), or q to cancel:$' 300 console
        # Two disks have no default: Enter alone asks again, without a message.
        asked="$(disk_questions "${name}")"
        type_keys "${name}" $'\n'
        wait_disk_question "${name}" "$(( asked + 1 ))"
    fi
    if [ "${console_failure}" = cancelled ]; then
        type_keys "${name}" $'q\n'
        check_console_failure "${name}" 'Installation cancelled: no disk was chosen\.' disk
        return 0
    fi
    type_keys "${name}" "${n}"$'\n'
    if [ "${console_failure}" = kernel ]; then
        check_console_failure "${name}" 'Failed to open kernel image'
        return 0
    fi
    if [ "${console_failure}" = too-small ]; then
        wait_too_small "${name}" 'The selected disk is not large enough for an OS installation'
        last_screen "${name}" | sed '/^$/d' | sed 's/^/    screen| /'
        check_console_failure "${name}" 'The selected disk is not large enough for an OS installation'
        return 0
    fi
    wait_screen "${name}" "type 'yes' to confirm"
    wait_prompt "${name}" "type 'yes' to confirm" 300 console
    hold_console "${name}" summary "type 'yes' to confirm"
    screen_capture "${name}" install-summary
    last_screen "${name}" | grep -qF "${target_dev}" || fail "${name}: sysinstall's summary does not show ${target_dev}"
    last_screen "${name}" | sed '/^$/d' | sed 's/^/    screen| /'
    # Neither "yes" nor "no": asked again, nothing is written.
    type_keys "${name}" $'maybe\n'
    wait_confirm_again "${name}" maybe
    if [ "${console_failure}" = declined ]; then
        type_keys "${name}" $'no\n'
        check_console_failure "${name}" 'Installation not confirmed, cancelling'
        return 0
    fi
    if [ "${console_failure}" = unanswered ]; then
        # Enter alone is not asked again: sysinstall cancels. The end of the
        # line keeps the disk question's "Installation cancelled: ..." out.
        type_keys "${name}" $'\n'
        check_console_failure "${name}" 'Installation cancelled\.$'
        return 0
    fi
    type_keys "${name}" $'yes\n'
    wait_screen "${name}" 'is installed\.' "${timeout_s}"
    hold_console "${name}" "done" 'is installed\.'
    screen_capture "${name}" install-done
    # Enter restarts at once, without the countdown.
    type_keys "${name}" $'\n'
    boot_wait "${name}" ''
    check_console_install "${name}"
}

# diskless_install_command: the commands "From a diskless node" in
# docs/skills/ddi-installer.md, as a person at the console types them.
diskless_install_command() {
    awk '/^### From a diskless node$/ {s = 1; next}
         b && /^```$/ {exit}
         b {print; next}
         s && /^#/ {exit}
         s && /^```bash$/ {b = 1}' "${here}/../docs/skills/ddi-installer.md"
}

# wait_declined <name> [<seconds>]: wait until the monitor shows sysinstall's
# refusal after a "no" at its summary. Its success message instead means that
# it installed anyway: fail at once and say so.
wait_declined() {
    local shown deadline=$(( $(date +%s) + ${2:-300} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        shown="$(last_screen "$1" | tr -d '[:space:]')"
        [[ "${shown}" != *"Installationsucceeded."* ]] \
            || fail "$1: systemd-sysinstall installed after a 'no' at its summary"
        [[ "${shown}" != *"Installationnotconfirmed,cancelling."* ]] || return 0
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the monitor never showed 'Installation not confirmed, cancelling.'"
}

# diskless_console_install <name>: boot the netboot ESP diskless with the
# target and a second disk, log in as root at tty1 with this run's password,
# type the documented commands, answer systemd-sysinstall's questions (the
# target by its number, erase, register in the firmware, yes), power off,
# and check both disks from the host. With DOGFOOD_CONSOLE_FAILURE=declined
# the last answer is "no" and both disks must still be blank.
diskless_console_install() {
    local name="$1" decoy="${state}/decoy.raw" commands list n pw summary want parts c image
    commands="$(diskless_install_command)"
    [[ "${commands}" == *systemd-sysinstall* ]] \
        || fail "${name}: no systemd-sysinstall command under 'From a diskless node' in docs/skills/ddi-installer.md"
    rm -f "${decoy}"
    truncate -s 8G "${decoy}"
    # Root's password for this run only. The node gets just its hash, the
    # plain text stays in this shell (and is masked in the CI log), and the
    # image's own root account stays locked.
    pw="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
    [ "${GITHUB_ACTIONS:-}" != true ] || echo "::add-mask::${pw}"
    (umask 077; printf '%s\n' "${pw}" | openssl passwd -6 -stdin | tr -d '\n' > "${state}/diskless-root.hash")
    [ -s "${state}/diskless-root.hash" ] || fail "${name}: could not hash the root password"
    printf 'raw,machine,verify=signature,blockdev:rootdisk:http://10.0.2.2:%s/bluefin-server_%s.raw\n' \
        "${port}" "${ver}" > "${state}/import.pull"
    (cd "${dir}" && exec python3 -m http.server --bind 127.0.0.1 "${port}" >"${state}/http.log" 2>&1) &
    http_pid=$!
    local boot_creds=(-smbios "$(cred import.pull "${state}/import.pull")"
        -smbios "$(cred passwd.hashed-password.root "${state}/diskless-root.hash")"
        "${journal_creds[@]}" "${screen_creds[@]}")
    for c in firstboot.locale firstboot.keymap firstboot.timezone; do
        boot_creds+=(-smbios "$(cred "${c}" "${state}/${c}")")
    done
    # The pull and the install share this boot's deadline.
    timeout_s=$(( timeout_s * 2 )) boot_start "${name}" "${medium[@]}" "${disk[@]}" \
        -drive "if=none,id=decoy,format=raw,file=${decoy}" -device virtio-blk-pci,drive=decoy,serial=bluefin-decoy \
        -nic user,model=virtio-net-pci "${boot_creds[@]}"
    # agetty reprints the banner when DHCP adds the address.
    wait_screen "${name}" 'ssh root@[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' "${timeout_s}"
    wait_prompt "${name}" ' login:$'
    type_keys "${name}" $'root\n'
    wait_prompt "${name}" 'Password:$' 60
    type_keys "${name}" "${pw}"$'\n'
    wait_prompt "${name}" '[#$]$' 60
    printf '%s\n' "${commands}" | sed 's/^/    typed| /'
    type_keys "${name}" "${commands}"$'\n'
    # Each question preselects an answer; Ctrl-U clears it before typing.
    wait_prompt "${name}" 'Please enter target disk device:( .*)?$' "${timeout_s}"
    screen_capture "${name}" diskless-install
    list="$(last_screen "${name}" | grep -E '^ *[0-9]+\) ')" || true
    printf '%s\n' "${list}" | sed 's/^/    screen| /'
    n="$(printf '%s\n' "${list}" | sed -n "s|^ *\([0-9][0-9]*\)) ${target_dev}\$|\1|p")"
    [ -n "${n}" ] || fail "${name}: ${target_dev} is not in systemd-sysinstall's disk list"
    printf '%s\n' "${list}" | grep -qE '\) /dev/disk/by-id/virtio-bluefin-decoy$' \
        || fail "${name}: systemd-sysinstall's disk list does not show the other disk"
    type_keys "${name}" $'\x15'"${n}"$'\n'
    wait_question "${name}" "Please type 'keep' to install the OS in addition to what the disk already contains, or 'erase' to erase all data on the disk"
    type_keys "${name}" $'\x15erase\n'
    wait_question "${name}" "Type 'yes' to register OS installation in firmware variables of the local system, 'no' otherwise"
    type_keys "${name}" $'\x15yes\n'
    wait_question "${name}" "Please type 'yes' to confirm the choices above and begin the installation"
    screen_capture "${name}" diskless-summary
    summary="$(last_screen "${name}" | tr -d '[:space:]')"
    for want in "SelectedDisk:${target_dev}" EraseDisk:yes RegisterinFirmware:yes; do
        [[ "${summary}" == *"${want}"* ]] || fail "${name}: systemd-sysinstall's summary lacks '${want}'"
    done
    last_screen "${name}" | sed '/^$/d' | sed 's/^/    screen| /'
    if [ "${console_failure}" = declined ]; then
        type_keys "${name}" $'\x15no\n'
        wait_declined "${name}"
        wait_prompt "${name}" '[#$]$' 120
        screen_capture "${name}" diskless-declined
        last_screen "${name}" | sed '/^$/d' | tail -n 8 | sed 's/^/    screen| /'
        type_keys "${name}" $'poweroff\n'
        boot_wait "${name}" ''
        # Both were created without data: any byte that is not zero, such as a
        # partition table or a filesystem signature, was written by the guest.
        for image in "${target}" "${decoy}"; do
            cmp -n "$(stat -c %s "${image}")" "${image}" /dev/zero \
                || fail "${name}: the declined install wrote to ${image##*/}"
        done
        return 0
    fi
    type_keys "${name}" $'\x15yes\n'
    wait_question "${name}" 'Installation succeeded.' "${timeout_s}"
    wait_prompt "${name}" '[#$]$' 120
    last_screen "${name}" | sed '/^$/d' | tail -n 8 | sed 's/^/    screen| /'
    type_keys "${name}" $'poweroff\n'
    boot_wait "${name}" ''
    parts="$(sfdisk --json "${target}" 2>/dev/null | python3 -c 'import json, sys; p = json.load(sys.stdin)["partitiontable"]["partitions"]; print(len(p), sum(x.get("name") == "_empty" for x in p))')" \
        || parts=none
    [ "${parts}" = "3 0" ] \
        || fail "${name}: expected the ESP and usr slot A (+ verity) on the target and no slot B yet, got partitions/empty: ${parts}"
    sfdisk -l "${target}" | sed -n '/^Device/,$p' | sed 's/^/    target| /'
    if sfdisk -d "${decoy}" >/dev/null 2>&1 || [ -n "$(blkid -p "${decoy}" 2>/dev/null)" ]; then
        fail "${name}: systemd-sysinstall wrote to the other disk"
    fi
}

if [ "${secure_boot}" = off ]; then
    # bluefin-installer-secure-boot.service, which sysinstall Requires=,
    # reports its result on ttyS1.
    cat > "${state}/secure-boot-check.conf" <<'CHECK'
[Service]
ExecStartPost=/bin/bash -c 'echo "PROBE secure-boot-check=passed" >/dev/ttyS1'
ExecStopPost=/bin/bash -c '[ "$${SERVICE_RESULT}" = success ] || echo "PROBE secure-boot-check=$${SERVICE_RESULT} $${EXIT_STATUS}" >/dev/ttyS1'
CHECK
    install_creds+=(-smbios "$(cred systemd.unit-dropin.bluefin-installer-secure-boot.service "${state}/secure-boot-check.conf")")
    echo "==> 2/${steps} Secure Boot off: the unattended install is refused before any disk write"
    before="$(sha256sum < "${target}")"
    boot 2-refused 'PROBE (secure-boot-check|sysinstall)=' "${stick[@]}" "${disk[@]}" -nic none "${install_creds[@]}"
    grep -aq 'PROBE secure-boot-check=exit-code 1' "${state}/2-refused.ttyS1.log" || fail "2-refused: the Secure Boot check did not refuse"
    ! grep -aq 'PROBE sysinstall=' "${state}/2-refused.ttyS1.log" || fail "2-refused: systemd-sysinstall ran"
    grep -aq 'installation cancelled: unattended install and the firmware reports no Secure Boot state' "${state}/2-refused.ttyS2.log" \
        || fail "2-refused: no cancellation reason in the journal"
    [ "$(sha256sum < "${target}")" = "${before}" ] || fail "2-refused: the target disk changed"
    printf 1 > "${state}/allow-insecure-boot"
    install_creds+=(-smbios "$(cred bluefin.install-allow-insecure-boot "${state}/allow-insecure-boot")")
    echo "==> 2/${steps} with bluefin.install-allow-insecure-boot=1: ExecStart=${exec_start} ${install_args} ${target_dev}"
    run_install 2-install
    grep -aq 'PROBE secure-boot-check=passed' "${state}/2-install.ttyS1.log" || fail "2-install: the Secure Boot check did not pass"
    grep -aq 'continuing without Secure Boot (credential bluefin.install-allow-insecure-boot)' "${state}/2-install.ttyS2.log" \
        || fail "2-install: the check did not log why it continued"
elif [ "${install_mode}" = console ]; then
    echo "==> 2/${steps} offline install onto a ${target_kind} disk, typed at the monitor"
    console_install 2-install
    if [ "${console_failure}" != none ]; then
        echo "PASS: attended install ended before disk writes (${console_failure}); error visible, service journal retained, no reboot/halt or done unit (artifacts: ${state})"
        exit 0
    fi
elif [ "${install_mode}" = diskless-console ]; then
    echo "==> 2/${steps} diskless boot of the netboot ESP; systemd-sysinstall typed at tty1 onto a ${target_kind} disk"
    diskless_console_install 2-install
    if [ "${console_failure}" = declined ]; then
        echo "PASS: a 'no' at systemd-sysinstall's summary on a diskless boot cancelled the install; the shell came back and both disks stayed blank (artifacts: ${state})"
        exit 0
    fi
else
    echo "==> 2/${steps} offline install onto a ${target_kind} disk: ExecStart=${exec_start} ${install_args} ${target_dev}"
    run_install 2-install
fi

{
    printf 'target=/dev/disk/by-id/virtio-%s\n' "${target_serial}"
    cat <<'PROBE'
serial() { cat "/sys/block/$(lsblk -dno PKNAME "$1")/serial" 2>/dev/null; }
echo "PROBE secureboot=$(bootctl status 2>/dev/null | sed -n 's/.*Secure Boot: *//p' | head -n1)"
echo "PROBE os=$(. /usr/lib/os-release; echo "${IMAGE_ID} ${IMAGE_VERSION}")"
dm="$(basename "$(readlink -f /dev/mapper/usr)")"
for s in /sys/block/"${dm}"/slaves/*; do
    p="/dev/${s##*/}"
    echo "PROBE usr-backing=$(lsblk -dno PARTLABEL "${p}")@$(serial "${p}")"
done
echo "PROBE root=$(findmnt -no FSTYPE /)@$(serial "$(findmnt -no SOURCE /)")"
echo "PROBE slot-b=$(lsblk -rno PARTLABEL "${target}" | grep -cx _empty)"
lsblk -o NAME,PARTLABEL,FSTYPE,SIZE,MOUNTPOINTS | sed 's/^/PROBE-LOG /'
for s in /sys/block/*/serial; do echo "PROBE-LOG $(basename "$(dirname "${s}")") serial=$(cat "${s}")"; done
echo "PROBE timers-enabled=$(systemctl is-enabled systemd-sysupdate.timer systemd-sysupdate-reboot.timer | tr '\n' ' ')"
want="$(ls /usr/lib/sysupdate.d | sed -n 's/\.feature$//p' | sort | tr '\n' ' ')"
got="$(updatectl --no-pager --no-legend features 2>/run/dogfood-updatectl.err | sed -E 's/^[^ ]+ +([^ ]+).*/\1/' | sort | tr '\n' ' ')"
if [ -n "${want}" ] && [ "${got}" = "${want}" ]; then echo "PROBE updatectl-features=ok ${got}"
else echo "PROBE updatectl-features=FAIL want=${want}got=${got}$(tr '\n' ' ' < /run/dogfood-updatectl.err)"; fi
echo "PROBE keyring=$(sha256sum < /usr/lib/systemd/import-pubring.pgp | cut -d' ' -f1) etc-override=$(test -e /etc/systemd/import-pubring.pgp && echo present || echo none)"
systemctl start boot-complete.target 2>/dev/null || true
echo "PROBE bless=$(/usr/lib/systemd/systemd-bless-boot status 2>/dev/null)"
IFS=: read -r _ hash _ < <(grep '^root:' /etc/shadow)
case "${hash}" in '' | '!'* | '*'*) echo "PROBE root-password=locked" ;; *) echo "PROBE root-password=set" ;; esac
# The login banner as agetty renders it (it needs a terminal on stdin), once
# DHCP gave an address.
for _ in $(seq 60); do ip -4 -o addr show scope global | grep -q ' inet ' && break; sleep 1; done
echo "PROBE hostname=$(hostname)"
echo "PROBE ipv4=$(ip -4 -o addr show scope global | sed -n 's/.* inet \([0-9.]*\)\/.*/\1/p' | head -n1)"
echo "PROBE issue=$(agetty --show-issue < /dev/ttyS1 2>/dev/null | tr -d '\r' | tr '\n' '|')"
boots=$(( $(cat /var/lib/dogfood-boots 2>/dev/null || echo 0) + 1 ))
echo "${boots}" > /var/lib/dogfood-boots
echo "PROBE boots=${boots}"
PROBE
    if [ "${profile}" = home-server ]; then
        cat "${here}/../tests/fixtures/home-server.probe"
    fi
    cat <<'PROBE'
sync
echo "PROBE failed=$(systemctl --failed --no-legend | wc -l) $(systemctl --failed --no-legend --plain | cut -d' ' -f1 | tr '\n' ' ')"
PROBE
} > "${state}/probe.sh"
# Appended to the probe of step 5. @SOURCE@ is the local server, or empty to
# keep the image's own source.
cat > "${state}/update.sh" <<'UPDATE'
source_at() {
    mkdir -p /etc/sysupdate.d
    for f in /usr/lib/sysupdate.d/*.transfer; do
        sed -e "s|^Path=https://.*|Path=$1|" "${f}" > "/etc/sysupdate.d/${f##*/}"
    done
}
# check <name>: one run of the unit systemd-sysupdate.timer starts.
check() {
    local rc=0
    systemctl start --wait systemd-sysupdate.service || rc=$?
    echo "PROBE check-$1=${rc} unit=$(systemctl is-failed systemd-sysupdate.service)"
    journalctl -b -o cat --no-pager -p err "_SYSTEMD_INVOCATION_ID=$(systemctl show -P InvocationID systemd-sysupdate.service)" \
        | sed "s/^/PROBE-LOG $1 error: /"
}
if [ -n "@SOURCE@" ]; then
    source_at http://10.0.2.2:9/
    check unreachable
    source_at @SOURCE@/foreign/
    check foreign
    source_at @SOURCE@/next/
fi
timeout 300 systemd-sysupdate list --no-pager 2>&1 | sed 's/^/PROBE-LOG list: /'
echo "PROBE check-new=$(timeout 300 systemd-sysupdate check-new 2>/dev/null)"
check update
ls "$(bootctl -p)"/EFI/Linux | sed 's/^/PROBE-LOG uki: /'
newest="$(ls "$(bootctl -p)"/EFI/Linux | sed -n 's/^bluefin-server-\([^+]*\)+.*\.efi$/\1/p' | sort -V | tail -n1)"
echo "PROBE staged=${newest} pending=$(systemd-sysupdate pending >/dev/null 2>&1 && echo yes || echo no)"
# QEMU is killed right after this line: the staged UKI and the recorded check
# must be on disk first.
sync
echo "PROBE update-done"
UPDATE
# Appended to the probe of step 6: an SSH login through systemd-ssh-generator's
# local socket. Root keeps its locked password, as with an Ignition- or
# credential-provisioned key: the login proves sshd (UsePAM yes) takes a key
# for a locked root.
cat > "${state}/ssh.sh" <<'SSH'
echo "PROBE ssh-root-locked=$(passwd -S root | cut -d' ' -f2)"
ssh-keygen -q -t ed25519 -N '' -f /run/dogfood-ssh
install -d -m 0700 /root/.ssh
cat /run/dogfood-ssh.pub >> /root/.ssh/authorized_keys
if timeout 60 ssh -i /run/dogfood-ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@.host true 2>/run/dogfood-ssh.err; then
    echo "PROBE ssh-login=ok"
else
    echo "PROBE ssh-login=FAIL"
    sed 's/^/PROBE-LOG ssh: /' /run/dogfood-ssh.err
fi
SSH
source=""
[ -z "${next_ver}" ] || source="http://10.0.2.2:${port}"
sed -i "s|@SOURCE@|${source}|g" "${state}/update.sh"
cat "${state}/probe.sh" "${state}/update.sh" > "${state}/probe-update.sh"
cat "${state}/probe.sh" "${state}/ssh.sh" > "${state}/probe-updated.sh"
cat > "${state}/probe.service" <<'UNIT'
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
printf '[Unit]\nWants=dogfood-probe.service\n' > "${state}/probe-wants.conf"
# The installed disk asks for a root password on its first boot
# (bluefin-root-password-prompt.service); a passwd credential answers it.
# probe_creds <probe> [prompt]: with "prompt" no passwd credential, so the
# first boot asks for the root password on tty1.
probe_creds() {
    creds=(
        -smbios "$(cred dogfood.probe "$1")"
        -smbios "$(cred systemd.extra-unit.dogfood-probe.service "${state}/probe.service")"
        -smbios "$(cred systemd.unit-dropin.multi-user.target~dogfood-probe "${state}/probe-wants.conf")"
        "${screen_creds[@]}"
    )
    [ "${2:-}" = prompt ] || creds+=(-smbios "$(cred passwd.hashed-password.root "${state}/passwd.hashed-password.root")")
}

# check_issue <name>: the login banner, as agetty renders it, shows the
# node's hostname and IPv4 address and how to reach it over SSH.
check_issue() {
    local log="${state}/$1.ttyS1.log" host ip issue
    host="$(sed -n 's/^PROBE hostname=//p' "${log}" | tail -n1)"
    ip="$(sed -n 's/^PROBE ipv4=//p' "${log}" | tail -n1)"
    issue="$(sed -n 's/^PROBE issue=//p' "${log}" | tail -n1)"
    [ -n "${host}" ] && [ -n "${ip}" ] || fail "$1: no hostname or IPv4 address to look for"
    [[ "${issue}" == "Bluefin Server ${host} ("* ]] || fail "$1: the login banner does not start with the hostname ${host}: ${issue}"
    [[ "${issue}" == *"|"*": ${ip}"* ]] || fail "$1: the login banner does not list ${ip}: ${issue}"
    [[ "${issue}" == *"|SSH, when enabled (keys only): ssh root@${ip}|"* ]] || fail "$1: the login banner has no SSH line for ${ip}: ${issue}"
}
keyring="${dir}/sysupdate-keys/import-pubring.pgp"
[ -f "${keyring}" ] || keyring="${here}/../files/os/sysupdate-keys/import-pubring.gpg"
keyring_sum="$(sha256sum < "${keyring}" | cut -d' ' -f1)"

# check_disk_boot <name> <boot number> <version> <empty slot-B partitions> [failures-expected]
check_disk_boot() {
    local log="${state}/$1.ttyS1.log" serial0="${state}/$1.ttyS0.log" v="$3" b
    grep -aq 'PROBE failed=' "${log}" || fail "$1: probe did not run"
    grep -aq "PROBE os=bluefin-server ${v}" "${log}" || fail "$1: not running ${v}"
    if [ "${profile}" = home-server ]; then
        grep -aq 'PROBE home-server=PASS' "${log}" || fail "$1: Home Server acceptance failed"
    fi
    grep -aq "PROBE boots=$2" "${log}" || fail "$1: expected boot $2 of the persistent root"
    grep -aq "PROBE root=xfs@${target_serial}" "${log}" || fail "$1: / is not the target's xfs root"
    [ "${secure_boot}" != enforcing ] || grep -aq 'PROBE secureboot=enabled (user)' "${log}" \
        || fail "$1: Secure Boot is not enforcing: $(grep -ao 'PROBE secureboot=.*' "${log}")"
    grep -aq "PROBE slot-b=$4" "${log}" || fail "$1: expected $4 empty slot-B partitions"
    [ "$(grep -ac 'PROBE usr-backing=' "${log}")" -ge 2 ] || fail "$1: no dm-verity backing for /usr"
    while read -r b; do
        [[ "${b}" =~ ^PROBE\ usr-backing=bluefin_usr_(verity_)?${v//./\\.}@${target_serial}$ ]] \
            || fail "$1: /usr backed by ${b#PROBE usr-backing=}, not the target's bluefin_usr_${v} slot"
    done < <(grep -aoE 'PROBE usr-backing=.*' "${log}")
    grep -aq 'PROBE timers-enabled=enabled enabled' "${log}" || fail "$1: the update timers are not enabled"
    # A published release older than the fix for #375 cannot list them.
    if [ "${next}" != release ] || [ "${v}" = "${ver}" ]; then
        grep -aq 'PROBE updatectl-features=ok ' "${log}" \
            || fail "$1: updatectl features does not list the image's optional features: $(grep -ao 'PROBE updatectl-features=.*' "${log}")"
    fi
    grep -aq "PROBE keyring=${keyring_sum} etc-override=none" "${log}" \
        || fail "$1: the keyring is not ${keyring##*/} of the set: $(grep -ao 'PROBE keyring=.*' "${log}")"
    [ -n "${5:-}" ] && return 0
    grep -aq 'PROBE failed=0' "${log}" || fail "$1: failed units: $(grep -ao 'PROBE failed=.*' "${log}")"
    ! grep -a '\[FAILED\]' "${serial0}" >&2 || fail "$1: units failed during boot"
}

# wait_second_refusal <name> [<seconds>]: wait until one snapshot of the monitor
# shows two empty root passwords refused. The first refusal stays on screen and
# each new snapshot repeats it, so its text alone does not prove a second one.
wait_second_refusal() {
    local deadline=$(( $(date +%s) + ${2:-60} ))
    while kill -0 "${qemu_pid}" 2>/dev/null && [ "$(date +%s)" -lt "${deadline}" ]; do
        [ "$(last_screen "$1" | grep -c 'not accepted here' || true)" -lt 2 ] || return 0
        sleep 1
    done
    kill "${qemu_pid}" 2>/dev/null || true
    tail -n 30 "${state}/$1.screen.log" >&2 || true
    fail "$1: the second empty root password was not refused"
}

# console_first_boot <name>: set the root password at tty1, refuse invalid
# input and a wrong login password, then log in with the typed password.
console_first_boot() {
    local name="$1" log="${state}/$1" pw user=root
    pw="$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
    boot_start "${name}" "${disk[@]}" -nic user,model=virtio-net-pci "${creds[@]}"
    wait_prompt "${name}" 'new root password' "${timeout_s}"
    screen_capture "${name}" root-password
    type_keys "${name}" $'\n'
    wait_screen "${name}" 'not accepted here' 60
    # Asked again with other options (--force): a second empty answer is refused too.
    wait_prompt "${name}" 'new root password( [^a]|:|$)' 60
    type_keys "${name}" $'\n'
    wait_second_refusal "${name}"
    # Two different passwords (neither equal to ${pw}, so a bug keeping either
    # fails the later tty1 login) are refused and asked again from the start.
    # The second question is "... root password again", so do not match that one.
    wait_prompt "${name}" 'new root password( [^a]|:|$)' 60
    type_keys "${name}" "${pw}a"$'\n'
    wait_prompt "${name}" 'root password again' 60
    type_keys "${name}" "${pw}b"$'\n'
    wait_screen "${name}" 'Entered passwords did not match, please try again\.' 60
    wait_prompt "${name}" 'new root password( [^a]|:|$)' 60
    type_keys "${name}" "${pw}"$'\n'
    wait_prompt "${name}" 'root password again' 60
    type_keys "${name}" "${pw}"$'\n'
    # agetty reprints the banner when DHCP adds the address.
    wait_screen "${name}" 'ssh root@[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+'
    wait_prompt "${name}" ' login:$'
    last_screen "${name}" > "${log}.login-screen.log"
    screen_capture "${name}" login-prompt
    sed '/^$/d; s/^/    screen| /' "${log}.login-screen.log"
    type_keys "${name}" "${user}"$'\n'
    wait_prompt "${name}" 'Password:$' 60
    type_keys "${name}" $'wrongpassword\n'
    wait_screen "${name}" 'Login incorrect' 60
    wait_prompt "${name}" ' login:$' 60
    type_keys "${name}" "${user}"$'\n'
    wait_prompt "${name}" 'Password:$' 60
    type_keys "${name}" "${pw}"$'\n'
    wait_prompt "${name}" '[#$]$' 60
    type_keys "${name}" $'id\n'
    wait_screen "${name}" "uid=[0-9]+\\(${user}\\) gid=[0-9]+\\(${user}\\)" 60
    screen_capture "${name}" first-login
    last_screen "${name}" | sed '/^$/d' | tail -n 6 | sed 's/^/    screen| /'
    boot_wait "${name}" 'PROBE failed='
    grep -aqF 'Please enter the new root password' "${log}.screen.log" || fail "${name}: no root password prompt on tty1"
    grep -aq 'PROBE root-password=set' "${log}.ttyS1.log" || fail "${name}: root has no password after the prompt"
    grep -aqF 'would lock root for good, so it is not accepted here.' "${log}.screen.log" \
        || fail "${name}: the empty answer was not refused"
    local host ip
    host="$(sed -n 's/^PROBE hostname=//p' "${log}.ttyS1.log" | tail -n1)"
    ip="$(sed -n 's/^PROBE ipv4=//p' "${log}.ttyS1.log" | tail -n1)"
    grep -qF "Bluefin Server ${host} (tty1)" "${log}.login-screen.log" || fail "${name}: the tty1 banner does not show the hostname ${host}"
    grep -qE ": ${ip//./\\.}( |$)" "${log}.login-screen.log" || fail "${name}: the tty1 banner does not list ${ip}"
    grep -qF "ssh root@${ip}" "${log}.login-screen.log" || fail "${name}: the tty1 banner has no SSH line for ${ip}"
}

if [ "${install_mode}" = console ]; then
    probe_creds "${state}/probe.sh" prompt
    echo "==> 3/${steps} first boot of the target: profile account and login typed at tty1"
    console_first_boot 3-first-boot
else
    probe_creds "${state}/probe.sh"
    echo "==> 3/${steps} first boot of the target (creates slot B and the xfs root)"
    boot 3-first-boot 'PROBE failed=' "${disk[@]}" -nic user,model=virtio-net-pci "${creds[@]}"
    # The passwd.hashed-password.root credential answered the prompt, as given.
    grep -aq 'PROBE root-password=locked' "${state}/3-first-boot.ttyS1.log" || fail "3-first-boot: the credential did not answer the root password prompt"
fi
check_disk_boot 3-first-boot 1 "${ver}" 2
check_issue 3-first-boot

if [ "${install_mode}" = diskless-console ]; then
    echo "PASS: a diskless boot installed ${ver} at the console: root logged in at tty1 with this run's password, the documented systemd-sysinstall command listed the disks, took the target by its number, erase, firmware registration and 'yes', and left the other disk blank; the target booted from its own bluefin_usr_${ver} slot with slot B and the xfs root created on first boot and no failed units"
    exit 0
fi

echo "==> 4/${steps} boot the target with the installer still attached"
boot 4-with-installer 'PROBE failed=' "${disk[@]}" "${stick[@]}" -nic user,model=virtio-net-pci "${creds[@]}"
check_disk_boot 4-with-installer 2 "${ver}" 2

if [ "${target_kind}" = prior-install ]; then
    echo "==> 5/6 install again over that Bluefin install (ESP, usr A + B, xfs root)"
    # The firmware now boots the target's own entry first; picking the stick
    # in the boot menu is what a user does. Drop that entry instead.
    cp "${state}/vars-enrolled.fd" "${vars}"
    run_install 5-reinstall
    echo "==> 6/6 boot the reinstalled target (a new xfs root and slot B)"
    boot 6-reinstalled-boot 'PROBE failed=' "${disk[@]}" -nic user,model=virtio-net-pci "${creds[@]}"
    check_disk_boot 6-reinstalled-boot 1 "${ver}" 2
fi

if [ "${install_mode}" = console ]; then
    login_proof="the first boot refused an empty root password twice in a row and two that differ, took one typed at tty1, showed the hostname and IP address on the login banner, and root logged in at tty1 with it"
    [ "${profile}" != home-server ] || login_proof="${login_proof}; the Homebrew seed archive and its first-boot unit were in place"
    echo "PASS: offline installer installed ${ver} at the console: the target picked $([ "${console_disks}" = 1 ] && echo 'with Enter alone as the only disk' || echo 'by number') from a list with size and model, confirmed, 'installed, remove the USB stick' shown before the restart; ${login_proof}"
    exit 0
fi
[ -n "${next}" ] || { echo "PASS: offline installer installed ${ver} onto a ${target_kind} disk$([ "${target_kind}" = prior-install ] && echo ' and again over that install')$([ "${secure_boot}" = off ] && echo ' without Secure Boot, only once a credential allowed it'); the target booted from its own bluefin_usr_${ver} slot (also with the installer attached) with slot B and the xfs root created on first boot and no failed units"; exit 0; }

if [ -n "${next_ver}" ]; then
    # A local release server: next/ is <next> as built, foreign/ the same
    # files with SHA256SUMS signed by a key the image does not trust.
    www="${state}/www"
    mkdir -p "${www}/foreign"
    ln -s "${next}" "${www}/next"
    for f in "${next}"/*; do [ -f "${f}" ] && ln -s "${f}" "${www}/foreign/${f##*/}"; done
    rm "${www}/foreign/SHA256SUMS.gpg"
    export GNUPGHOME="${state}/gnupg"
    mkdir -m 0700 "${GNUPGHOME}"
    gpg --batch --quiet --passphrase '' --quick-gen-key 'Dogfood Foreign Key <foreign@invalid>' default sign never
    gpg --batch --quiet --detach-sign --output "${www}/foreign/SHA256SUMS.gpg" "${next}/SHA256SUMS"
    (cd "${www}" && exec python3 -m http.server --bind 127.0.0.1 "${port}" >"${state}/http.log" 2>&1) &
    http_pid=$!
fi

checks="an unreachable and a foreign-signed source, then ${next_ver}"
[ -n "${next_ver}" ] || checks="the newest release from the image's own source"
echo "==> 5/${steps} update checks on ${ver}: ${checks}"
probe_creds "${state}/probe-update.sh"
boot 5-update 'PROBE update-done' "${disk[@]}" -nic user,model=virtio-net-pci "${creds[@]}"
check_disk_boot 5-update 3 "${ver}" 2 failures-expected
log5="${state}/5-update.ttyS1.log"
if [ -n "${next_ver}" ]; then
    grep -aqE 'PROBE check-unreachable=[1-9][0-9]* unit=failed' "${log5}" || fail "an unreachable source did not fail systemd-sysupdate.service"
    grep -aqE 'PROBE check-foreign=[1-9][0-9]* unit=failed' "${log5}" || fail "a foreign-signed set did not fail systemd-sysupdate.service"
    grep -aqF "PROBE check-new=${next_ver}" "${log5}" || fail "systemd-sysupdate check-new did not find ${next_ver}: $(grep -ao 'PROBE check-new=.*' "${log5}")"
else
    next_ver="$(sed -n 's/^PROBE staged=\([^ ]*\) .*/\1/p' "${log5}" | tail -n1)"
    [ -n "${next_ver}" ] && [ "${next_ver}" != "${ver}" ] \
        && [ "$(printf '%s\n%s\n' "${ver}" "${next_ver}" | sort -V | tail -n1)" = "${next_ver}" ] \
        || fail "no release newer than ${ver} was staged from the image's own source"
fi
grep -aq 'PROBE check-update=0 unit=' "${log5}" || fail "systemd-sysupdate.service did not stage ${next_ver}"
grep -aq "PROBE staged=${next_ver} pending=yes" "${log5}" || fail "${next_ver} is not staged: $(grep -ao 'PROBE staged=.*' "${log5}")"

echo "==> 6/${steps} boot the updated target"
probe_creds "${state}/probe-updated.sh"
boot 6-updated 'PROBE ssh-login=' "${disk[@]}" -nic user,model=virtio-net-pci "${creds[@]}"
check_disk_boot 6-updated 4 "${next_ver}" 0
grep -aq 'PROBE bless=good' "${state}/6-updated.ttyS1.log" || fail "6-updated: the boot-counted ${next_ver} UKI was not blessed"
grep -aq 'PROBE ssh-login=ok' "${state}/6-updated.ttyS1.log" \
    || fail "6-updated: SSH key login failed: $(grep -a 'ssh' "${state}/6-updated.ttyS1.log" | tail -n 5)"
grep -aq 'PROBE ssh-root-locked=L' "${state}/6-updated.ttyS1.log" \
    || fail "6-updated: root was not locked for the SSH key login: $(grep -ao 'PROBE ssh-root-locked=.*' "${state}/6-updated.ttyS1.log")"

checked="a local server after failing on an unreachable and a foreign-signed source"
[ "${next}" != release ] || checked="the image's own source"
echo "PASS: offline installer installed ${ver}; the installed disk had its update timers on and the image keyring, staged ${next_ver} from ${checked}, and booted it blessed from slot B with locked-root SSH key login working"
