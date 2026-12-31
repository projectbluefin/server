#!/usr/bin/env bash
# QEMU Secure Boot end-to-end check for Homelab USB installer remote config
# pull & ESP URL caching (projectbluefin/server#1019).
#
#   1. Generates a throwaway test CA + server cert for 10.0.2.2 (QEMU slirp)
#      and starts an HTTPS server serving:
#        - /git/homelab.git  smart-HTTP bare repo (git http-backend) with
#                            homelab-control-plane.bu and homelab-node.bu
#        - /raw-cp.bu        raw Butane file
#        - /error.bu         HTML error page
#   2. Test A (CP): boots the stick interactively ("Homelab: control plane")
#      with ca.crt injected at /bluefin/homelab/ca.crt, enters the HTTPS Git
#      repo URL on tty1, installs to disk, confirms config-urls was persisted
#      to the stick ESP, and boots the installed CP disk offline (-nic none)
#      verifying the remote Ignition marker was applied.
#   3. Test B (Node): switches the SAME stick's loader.conf to "Homelab: node",
#      verifies Choice [1] defaults to the cached Git repo URL, presses Enter,
#      verifies the passphrase prompt names the URL (not "on this stick"),
#      installs to a second disk, and boots it offline verifying its marker.
#   4. Test C (RO + retry): boots the stick read-only (readonly=on), tests
#      HTML error rejection + retry with raw-cp.bu, verifies the non-fatal
#      read-only cache warning, and confirms the disk question is reached.
#
# Usage: dogfood-homelab-remote.sh <dir with bluefin-server-installer_<ver>.raw>
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
dir="$(realpath "${1:?usage: $0 <artifact dir>}")"
state="$(realpath -m "${DOGFOOD_STATE:-dist/dogfood-homelab-remote}")"
http_port="${DOGFOOD_REMOTE_PORT:-18443}"
target_serial=bluefin-target

# shellcheck disable=SC2012
installer="$(ls "${dir}"/bluefin-server-installer_*.raw 2>/dev/null | tail -n1)" \
    || { echo "ERROR: no bluefin-server-installer_<ver>.raw in ${dir}" >&2; exit 1; }

# shellcheck source=scripts/dogfood-firmware.sh
. "${here}/dogfood-firmware.sh"
code="$(ovmf_code)" || exit 1
vars_tmpl="$(ovmf_vars)" || exit 1

rm -rf "${state}"
mkdir -p "${state}/static" "${state}/git" "${state}/tls"

declare -A pid=()
tpm_pids=()
srv_pid=""
cleanup() {
    kill "${pid[@]}" "${tpm_pids[@]}" ${srv_pid} 2>/dev/null || true
}
trap cleanup EXIT
fail() { echo "FAIL: $* (logs: ${state})" >&2; exit 1; }
cred() { printf 'type=11,value=io.systemd.credential.binary:%s=%s' "$1" "$(base64 -w0 < "$2")"; }
countme_off="$(dogfood_countme_off "${state}/no-countme.conf")"

# Generate test CA + server cert for 10.0.2.2 (uses openssl CLI if available,
# otherwise falls back to Python cryptography? lab-runner ships openssl).
cat > "${state}/tls/openssl.cnf" <<'EOF'
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = 10.0.2.2
[ext]
subjectAltName = IP:10.0.2.2,IP:127.0.0.1
basicConstraints = CA:FALSE
keyUsage = digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
EOF
openssl req -x509 -newkey rsa:2048 -nodes -days 2 \
    -keyout "${state}/tls/ca.key" -out "${state}/tls/ca.crt" \
    -subj "/CN=Bluefin Dogfood CA" -addext "basicConstraints=critical,CA:TRUE" >/dev/null 2>&1
openssl req -newkey rsa:2048 -nodes \
    -keyout "${state}/tls/srv.key" -out "${state}/tls/srv.csr" \
    -config "${state}/tls/openssl.cnf" >/dev/null 2>&1
openssl x509 -req -in "${state}/tls/srv.csr" \
    -CA "${state}/tls/ca.crt" -CAkey "${state}/tls/ca.key" -CAcreateserial \
    -out "${state}/tls/srv.crt" -days 2 -extensions ext -extfile "${state}/tls/openssl.cnf" >/dev/null 2>&1

# Build bare Git repo with customized control-plane and node Butane configs.
work="${state}/repo-work"
mkdir -p "${work}"
cat > "${work}/homelab-control-plane.bu" <<'EOF'
variant: fcos
version: 1.7.0
storage:
  files:
    - path: /etc/bluefin/homelab.conf
      mode: 0600
      overwrite: true
      contents:
        inline: |
          HOMELAB_ROLE=control-plane
    - path: /etc/bluefin/remote-cp-marker
      mode: 0644
      overwrite: true
      contents:
        inline: |
          from-git-cp
EOF
cat > "${work}/homelab-node.bu" <<'EOF'
variant: fcos
version: 1.7.0
storage:
  files:
    - path: /etc/bluefin/homelab.conf
      mode: 0600
      overwrite: true
      contents:
        inline: |
          HOMELAB_ROLE=node
    - path: /etc/bluefin/remote-node-marker
      mode: 0644
      overwrite: true
      contents:
        inline: |
          from-git-node
EOF
cp "${work}/homelab-control-plane.bu" "${state}/static/raw-cp.bu"
cp "${work}/homelab-node.bu" "${state}/static/raw-node.bu"
printf '<!DOCTYPE html><html><body>not a config</body></html>\n' > "${state}/static/error.bu"
printf '!*' > "${state}/passwd.hashed-password.root"

git -C "${work}" init -b main >/dev/null 2>&1
git -C "${work}" config user.name Dogfood
git -C "${work}" config user.email dogfood@example.invalid
git -C "${work}" add -A
git -C "${work}" commit -m "homelab configs" >/dev/null 2>&1
git clone --bare "${work}" "${state}/git/homelab.git" >/dev/null 2>&1

# Start HTTPS server with smart-HTTP git-http-backend.
python3 - "${state}/static" "${state}/git" "${state}/tls/srv.crt" "${state}/tls/srv.key" "${http_port}" >"${state}/https.log" 2>&1 <<'PY' &
import http.server, os, ssl, subprocess, sys
static_root, git_root, cert, key, port = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.address_string()} - {fmt % args}\n")
        sys.stderr.flush()

    def _git(self):
        path, _, query = self.path.partition("?")
        rel = path[len("/git"):]
        env = {
            **os.environ,
            "GIT_PROJECT_ROOT": git_root,
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": rel,
            "QUERY_STRING": query,
            "REQUEST_METHOD": self.command,
            "CONTENT_TYPE": self.headers.get("Content-Type", ""),
        }
        clen = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(clen) if clen > 0 else b""
        p = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True, check=False)
        sep = b"\r\n\r\n" if b"\r\n\r\n" in p.stdout else b"\n\n"
        head, _, payload = p.stdout.partition(sep)
        status, headers = 200, []
        for line in head.decode("latin1").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() == "status":
                    status = int(v.strip().split()[0])
                else:
                    headers.append((k.strip(), v.strip()))
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _static(self):
        rel = self.path.partition("?")[0].lstrip("/")
        target = os.path.realpath(os.path.join(static_root, rel))
        if not target.startswith(os.path.realpath(static_root)) or not os.path.isfile(target):
            self.send_response(404); self.end_headers(); return
        data = open(target, "rb").read()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._git() if self.path.startswith("/git/") else self._static()

    def do_POST(self):
        self._git() if self.path.startswith("/git/") else (self.send_response(405), self.end_headers())

srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(certfile=cert, keyfile=key)
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
srv.serve_forever()
PY
srv_pid=$!
sleep 1
kill -0 "${srv_pid}" 2>/dev/null || fail "HTTPS git server failed to start"

# Foreground VT mirror (tty1) over virtio-serial.
cat > "${state}/screen.sh" <<'SCREEN'
export LC_ALL=C
port=/dev/virtio-ports/dogfood.screen last=""
while :; do
    if [ -w "${port}" ] && [ -r /dev/vcsa ]; then
        read -r _ cols _ y < <(od -An -tu1 -N4 /dev/vcsa)
        screen="cursor ${y}
$(tr '\000-\037\177-\377' '?' < /dev/vcs | fold -w "${cols:-80}" | sed 's/ *$//')"
        if [ "${screen}" != "${last}" ]; then
            printf '=== screen %s %s\n' "$(cut -d' ' -f1 /proc/uptime)" "${screen}" > "${port}"
            last="${screen}"
        fi
    fi
    sleep 0.5
done
SCREEN
cat > "${state}/screen.service" <<'UNIT'
[Unit]
Description=Dogfood screen mirror
DefaultDependencies=no
Conflicts=shutdown.target
Before=shutdown.target
[Service]
ImportCredential=dogfood.screen
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/dogfood.screen
UNIT
printf '[Unit]\nWants=dogfood-screen.service\n' > "${state}/screen-wants.conf"
screen_creds=(
    -smbios "$(cred dogfood.screen "${state}/screen.sh")"
    -smbios "$(cred systemd.extra-unit.dogfood-screen.service "${state}/screen.service")"
    -smbios "$(cred systemd.unit-dropin.sysinit.target~dogfood-screen "${state}/screen-wants.conf")"
)

# Probe unit for offline first-boot verification of installed disks.
cat > "${state}/probe.service" <<'UNIT'
[Unit]
Description=Dogfood boot probe
After=multi-user.target
[Service]
Type=oneshot
ImportCredential=dogfood.probe
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS1
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/dogfood.probe
[Install]
WantedBy=multi-user.target
UNIT
printf '[Unit]\nWants=dogfood-probe.service\n' > "${state}/probe-wants.conf"

# Mirror install journal to ttyS2 for debugging.
cat > "${state}/journal.service" <<'EOF'
[Unit]
Description=Dogfood journal mirror
DefaultDependencies=no
After=systemd-journal-flush.service
[Service]
ExecStart=journalctl -b -f --no-pager -o short-monotonic
StandardOutput=tty
TTYPath=/dev/ttyS2
EOF
printf '[Unit]\nWants=dogfood-journal.service\n' > "${state}/journal-wants.conf"
journal_creds=(
    -smbios "$(cred systemd.extra-unit.dogfood-journal.service "${state}/journal.service")"
    -smbios "$(cred systemd.unit-dropin.sysinit.target~dogfood-journal "${state}/journal-wants.conf")"
)

# Prepare shared writable stick copy with ca.crt injected.
stick="${state}/stick.raw"
cp --sparse=always "${installer}" "${stick}"
esp_off() {
    sfdisk --json "$1" | python3 -c 'import json, sys
parts = json.load(sys.stdin)["partitiontable"]["partitions"]
print(next(p["start"] for p in parts if p.get("name") == "bluefin-installer") * 512)'
}
off="$(esp_off "${stick}")"
mcopy -o -i "${stick}@@${off}" "${state}/tls/ca.crt" ::/bluefin/homelab/ca.crt

set_stick_default() {
    local role="$1"
    printf 'timeout 3\nconsole-mode keep\nsecure-boot-enroll if-safe\ndefault bluefin-server-installer_*@homelab-%s\n' "${role}" \
        > "${state}/loader.conf"
    mcopy -o -i "${stick}@@${off}" "${state}/loader.conf" ::/loader/loader.conf
}

vm() {
    local name="$1" machine="$2" log="${state}/$1"
    shift 2
    [ -f "${state}/${machine}-vars.fd" ] || cp "${vars_tmpl}" "${state}/${machine}-vars.fd"
    local tpm=()
    if [ -d "${state}/${machine}-tpm" ] && command -v swtpm >/dev/null 2>&1; then
        rm -f "${state}/${machine}-tpm/sock"
        swtpm socket --tpm2 --tpmstate "dir=${state}/${machine}-tpm" \
            --ctrl "type=unixio,path=${state}/${machine}-tpm/sock" --flags startup-clear --terminate \
            > "${log}.swtpm.log" 2>&1 &
        tpm_pids+=($!)
        for _ in $(seq 50); do [ -S "${state}/${machine}-tpm/sock" ] && break; sleep 0.1; done
        # shellcheck disable=SC2054
        tpm=(-chardev "socket,id=chrtpm,path=${state}/${machine}-tpm/sock"
             -tpmdev emulator,id=tpm0,chardev=chrtpm -device tpm-crb,tpmdev=tpm0)
    fi
    rm -f "${log}.mon"
    # shellcheck disable=SC2054
    qemu-system-x86_64 -machine q35,smm=on,accel=kvm -cpu host -m 4096 -smp 2 \
        -global driver=cfi.pflash01,property=secure,value=on \
        -drive if=pflash,format=raw,unit=0,readonly=on,file="${code}" \
        -drive if=pflash,format=raw,unit=1,file="${state}/${machine}-vars.fd" \
        -display none -no-reboot "${tpm[@]}" \
        -smbios "$(cred systemd.unit-dropin.projectbluefin-countme.service "${countme_off}")" \
        "$@" \
        -serial "file:${log}.ttyS0" -serial "file:${log}.ttyS1" -serial "file:${log}.ttyS2" \
        -monitor "unix:${log}.mon,server=on,wait=off" \
        -device virtio-serial-pci,id=dogfood-vser \
        -chardev "file,id=dogfood-screen,path=${log}.screen.log" \
        -device virtserialport,bus=dogfood-vser.0,chardev=dogfood-screen,name=dogfood.screen \
        </dev/null >"${log}.qemu.log" 2>&1 &
    pid[${name}]=$!
    for _ in $(seq 50); do [ -S "${log}.mon" ] && break; sleep 0.1; done
}

alive() { kill -0 "${pid[$1]}" 2>/dev/null; }
stop_vm() { kill "${pid[$1]}" 2>/dev/null || true; wait "${pid[$1]}" 2>/dev/null || true; unset 'pid[$1]'; }

wait_serial() {
    local deadline=$(( $(date +%s) + ${3:-180} ))
    while alive "$1" && [ "$(date +%s)" -lt "${deadline}" ]; do
        grep -aqE -- "$2" "${state}/$1.ttyS0" 2>/dev/null && return 0
        sleep 1
    done
    tail -n 30 "${state}/$1.ttyS0" >&2 || true
    fail "$1: serial never matched '$2'"
}

wait_screen() {
    local deadline=$(( $(date +%s) + ${3:-300} ))
    while alive "$1" && [ "$(date +%s)" -lt "${deadline}" ]; do
        grep -aqE -- "$2" "${state}/$1.screen.log" 2>/dev/null && return 0
        sleep 1
    done
    tail -n 40 "${state}/$1.screen.log" >&2 || true
    fail "$1: screen never matched '$2'"
}

wait_exit() {
    local deadline=$(( $(date +%s) + ${2:-600} ))
    while alive "$1" && [ "$(date +%s)" -lt "${deadline}" ]; do sleep 1; done
    ! alive "$1" || fail "$1: did not exit within ${2:-600}s"
    wait "${pid[$1]}" 2>/dev/null || true
    unset 'pid[$1]'
}

wait_journal() {
    local deadline=$(( $(date +%s) + ${3:-15} ))
    while [ "$(date +%s)" -lt "${deadline}" ]; do
        grep -aqE -- "$2" "${state}/$1.ttyS2" 2>/dev/null && return 0
        sleep 1
    done
    grep -a 'bluefin-homelab-install' "${state}/$1.ttyS2" | tail -n 20 >&2 || true
    fail "$1: journal never matched '$2'"
}

wait_probe() {
    local deadline=$(( $(date +%s) + ${3:-300} ))
    while alive "$1" && [ "$(date +%s)" -lt "${deadline}" ]; do
        grep -aqE -- "$2" "${state}/$1.ttyS1" 2>/dev/null && { sleep 2; return 0; }
        sleep 2
    done
    tail -n 40 "${state}/$1.ttyS1" >&2 || true
    fail "$1: ttyS1 never matched '$2'"
}

type_keys() {
    python3 - "${state}/$1.mon" "$2" <<'PY'
import socket, sys, time
KEYMAP = {
    "\n": "ret", " ": "spc", "-": "minus", ".": "dot", "/": "slash",
    "=": "equal", ":": "shift-semicolon", "_": "shift-minus",
    "?": "shift-slash", "&": "shift-7",
}
cmds = []
for ch in sys.argv[2]:
    if ch in KEYMAP:
        cmds.append(f"sendkey {KEYMAP[ch]}")
    elif ch.isupper():
        cmds.append(f"sendkey shift-{ch.lower()}")
    else:
        cmds.append(f"sendkey {ch}")
with socket.socket(socket.AF_UNIX) as s:
    s.connect(sys.argv[1])
    for cmd in cmds:
        s.sendall(cmd.encode() + b"\n")
        time.sleep(0.08)
    time.sleep(0.4)
PY
}

repo_url="https://10.0.2.2:${http_port}/git/homelab.git"
raw_cp_url="https://10.0.2.2:${http_port}/raw-cp.bu"
raw_node_url="https://10.0.2.2:${http_port}/raw-node.bu"
err_url="https://10.0.2.2:${http_port}/error.bu"
missing_url="https://10.0.2.2:${http_port}/missing.bu"

confirm_install() {
    wait_screen "$1" 'Disk number.*or q to cancel:' 180
    type_keys "$1" $'1\n'
    wait_screen "$1" "type 'yes' to confirm" 120
    type_keys "$1" $'yes\n'
    wait_screen "$1" 'is installed\.' 900
    wait_exit "$1" 120
}

boot_and_probe() {
    local name="$1" machine="$2" target_var="$3" role="$4" marker="$5"
    local -n target_ref="${target_var}"
    cat > "${state}/${name}-probe.sh" <<EOF
echo "PROBE ${role}-marker=\$(cat /etc/bluefin/remote-${role}-marker 2>/dev/null || echo missing)"
echo "PROBE ${role}-role=\$(sed -n 's/^HOMELAB_ROLE=//p' /etc/bluefin/homelab.conf 2>/dev/null || echo missing)"
echo "PROBE ${role}-done=1"
EOF
    vm "${name}" "${machine}" "${target_ref[@]}" -nic none \
        -smbios "$(cred passwd.hashed-password.root "${state}/passwd.hashed-password.root")" \
        -smbios "$(cred dogfood.probe "${state}/${name}-probe.sh")" \
        -smbios "$(cred systemd.extra-unit.dogfood-probe.service "${state}/probe.service")" \
        -smbios "$(cred systemd.unit-dropin.multi-user.target~dogfood-probe "${state}/probe-wants.conf")"
    wait_probe "${name}" "PROBE ${role}-done=1" 300
    grep -aq "PROBE ${role}-marker=${marker}" "${state}/${name}.ttyS1" || fail "${role} remote marker missing"
    grep -aq "PROBE ${role}-role=$([ "${role}" = cp ] && echo control-plane || echo node)" "${state}/${name}.ttyS1" || fail "${role} role mismatch"
    echo "PROBE ${role}-offline-boot=ok"
    stop_vm "${name}"
}

enroll_stick() {
    vm "$1-enroll" "$1" "${stick_rw[@]}" -nic none
    wait_serial "$1-enroll" 'successfully enrolled' 120
    wait_exit "$1-enroll" 120
}

# --- Test A: CP interactive HTTPS Git + ca.crt + cache write + offline boot ---
echo "==> Test A: CP interactive HTTPS Git pull + ESP cache persistence"
set_stick_default control-plane
mkdir -p "${state}/cp-tpm"
truncate -s 16G "${state}/cp-disk.raw"
# shellcheck disable=SC2054 # commas belong to the QEMU options
stick_rw=(-drive "if=none,id=stick,format=raw,file=${stick}" -device qemu-xhci,id=xhci -device usb-storage,bus=xhci.0,drive=stick,serial=bluefin-installer,bootindex=0)
cp_target=(-drive "if=none,id=target,format=raw,file=${state}/cp-disk.raw" -device "virtio-blk-pci,drive=target,serial=${target_serial}")

enroll_stick cp
vm cp-install cp "${stick_rw[@]}" "${cp_target[@]}" -netdev user,id=n0 -device virtio-net-pci,netdev=n0 "${screen_creds[@]}" "${journal_creds[@]}"
wait_screen cp-install 'Select the Ignition/Butane configuration source:' 240
wait_screen cp-install 'Choice \[0\]:' 30
type_keys cp-install $'n\n'
wait_screen cp-install 'Config URL' 30
type_keys cp-install "${repo_url}"$'\n'
wait_screen cp-install 'Disk number.*or q to cancel:' 180
wait_journal cp-install "Homelab control-plane install: config .*homelab-control-plane\.bu" 15
confirm_install cp-install

mcopy -i "${stick}@@${off}" ::/bluefin/homelab/config-urls "${state}/config-urls.after-cp" \
    || fail "config-urls was not saved to the stick ESP after CP install"
grep -Fxq "${repo_url}" "${state}/config-urls.after-cp" \
    || fail "config-urls missing ${repo_url}"
echo "PROBE cp-cache=ok url=${repo_url}"
boot_and_probe cp-boot cp cp_target cp from-git-cp

# --- Test B: Node reboot of SAME stick reusing cached [1] URL ---
echo "==> Test B: Node reuses cached [1] Git repo URL on same stick"
set_stick_default node
truncate -s 16G "${state}/node-disk.raw"
node_target=(-drive "if=none,id=target,format=raw,file=${state}/node-disk.raw" -device "virtio-blk-pci,drive=target,serial=${target_serial}")

enroll_stick node
vm node-install node "${stick_rw[@]}" "${node_target[@]}" -netdev user,id=n0 -device virtio-net-pci,netdev=n0 "${screen_creds[@]}" "${journal_creds[@]}"
wait_screen node-install "1\\) ${repo_url}" 240
wait_screen node-install 'Choice \[1\]:' 30
type_keys node-install $'\n'
wait_screen node-install 'Join passphrase:' 180
node_pass_screen="$(awk '/^=== screen /{buf=""; next} {buf=buf $0 "\n"} END{printf "%s", buf}' "${state}/node-install.screen.log")"
if grep -q 'on this stick' <<< "${node_pass_screen}"; then
    fail "Node passphrase prompt still says 'on this stick' after remote fetch"
fi
if ! grep -q 'Validated config:' <<< "${node_pass_screen}" || ! grep -q 'SHA256:' <<< "${node_pass_screen}"; then
    fail "Node passphrase prompt cleared the validated config summary/SHA256"
fi
type_keys node-install $'alpha-beta-gamma\n'
wait_screen node-install 'Disk number.*or q to cancel:' 120
wait_journal node-install "Homelab node install: config .*homelab-node\.bu" 15
confirm_install node-install
boot_and_probe node-boot node node_target node from-git-node

# --- Test C: Read-only stick + HTML retry + role mismatch + e) edit on tty1 ---
echo "==> Test C: Read-only stick fallback + HTML retry + role-mismatch + e) edit"
set_stick_default control-plane
# shellcheck disable=SC2054 # commas belong to the QEMU options
stick_ro=(-drive "if=none,id=stick,format=raw,readonly=on,file=${stick}" -device qemu-xhci,id=xhci -device usb-storage,bus=xhci.0,drive=stick,serial=bluefin-installer,bootindex=0)
vm ro-test cp "${stick_ro[@]}" "${cp_target[@]}" -netdev user,id=n0 -device virtio-net-pci,netdev=n0 "${screen_creds[@]}" "${journal_creds[@]}"
wait_screen ro-test 'Select the Ignition/Butane configuration source:' 240
type_keys ro-test $'n\n'
wait_screen ro-test 'Config URL' 30
type_keys ro-test "${missing_url}"$'\n'
wait_screen ro-test 'Failed to fetch' 120
type_keys ro-test $'n\n'
wait_screen ro-test 'Config URL' 30
type_keys ro-test "${err_url}"$'\n'
wait_screen ro-test 'looks like HTML' 120
type_keys ro-test $'n\n'
wait_screen ro-test 'Config URL' 30
type_keys ro-test "${raw_node_url}"$'\n'
wait_screen ro-test 'Role mismatch detected!' 120
type_keys ro-test $'no\n'
wait_screen ro-test 'Skipped config due to role mismatch\.' 60
type_keys ro-test $'e\n'
wait_screen ro-test 'Edit URL:' 30
python3 - "${state}/ro-test.mon" <<'PY'
import socket, sys, time
with socket.socket(socket.AF_UNIX) as s:
    s.connect(sys.argv[1])
    s.sendall(b"sendkey ctrl-u\n")
    time.sleep(0.2)
PY
type_keys ro-test "${raw_cp_url}"$'\n'
wait_screen ro-test 'Disk number.*or q to cancel:' 120
wait_journal ro-test 'could not remount /run/bluefin/installer read-write to save config-urls' 15
wait_journal ro-test "Homelab control-plane install: config ${raw_cp_url//./\\.}" 15
echo "PROBE ro-retry-mismatch-edit-raw=ok"
stop_vm ro-test

# --- Test D: Offline unattended regression (skips all prompts, no network) ---
echo "==> Test D: Offline unattended CP install skips prompt"
set_stick_default control-plane
dropin_src="${here}/../files/os/systemd/system/systemd-sysinstall.service.d/10-bluefin-installer.conf"
exec_start="$(sed -n 's/^ExecStart=\(..*\)$/\1/p' "${dropin_src}" | tail -n1)"
cat > "${state}/sysinstall.conf" <<EOF
[Service]
StandardInput=null
StandardError=journal+console
ExecStart=
ExecStart=${exec_start} --confirm=no /dev/disk/by-id/virtio-${target_serial}
ExecStopPost=/bin/bash -c 'exec >/dev/ttyS1 2>&1; echo "PROBE sysinstall=\$\${SERVICE_RESULT} \$\${EXIT_STATUS} homelab-install=\$\$(systemctl show -P Result bluefin-homelab-install.service)"'
EOF
truncate -s 16G "${state}/unattended-disk.raw"
unatt_target=(-drive "if=none,id=target,format=raw,file=${state}/unattended-disk.raw" -device "virtio-blk-pci,drive=target,serial=${target_serial}")
vm unattended-cp cp "${stick_ro[@]}" "${unatt_target[@]}" -nic none "${journal_creds[@]}" \
    -smbios "$(cred systemd.unit-dropin.systemd-sysinstall.service "${state}/sysinstall.conf")"
wait_probe unattended-cp 'PROBE sysinstall=' 900
grep -aq 'PROBE sysinstall=success 0 homelab-install=success' "${state}/unattended-cp.ttyS1" \
    || fail "unattended offline CP install failed"
if grep -aq 'Bringing up wired network' "${state}/unattended-cp.ttyS2"; then
    fail "unattended offline install attempted to bring up networking"
fi
echo "PROBE unattended-offline=ok"
stop_vm unattended-cp

echo "PASS: live Homelab remote config pull, USB cache persistence, offline boot, RO fallback, role mismatch, e) edit, and unattended regression verified"
