#!/usr/bin/env bash
# Key-free BuildStream cache of hot SDK, Brew and unsigned kernel/module outputs.
#
#   CASD_CLIENT_CERT=<pem> CASD_CLIENT_KEY=<pem> kernel-cache.sh seed shared
#   CASD_CLIENT_CERT=<pem> CASD_CLIENT_KEY=<pem> kernel-cache.sh seed release|dev [lts|mainline]
#
# The kernels (default `kernel/linux-lts.bst` and opt-in FSDK mainline
# `freedesktop-sdk.bst:components/linux.bst`) are most of a cold build
# (figures: docs/skills/ci-tooling.md, "Build time and caches") and no upstream
# cache holds them: their cache keys depend on the module certificate they trust
# (`linux-module-cert.bst` / junction override) and on their server config
# (`files/kernel-lts/fdsdk-config.sh` and patches `0006`/`0007`/`0009` in
# `patches/freedesktop-sdk/`).
# `seed` stages one committed certificate as
# files/boot-keys/modules/linux-module-cert.crt, the only file the kernel's
# linux-module-cert override imports:
#  - release: files/release-keys/linux-module-cert.crt, which release builds
#    also stage, so their kernel keys match. scripts/check-release-keys.sh
#    must pass.
#  - dev: the public files/dev-keys/INSECURE-dev-module-key.crt, which
#    `just gen-dev-keys` uses for pull requests, the nightly build and local
#    builds, so they pull the kernel instead of compiling it. Only the
#    certificate is staged; its private key never enters this graph.
#
# `seed shared` warms certificate-independent SDK, userspace, Brew, and runtime
# outputs once. Release/dev then warm their kernel and modules. Ordinary builds
# reuse cached compiler parents instead of reconstructing every bootstrap ancestor.
# Each seed explicitly pushes its selected outputs and their runtime dependencies
# (`artifact push --deps run`) with an mTLS-authenticated BuildStream config;
# newly built dependencies and sources also push normally. Every build reads
# them back through the anonymous remote that the FSDK patch adds to the junction's
# project.conf (the top-level project.conf remote does not reach junction
# elements such as the kernel). `available` only proves remote metadata exists;
# `bst build` must check selected payloads before `artifact push --deps run`.
#
# The CAS is publicly readable. What `seed` pushes is key-free by
# construction: the seed job holds no signing secrets, `seed` refuses to
# build if one of the elements that stage private keys (KEY_ELEMENTS: the
# module, Secure Boot and image signing keys) is anywhere in its full graph.
# Shared outputs must not reach
# the module certificate either. Variant seeds refuse a files/boot-keys/modules/
# containing anything but the public certificate; that import may be pushed.
set -euo pipefail

# Every element that stages private key material, one per kind of key. A new
# one must be added here (tests/unit/test_key_elements.py fails when a key
# element is missing).
KEY_ELEMENTS=(
    bluefin-server/keys/module-signing-key.bst
    bluefin-server/keys/secure-boot-keys.bst
    bluefin-server/keys/image-signing-keys.bst
)
PUSH_URL=https://cache.projectbluefin.io:11002

cd "$(dirname "$0")/.."

# Output and log lines of a `just bst` command, without colours.
bst_show() {
    just bst "$@" 2>&1 | sed 's/\x1b\[[0-9;]*m//g'
}

# A BuildStream user config adding the CAS as a push remote for artifacts
# and sources, authenticated by the client certificate in $1 (a directory
# inside the checkout, which `just bst` mounts at /src).
write_config() {
    local auth="$1" kind
    for kind in artifacts source-caches; do
        cat <<EOF
${kind}:
  servers:
  - url: ${PUSH_URL}
    push: true
    connection-config:
      keepalive-time: 180
      retry-limit: 5
      retry-delay: 1000
      request-timeout: 180
    auth:
      client-cert: /src/${auth}/client.crt
      client-key: /src/${auth}/client.key
EOF
    done
}

# Stage the certificate the kernel of VARIANT trusts, and nothing else.
stage_cert() {
    local variant="$1" src modules=files/boot-keys/modules extra
    case "${variant}" in
        release) src=files/release-keys/linux-module-cert.crt ;;
        dev) src=files/dev-keys/INSECURE-dev-module-key.crt ;;
    esac
    mkdir -p "${modules}"
    install -m 0644 "${src}" "${modules}/linux-module-cert.crt"
    extra="$(find "${modules}" -mindepth 1 ! -path "${modules}/linux-module-cert.crt")"
    if [ -n "${extra}" ] || grep -q 'PRIVATE KEY' "${modules}/linux-module-cert.crt"; then
        echo "kernel-cache: ${modules} must hold only the certificate; refusing to publish:" >&2
        printf '%s\n' "${extra}" >&2
        exit 1
    fi
    if [ "${variant}" = release ]; then
        bash scripts/check-release-keys.sh
    fi
}

# The credentials directory; global, as the EXIT trap removes it after seed
# returns.
auth=""

seed() {
    local variant="$1" kernel="${2:-all}" graph states
    local -a elements
    : "${CASD_CLIENT_CERT:?kernel-cache: CASD_CLIENT_CERT is not set}"
    : "${CASD_CLIENT_KEY:?kernel-cache: CASD_CLIENT_KEY is not set}"
    if [ "${variant}" = shared ]; then
        elements=(
            base/base-stack.bst
            freedesktop-sdk.bst:components/go.bst
            freedesktop-sdk.bst:bootstrap/build/gcc-stage2.bst
            freedesktop-sdk.bst:components/ruby.bst
            freedesktop-sdk.bst:components/_private/systemd-base.bst
            freedesktop-sdk.bst:components/systemd.bst
            freedesktop-sdk.bst:components/dbus.bst
            freedesktop-sdk.bst:components/dbus-broker.bst
            freedesktop-sdk.bst:components/openssh-systemd.bst
            freedesktop-sdk.bst:components/cryptsetup.bst
            freedesktop-sdk.bst:components/lvm2.bst
            freedesktop-sdk.bst:components/tpm2-tss.bst
            freedesktop-sdk.bst:components/open-iscsi.bst
            freedesktop-sdk.bst:components/sudo.bst
            freedesktop-sdk.bst:components/xfsprogs.bst
            freedesktop-sdk.bst:components/e2fsprogs.bst
            freedesktop-sdk.bst:components/dosfstools.bst
            freedesktop-sdk.bst:components/erofs-utils.bst
            freedesktop-sdk.bst:components/fakecap.bst
            freedesktop-sdk.bst:components/gnupg.bst
            freedesktop-sdk.bst:components/jq.bst
            freedesktop-sdk.bst:components/git.bst
            freedesktop-sdk.bst:components/util-linux-full.bst
            freedesktop-sdk.bst:components/iproute2.bst
            freedesktop-sdk.bst:components/curl.bst
            freedesktop-sdk.bst:components/libarchive.bst
            freedesktop-sdk.bst:components/mtools.bst
            bluefin-server/nfs-utils.bst
            bluefin-server/rpcbind.bst
            bluefin-server/iana-etc.bst
            bluefin-server/os-host.bst
            ignition/gptfdisk.bst
            ignition/ignition.bst
            homelab/bluefin-cluster.bst
            homebrew/seed.bst
            runtimes/podman-runtime.bst
            runtimes/docker-bin.bst
            runtimes/nspawn-org-bin.bst
            runtimes/tailscale-bin.bst
            runtimes/netbird-bin.bst
            kubeadm/kubeadm-bin.bst
            k0s/k0s-bin.bst
            nvidia/nvidia-container-toolkit.bst
            oci/k0s-sysext.bst
            oci/nvidia-container-toolkit-sysext.bst
        )
        if [[ " ${BST_FLAGS:-} " != *" -o arch aarch64 "* ]] && [[ " ${BST_FLAGS:-} " != *" --option arch aarch64 "* ]]; then
            elements+=(
                bluefin-server/initrd/initrd-microcode.bst
                amd/libdrm-amdgpu.bst
                amd/amd-smi.bst
                amd/amd-ctk.bst
                amd/amdgpu-top.bst
            )
        fi
    else
        local -a lts_elements=(
            kernel/linux-lts.bst
            zfs/openzfs.bst
            drbd/drbd.bst
            nvidia/nvidia-open-595.bst
            nvidia/nvidia-open-620.bst
        )
        local -a mainline_elements=(
            freedesktop-sdk.bst:components/linux.bst
        )
        case "${kernel}" in
            lts) elements=("${lts_elements[@]}") ;;
            mainline) elements=("${mainline_elements[@]}") ;;
            all) elements=("${lts_elements[@]}" "${mainline_elements[@]}") ;;
        esac
        stage_cert "${variant}"
    fi
    # Read the whole graph before matching: `bst show | grep -q` under
    # pipefail turns a match into SIGPIPE when grep exits before bst finishes
    # writing, and a failed `bst show` would look like a graph without the keys.
    graph="$(bst_show show --deps all --format "'%{name}'" "${elements[@]}")" \
        || { echo "kernel-cache: cannot list the graph of ${elements[*]}; refusing to publish" >&2; exit 1; }
    for key_element in "${KEY_ELEMENTS[@]}"; do
        if grep -qxF "${key_element}" <<< "${graph}"; then
            echo "kernel-cache: ${key_element} is in the graph of ${elements[*]}; refusing to publish" >&2
            exit 1
        fi
    done
    if [ "${variant}" = shared ] && grep -qxF bluefin-server/keys/linux-module-cert.bst <<< "${graph}"; then
        echo "kernel-cache: shared outputs depend on the variant certificate; refusing to publish" >&2
        exit 1
    fi
    auth="$(umask 077 && mktemp -d .casd.XXXXXX)"
    trap 'rm -rf "${auth}"' EXIT
    (
        umask 077
        printf '%s\n' "${CASD_CLIENT_CERT}" > "${auth}/client.crt"
        printf '%s\n' "${CASD_CLIENT_KEY}" > "${auth}/client.key"
    )
    write_config "${auth}" > "${auth}/buildstream.conf"
    export BST_FLAGS="${BST_FLAGS:-} --config /src/${auth}/buildstream.conf"
    # BuildStream only warns about a remote it cannot reach (a rejected client
    # certificate included) and would build without pushing anything.
    states="$(bst_show artifact show --deps none "${elements[@]}")"
    if grep -qF "Failed to initialize remote ${PUSH_URL}" <<< "${states}"; then
        grep -F "Failed to initialize remote ${PUSH_URL}" <<< "${states}" >&2
        echo "kernel-cache: cannot reach ${PUSH_URL}; refusing to build without pushing" >&2
        exit 1
    fi
    # Push cached upstream outputs and their runtime dependencies too, without
    # demanding missing build-only bootstrap ancestors.
    just bst build "${elements[@]}"
    just bst artifact push --deps run "${elements[@]}"
    echo "kernel-cache: ${variant}: pushed ${elements[*]} to ${PUSH_URL}"
}

usage() { echo "usage: $0 seed shared | seed release|dev [lts|mainline]" >&2; exit 2; }

case "$#:${1:-}:${2:-}:${3:-}" in
    2:seed:shared:) seed shared ;;
    2:seed:release:|2:seed:dev:) seed "$2" all ;;
    3:seed:release:lts|3:seed:release:mainline|3:seed:dev:lts|3:seed:dev:mainline) seed "$2" "$3" ;;
    *) usage ;;
esac
