#!/usr/bin/env bash
# Offline QEMU check of the runtime, CLI and VPN sysexts plus Homebrew seed
# on a single installed Secure Boot disk:
#   - base-image Homebrew seed extracts for UID 1000 and `brew --version` runs
#   - podman, docker, nspawn-org, tailscale and netbird sysexts merge cleanly
#   - VPN daemons stay disabled by preset until an operator enables them
#   - bluefin-oci-owner-prepare sets up subuid/subgid, linger and user@1000
#   - rootless Podman socket + Quadlet generator dry-run rewrite to private path
#   - rootless Docker daemon answers on its user socket (no rootful /run/docker.sock)
#   - nspawn-org CLI runs
#   - tailscaled and netbird start, open their Unix sockets, answer status RPCs
#     offline, and stop cleanly
#   - unmerging all 5 sysexts succeeds with zero failed units
#
# Usage: dogfood-sysexts.sh <dir with the release set>
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
dir="$(realpath "${1:?usage: $0 <dir>}")"
# shellcheck disable=SC2012 # release file names have no odd characters
uki="$(ls "${dir}"/bluefin-server-[0-9]*.efi "${dir}"/bluefin-server-netboot_*.esp.raw 2>/dev/null | tail -n1 || true)"
[ -f "${uki}" ] || { echo "ERROR: no bluefin-server-<ver>.efi or netboot ESP in ${dir}" >&2; exit 1; }
ver="${uki##*/bluefin-server-}"; ver="${ver#netboot_}"; ver="${ver%.efi}"; ver="${ver%.esp.raw}"

sysexts=(podman docker nspawn-org tailscale netbird)
export DOGFOOD_STATE="${DOGFOOD_STATE:-dist/dogfood-sysexts}"
state="$(realpath -m "${DOGFOOD_STATE}")"

echo "==> 1/2 install ${dir##*/} to disk"
DOGFOOD_SYSEXT=zfs bash "${here}/dogfood-install.sh" "${dir}"

export DOGFOOD_PORT="${DOGFOOD_PORT:-8765}"
export DOGFOOD_STATE_DISK="${state}/disk.raw"
export DOGFOOD_VARS="${state}/vars.fd"
export DOGFOOD_BOOT=disk

mkdir -p "${state}/serve" "${state}/creds"
for s in "${sysexts[@]}"; do
    src="${dir}/${s}_${ver}.raw.zst"
    [ -f "${src}" ] || { echo "ERROR: missing ${src}" >&2; exit 1; }
    ln -sf "${src}" "${state}/serve/${s}_${ver}.raw.zst"
done
# Minimal rootfs tar (usr/lib/lib64/bin layout) so rootless podman and docker
# execute a real container offline by bind-mounting the host /usr read-only.
python3 - "${state}/serve/empty-rootfs.tar" <<'PY'
import sys, tarfile
with tarfile.open(sys.argv[1], "w") as tf:
    for d in ("usr", "tmp", "etc"):
        info = tarfile.TarInfo(d)
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        tf.addfile(info)
    for link, target in (("lib", "usr/lib"), ("lib64", "usr/lib64"), ("bin", "usr/bin")):
        info = tarfile.TarInfo(link)
        info.type = tarfile.SYMTYPE
        info.linkname = target
        tf.addfile(info)
PY

cat > "${state}/creds/sysusers.extra" <<'EOF'
u bluefin 1000 "Dogfood user" /var/home/bluefin /bin/bash
EOF
cat > "${state}/creds/tmpfiles.extra" <<'EOF'
d /var/home/bluefin 0755 1000 1000 -
EOF

cat > "${state}/sysexts.probe" <<EOF
ver="${ver}"
port="${DOGFOOD_PORT}"
set +e

# 1. Base-image Homebrew seed for UID 1000.
systemctl start bluefin-homebrew-seed.service
hb_rc=\$?
hb_ver="\$(su -s /bin/bash - bluefin -c '/home/linuxbrew/.linuxbrew/bin/brew --version' 2>/dev/null | head -n1)"
echo "PROBE homebrew=rc:\${hb_rc} ver:\${hb_ver:-missing}"
# bash alone answers \`brew --version\`, so start the vendored Ruby as well.
rb_ver="\$(su -s /bin/bash - bluefin -c '/home/linuxbrew/.linuxbrew/Homebrew/Library/Homebrew/vendor/portable-ruby/current/bin/ruby -v' 2>/dev/null || true)"
echo "PROBE homebrew-ruby=\${rb_ver:-missing}"

# 2. Fetch and merge all 5 image-locked sysexts from the local HTTP server.
mkdir -p /var/lib/extensions
fetch_ok=1
for s in podman docker nspawn-org tailscale netbird; do
    if ! curl -sSf "http://10.0.2.2:\${port}/\${s}_\${ver}.raw.zst" | zstd -dq -o "/var/lib/extensions/\${s}_\${ver}.raw"; then
        echo "PROBE-LOG fetch failed: \${s}"
        fetch_ok=0
    fi
done
systemd-sysext refresh
systemctl daemon-reload
merged_count=0
for s in podman docker nspawn-org tailscale netbird; do
    [ -e "/usr/lib/extension-release.d/extension-release.\${s}_\${ver}" ] && merged_count=\$((merged_count + 1))
done
echo "PROBE sysexts-merged=fetch:\${fetch_ok} count:\${merged_count}/5"

# 3. VPN services must ship disabled by preset.
ts_enabled="\$(systemctl is-enabled tailscaled.service 2>/dev/null || true)"
nb_enabled="\$(systemctl is-enabled netbird.service 2>/dev/null || true)"
echo "PROBE vpn-presets=tailscale:\${ts_enabled:-unknown} netbird:\${nb_enabled:-unknown}"

# 4. Prepare rootless Podman and Docker for UID 1000.
for engine in podman docker; do
    mkdir -p "/etc/sysupdate.d/\${engine}.feature.d"
    printf '[Feature]\nEnabled=true\n' > "/etc/sysupdate.d/\${engine}.feature.d/enable.conf"
done
systemctl start bluefin-oci-owner-prepare.service
prep_rc=\$?
subuid="\$(grep -c '^bluefin:' /etc/subuid 2>/dev/null || echo 0)"
subgid="\$(grep -c '^bluefin:' /etc/subgid 2>/dev/null || echo 0)"
linger="\$(loginctl show-user bluefin -p Linger --value 2>/dev/null || echo no)"
user_mgr="\$(systemctl is-active user@1000.service 2>/dev/null || echo inactive)"
echo "PROBE oci-prepare=rc:\${prep_rc} subuid:\${subuid} subgid:\${subgid} linger:\${linger} user:\${user_mgr}"

# 5. Rootless Podman socket + Quadlet generator dry-run (wrapper already passes -user).
pm_ver="\$(su -s /bin/bash - bluefin -c '/usr/lib/bluefin/podman/podman --version' 2>/dev/null | head -n1)"
pm_sock="\$(su -s /bin/bash bluefin -c 'XDG_RUNTIME_DIR=/run/user/1000 systemctl --user is-active bluefin-podman.socket' 2>/dev/null || echo inactive)"
pm_rootless="\$(su -s /bin/bash bluefin -c 'XDG_RUNTIME_DIR=/run/user/1000 CONTAINER_HOST=unix:///run/user/1000/bluefin-podman/api.sock /usr/lib/bluefin/podman/podman info --format "{{.Host.Security.Rootless}}"' 2>/dev/null || echo fail)"
qdir="\$(mktemp -d)"
printf '[Container]\nImage=localhost/test:latest\n' > "\${qdir}/test.container"
q_out="\$(QUADLET_UNIT_DIRS="\${qdir}" /usr/lib/systemd/user-generators/podman-user-generator -dryrun 2>/dev/null || true)"
q_exec="\$(printf '%s\n' "\${q_out}" | grep -c '^ExecStart=/usr/lib/bluefin/podman/podman ' || true)"
rm -rf "\${qdir}"
pm_rootful="\$(test -e /run/podman/podman.sock && echo present || echo absent)"
pm_bin_ver="\$(su -s /bin/bash - bluefin -c 'unset LD_LIBRARY_PATH; /usr/lib/bluefin/podman/bin/podman --version' 2>/dev/null | head -n1)"
crun_bin_ver="\$(su -s /bin/bash - bluefin -c 'unset LD_LIBRARY_PATH; /usr/lib/bluefin/podman/bin/crun --version' 2>/dev/null | head -n1)"
pm_pause=fail
pm_pause_pid=""
pm_ps_err=""
if su -s /bin/bash bluefin -c 'HOME=/var/home/bluefin XDG_RUNTIME_DIR=/run/user/1000 /usr/lib/bluefin/podman/podman unshare true' >/dev/null 2>&1; then
    sleep 1
    pm_pause_pid="\$(cat /run/user/1000/libpod/tmp/pause.pid 2>/dev/null || true)"
    if [ -n "\${pm_pause_pid}" ] && kill -0 "\${pm_pause_pid}" 2>/dev/null; then
        if pm_ps_err="\$(su -s /bin/bash bluefin -c 'HOME=/var/home/bluefin XDG_RUNTIME_DIR=/run/user/1000 /usr/lib/bluefin/podman/podman ps >/dev/null' 2>&1)"; then
            case "\${pm_ps_err}" in
                *"not a pause process"*) ;;
                *) pm_pause=ok ;;
            esac
        fi
    fi
fi
[ "\${pm_pause}" = ok ] || echo "PROBE-LOG podman-pause: pid=\${pm_pause_pid:-missing} err=\${pm_ps_err:-none}"
echo "PROBE podman-rpath=bin:\${pm_bin_ver:+ok} crun:\${crun_bin_ver:+ok} pause:\${pm_pause}"
curl -sSf "http://10.0.2.2:\${port}/empty-rootfs.tar" -o /tmp/empty-rootfs.tar
chmod 644 /tmp/empty-rootfs.tar
pm_run=fail
if su -s /bin/bash bluefin -c 'HOME=/var/home/bluefin XDG_RUNTIME_DIR=/run/user/1000 CONTAINER_HOST=unix:///run/user/1000/bluefin-podman/api.sock /usr/lib/bluefin/podman/podman import /tmp/empty-rootfs.tar localhost/dogfood-empty:latest && HOME=/var/home/bluefin XDG_RUNTIME_DIR=/run/user/1000 CONTAINER_HOST=unix:///run/user/1000/bluefin-podman/api.sock /usr/lib/bluefin/podman/podman run --rm -v /usr:/usr:ro localhost/dogfood-empty:latest /usr/bin/true' > /tmp/podman-run.log 2>&1; then
    pm_run=ok
else
    sed 's/^/PROBE-LOG podman-run: /' /tmp/podman-run.log | tail -n 15
fi
echo "PROBE podman=ver:\${pm_ver:+ok} sock:\${pm_sock} rootless:\${pm_rootless} quadlet:\${q_exec} rootful:\${pm_rootful} run:\${pm_run}"

# 6. Rootless Docker daemon on user socket (no rootful /run/docker.sock).
dk_ver="\$(/usr/lib/bluefin/docker/bin/docker --version 2>/dev/null | head -n1)"
dk_active="inactive"
for _ in \$(seq 30); do
    dk_active="\$(su -s /bin/bash bluefin -c 'XDG_RUNTIME_DIR=/run/user/1000 systemctl --user is-active bluefin-docker.service' 2>/dev/null || echo inactive)"
    [ "\${dk_active}" = active ] && [ -S /run/user/1000/bluefin-docker/api.sock ] && break
    sleep 1
done
[ "\${dk_active}" = active ] || journalctl -b --no-pager -o cat _SYSTEMD_USER_UNIT=bluefin-docker.service | tail -n 40 | sed 's/^/PROBE-LOG docker: /'
dk_srv="\$(su -s /bin/bash bluefin -c 'DOCKER_HOST=unix:///run/user/1000/bluefin-docker/api.sock /usr/lib/bluefin/docker/bin/docker version --format "{{.Server.Version}}"' 2>/dev/null || true)"
dk_rootful="\$(test -e /run/docker.sock && echo present || echo absent)"
dk_run=fail
if su -s /bin/bash bluefin -c 'DOCKER_HOST=unix:///run/user/1000/bluefin-docker/api.sock /usr/lib/bluefin/docker/bin/docker import /tmp/empty-rootfs.tar dogfood-empty:latest >/dev/null 2>&1 && DOCKER_HOST=unix:///run/user/1000/bluefin-docker/api.sock /usr/lib/bluefin/docker/bin/docker run --rm -v /usr:/usr:ro dogfood-empty:latest /usr/bin/true' > /tmp/docker-run.log 2>&1; then
    dk_run=ok
else
    sed 's/^/PROBE-LOG docker-run: /' /tmp/docker-run.log | tail -n 15
fi
rm -f /tmp/empty-rootfs.tar /tmp/podman-run.log /tmp/docker-run.log
echo "PROBE docker=ver:\${dk_ver:+ok} active:\${dk_active} server:\${dk_srv:+ok} rootful:\${dk_rootful} run:\${dk_run}"

# 7. nspawn-org CLI (--version and --help).
ns_ver="\$(nspawn --version 2>/dev/null | head -n1)"
ns_help="\$(nspawn --help >/dev/null 2>&1 && echo ok || echo fail)"
echo "PROBE nspawn=\${ns_ver:+ok} help:\${ns_help}"

# 8. Tailscale daemon offline RPC check (NeedsLogin/NoState).
ts_ver="\$(tailscale version 2>/dev/null | head -n1)"
systemctl start tailscaled.service
for _ in \$(seq 20); do [ -S /run/tailscale/tailscaled.sock ] && break; sleep 1; done
ts_active="\$(systemctl is-active tailscaled.service 2>/dev/null || echo inactive)"
ts_state="\$(tailscale status --json 2>/dev/null | grep -o '"BackendState"[[:space:]]*:[[:space:]]*"[^"]*"' | sed 's/.*"\([^"]*\)"$/\1/' || true)"
systemctl stop tailscaled.service
echo "PROBE tailscale=ver:\${ts_ver:+ok} active:\${ts_active} state:\${ts_state:-unknown}"

# 9. NetBird daemon offline RPC check.
nb_ver="\$(netbird version 2>/dev/null | head -n1)"
systemctl start netbird.service
for _ in \$(seq 20); do [ -S /var/run/netbird.sock ] && break; sleep 1; done
nb_active="\$(systemctl is-active netbird.service 2>/dev/null || echo inactive)"
nb_status="\$(netbird status 2>&1 || true)"
nb_rpc=fail
if printf '%s\n' "\${nb_status}" | grep -qE 'Daemon (status|version):|Management:'; then nb_rpc=ok; fi
systemctl stop netbird.service
echo "PROBE netbird=ver:\${nb_ver:+ok} active:\${nb_active} rpc:\${nb_rpc}"

# 10. Clean teardown and unmerge.
su -s /bin/bash bluefin -c 'XDG_RUNTIME_DIR=/run/user/1000 systemctl --user disable --now bluefin-docker.service bluefin-podman.socket' >/dev/null 2>&1 || true
su -s /bin/bash bluefin -c 'XDG_RUNTIME_DIR=/run/user/1000 systemctl --user stop bluefin-podman.service' >/dev/null 2>&1 || true
rm -f /var/lib/extensions/podman_*.raw /var/lib/extensions/docker_*.raw \
      /var/lib/extensions/nspawn-org_*.raw /var/lib/extensions/tailscale_*.raw \
      /var/lib/extensions/netbird_*.raw
systemd-sysext refresh
left=0
for s in podman docker nspawn-org tailscale netbird; do
    [ -e "/usr/lib/extension-release.d/extension-release.\${s}_\${ver}" ] && left=\$((left + 1))
done
echo "PROBE unmerge=left:\${left}"
EOF

echo "==> 2/2 boot with provisioned user, merge and verify all 5 sysexts + Homebrew"
log="${state}/2-sysexts.log"
DOGFOOD_CREDS="${state}/creds" DOGFOOD_SERVE_EXTRA="${state}/serve" \
DOGFOOD_EXTRA_PROBE="${state}/sysexts.probe" DOGFOOD_TIMEOUT="${DOGFOOD_TIMEOUT:-900}" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${log}"

rc=0
check() { grep -qE "$@" "${log}" || { echo "FAIL: no match in ${log}: ${*: -1}" >&2; rc=1; }; }
check 'PROBE homebrew=rc:0 ver:Homebrew '
check 'PROBE homebrew-ruby=ruby '
check 'PROBE sysexts-merged=fetch:1 count:5/5'
check 'PROBE vpn-presets=tailscale:disabled netbird:disabled'
check 'PROBE oci-prepare=rc:0 subuid:[1-9][0-9]* subgid:[1-9][0-9]* linger:yes user:active'
check 'PROBE podman=ver:ok sock:active rootless:true quadlet:[1-9][0-9]* rootful:absent run:ok'
check 'PROBE podman-rpath=bin:ok crun:ok pause:ok'
check 'PROBE docker=ver:ok active:active server:ok rootful:absent run:ok'
check 'PROBE nspawn=ok help:ok'
check 'PROBE tailscale=ver:ok active:active state:(NeedsLogin|NoState)'
check 'PROBE netbird=ver:ok active:active rpc:ok'
check 'PROBE unmerge=left:0'
check 'PROBE failed=0'
[ "${rc}" = 0 ] || exit 1
echo "PASS: Homebrew seed and podman/docker/nspawn-org/tailscale/netbird sysexts verified offline on a disk install"
