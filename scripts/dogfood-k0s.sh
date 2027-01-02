#!/usr/bin/env bash
# QEMU check of the k0s sysext's default single-node controller+worker mode
# (--enable-worker --single --disable-components=helm,autopilot) on a diskless
# boot with a persistent XFS /var disk:
#   - Ignition places k0s.raw at /var/lib/k0s/k0s.raw (sha256-verified) and
#     links k0s-first-boot.service into multi-user.target.wants.
#   - The probe waits for k0s-first-boot.service to merge /run/extensions/k0s.raw
#     and start k0scontroller.service, verifies `k0s status` reports
#     Role: controller and the expected version, waits for the node and
#     CoreDNS to become Ready, and checks zero failed units.
# Needs guest internet to pull k0s's control-plane and CoreDNS images.
# DOGFOOD_DNS=<ip> adds a resolver (network.dns credential) when QEMU's DNS
# proxy cannot use the host's.
# Usage: dogfood-k0s.sh <dir with the release set>
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
dir="$(realpath "${1:?usage: $0 <dir>}")"
# shellcheck disable=SC2012 # release file names have no odd characters
sysext="$(ls "${dir}"/k0s-*.raw.zst 2>/dev/null | tail -n1)"
[ -f "${sysext}" ] || { echo "ERROR: no k0s-<ver>.raw.zst in ${dir}" >&2; exit 1; }
name="${sysext##*/}"; name="${name%.raw.zst}"
k0s_ver="${name#k0s-}"
state="$(realpath -m "${DOGFOOD_STATE:-dist/dogfood-k0s}")"
export DOGFOOD_PORT="${DOGFOOD_PORT:-8765}"

rm -rf "${state}"
mkdir -p "${state}/serve" "${state}/creds"
zstd -dqf "${sysext}" -o "${state}/serve/k0s.raw"
sum="$(sha256sum "${state}/serve/k0s.raw" | cut -d' ' -f1)"

truncate -s 20G "${state}/var.raw"
mkfs.xfs -q -L bluefin-var "${state}/var.raw"
# Mount the same disk during Ignition and after switch-root. Otherwise var.mount
# hides the seed and k0s-first-boot-fetch downloads the stable release.
printf '[Mount]\nWhat=/dev/disk/by-label/bluefin-var\nWhere=/var\nType=xfs\n' > "${state}/creds/systemd.extra-unit.var.mount"
printf '[Unit]\nWants=var.mount\n' > "${state}/creds/systemd.unit-dropin.local-fs.target~var"
if [ -n "${DOGFOOD_DNS:-}" ]; then
    printf '%s\n' "${DOGFOOD_DNS}" > "${state}/creds/network.dns"
fi

cat > "${state}/k0s.ign" <<EOF
{
  "ignition": {"version": "3.6.0"},
  "storage": {
    "filesystems": [{
      "device": "/dev/disk/by-label/bluefin-var",
      "format": "xfs",
      "path": "/var"
    }],
    "files": [{
      "path": "/var/lib/k0s/k0s.raw",
      "mode": 420,
      "overwrite": true,
      "contents": {
        "source": "http://10.0.2.2:${DOGFOOD_PORT}/k0s.raw",
        "verification": {"hash": "sha256-${sum}"}
      }
    }],
    "links": [{
      "path": "/etc/systemd/system/multi-user.target.wants/k0s-first-boot.service",
      "target": "/usr/lib/systemd/system/k0s-first-boot.service",
      "overwrite": true
    }]
  }
}
EOF

cat > "${state}/k0s.probe" <<EOF
for _ in \$(seq 120); do
    case "\$(systemctl show -P ActiveState k0s-first-boot.service)" in active|failed) break ;; esac
    sleep 2
done
echo "PROBE k0s-first-boot=\$(systemctl show -P Result k0s-first-boot.service) merged=\$(test -e /usr/lib/extension-release.d/extension-release.k0s && echo yes || echo no)"
for _ in \$(seq 300); do
    case "\$(systemctl show -P ActiveState k0scontroller.service)" in active|failed) break ;; esac
    sleep 2
done
echo "PROBE k0scontroller=\$(systemctl show -P ActiveState k0scontroller.service)"
for _ in \$(seq 180); do
    k0s status >/tmp/k0s-status.txt 2>&1 && break
    sleep 2
done
sed 's/^/PROBE-LOG status: /' /tmp/k0s-status.txt
k0s_role="\$(sed -n 's/^Role: *//p' /tmp/k0s-status.txt | head -n1)"
k0s_running_ver="\$(sed -n 's/^Version: *//p' /tmp/k0s-status.txt | head -n1)"
echo "PROBE k0s-status=role:\${k0s_role:-unknown} ver:\${k0s_running_ver:-unknown}"
# The API can answer before the worker registers or CoreDNS has a pod.
# A readiness wait alone fails immediately when the selector matches nothing.
k0s kubectl wait --for=create nodes --all --timeout=5m || exit 1
k0s kubectl wait --for=condition=Ready nodes --all --timeout=10m || exit 1
k0s kubectl -n kube-system wait --for=create pods -l k8s-app=kube-dns --timeout=5m || exit 1
k0s kubectl -n kube-system wait --for=condition=Ready pods -l k8s-app=kube-dns --timeout=10m || exit 1
echo "PROBE k0s-node=\$(k0s kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name} Ready={.status.conditions[?(@.type=="Ready")].status}{end}')"
echo "PROBE k0s-coredns=\$(k0s kubectl -n kube-system get pods -l k8s-app=kube-dns -o jsonpath='{range .items[*]}{.status.phase}/{.status.containerStatuses[0].ready} {end}')"
k0s kubectl -n kube-system get pods --no-headers | sed 's/^/PROBE-LOG pod: /'
EOF

echo "==> diskless boot of ${dir##*/} with ${name} and k0s-first-boot.service from Ignition"
log="${state}/k0s.log"
DOGFOOD_IGNITION="${state}/k0s.ign" DOGFOOD_SERVE_EXTRA="${state}/serve" \
DOGFOOD_EXTRA_PROBE="${state}/k0s.probe" DOGFOOD_CREDS="${state}/creds" \
DOGFOOD_STATE_DISK="${state}/var.raw" DOGFOOD_MEM="${DOGFOOD_MEM:-6144}" \
DOGFOOD_TIMEOUT="${DOGFOOD_TIMEOUT:-1800}" \
    bash "${here}/dogfood-diskless.sh" "${dir}" --check | tee "${log}"

rc=0
check() { grep -qE "$@" "${log}" || { echo "FAIL: no match in ${log}: ${*: -1}" >&2; rc=1; }; }
check 'PROBE k0s-first-boot=success merged=yes'
check 'PROBE k0scontroller=active'
k0s_re="${k0s_ver/-k0s./+k0s.}"; k0s_re="${k0s_re//./\\.}"; k0s_re="${k0s_re//+/\\+}"
check "PROBE k0s-status=role:controller ver:v${k0s_re}"
check 'PROBE k0s-node=[^ ]+ Ready=True'
check 'PROBE k0s-coredns=Running/true '
check 'PROBE failed=0'
[ "${rc}" = 0 ] || exit 1
echo "PASS: k0s (${k0s_ver}) merged via k0s-first-boot.service in --single mode; node Ready, CoreDNS Ready, zero failed units"
