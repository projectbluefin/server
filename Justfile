# List available commands
[group('info')]
default:
    @just --list

# Tooling for `just check-image` (erofs-utils, binutils, cpio, zstd, python3) -- pinned by digest.
export check_image_base := env("CHECK_IMAGE_BASE", "registry.fedoraproject.org/fedora:44@sha256:b8670ec4ae7a81d1494fc7e40e1aa8a4fc6b26646441ec48a162857456b90d86")
# oras for `just publish-oci` -- pinned by digest; sync-pins.py moves it with CI's setup-oras pins.
export oras_image := env("ORAS_IMAGE", "ghcr.io/oras-project/oras:v1.3.6@sha256:9cfb578be975b762fd898b9d004243d8003aeb807a3e15b2ed212cdd1326c9eb")
# Same bst2 container image FSDK/dakota CI uses. Its tag names the
# freedesktop-sdk-docker-images commit it was built from; it is a mutable tag,
# not a digest pin.
export bst2_image := env("BST2_IMAGE", "registry.gitlab.com/freedesktop-sdk/infrastructure/freedesktop-sdk-docker-images/bst2:14262ba9ef1ede5e7bbce88ddb16bddb4d9c8979")
# bats for `just test-unit` when none is installed -- pinned by digest.
export bats_image := env("BATS_IMAGE", "docker.io/bats/bats:1.14.0@sha256:5322b877351fda0cc435de8c6116de7d0a2ec79d7c680132a0ef329a633bc66f")
# butane (built from the Ignition tree) for `just homelab-templates` -- pinned by digest.
export butane_image := env("BUTANE_IMAGE", "quay.io/coreos/butane:v2.28.0@sha256:143e7efd568e46e6f2bcb6f4250d01b0b49227232cc21a7150f8d39e577b9ea5")

# Prefix for podman calls: empty when rootless podman works, "sudo" otherwise.
sudo_cmd := if `podman info >/dev/null 2>&1 && echo 1 || echo 0` == "1" { "" } else { "sudo" }

# FSDK point release of the pinned junction ref, e.g. "26.08.0".
# check-release-version.py is its one parser.
export fsdk_version := `python3 .github/scripts/check-release-version.py --print-fsdk`
# Exact junction commit ref (full ref: value), for provenance.
export fsdk_ref := `grep -E '^\s*ref:' elements/freedesktop-sdk.bst | head -1 | sed -E 's/^\s*ref:\s*//'`

# -- BuildStream wrapper ------------------------------------------------------
# Runs any bst command inside the bst2 container via podman.
# Baseline x86_64 (no x86_64_v3) so the base image runs on the widest CPU set.
[group('dev')]
bst *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail
    export CONTAINERS_CONF="${CONTAINERS_CONF:-/dev/null}"
    export CONTAINERS_CONF_OVERRIDE="${CONTAINERS_CONF_OVERRIDE:-/dev/null}"
    mkdir -p "${HOME}/.cache/buildstream"
    # On systemd-resolved hosts /etc/resolv.conf may name a stub or VPN
    # resolver that only the host's NSS path can use; hand the container the
    # real upstream list instead.
    resolv_args=()
    if [ -s /run/systemd/resolve/resolv.conf ]; then
        resolv_args=(-v /run/systemd/resolve/resolv.conf:/etc/resolv.conf:ro)
    fi
    # Fail fast with a clear message when the bst2 tag was never published (a
    # failed upstream build leaves it 'manifest unknown') instead of letting
    # podman fail deep inside a build. Skip the pull when the image is already
    # cached locally.
    if ! {{sudo_cmd}} podman image exists "${bst2_image}" >/dev/null 2>&1; then
        if ! pull_err=$({{sudo_cmd}} podman pull --quiet "${bst2_image}" 2>&1); then
            echo "ERROR: could not pull bst2 image '${bst2_image}'." >&2
            printf '%s\n' "$pull_err" | sed 's/^/    /' >&2 || true
            echo "    The tag was likely never published by the FSDK build pipeline" >&2
            echo "    (a failed upstream build leaves it 'manifest unknown')." >&2
            echo "    Wait for the tag to be published, or set BST2_IMAGE to a known-good tag." >&2
            exit 1
        fi
    fi
    # shellcheck disable=SC2086
    {{sudo_cmd}} podman run --rm \
        --privileged \
        --device /dev/fuse \
        --network=host \
        "${resolv_args[@]}" \
        -v "{{justfile_directory()}}:/src:rw" \
        -v "${HOME}/.cache/buildstream:/root/.cache/buildstream:rw" \
        -w /src \
        "{{bst2_image}}" \
        bash -c 'bst --colors "$@"' -- --no-interactive --error-lines 500 ${BST_FLAGS:-} {{ARGS}}

# Print the FSDK-derived point release used for asset versioning.
[group('info')]
version:
    @echo "{{fsdk_version}}"

# Print the tag set derived from the FSDK release: latest, minor line, point release.
[group('info')]
tags:
    #!/usr/bin/env bash
    set -euo pipefail
    V="{{fsdk_version}}"
    MINOR="$(echo "$V" | cut -d. -f1,2)"
    printf '%s\n%s\n%s\n' latest "$MINOR" "$V"

# ── Validate ──
# Version-invariant checks + resolve every shipped element graph.
[group('dev')]
validate: gen-dev-keys
    python3 .github/scripts/check-release-version.py
    python3 .github/scripts/check-k0s-version.py
    python3 .github/scripts/check-renovate-series.py
    just bst show --deps all oci/bluefin-server-image.bst oci/k0s-sysext.bst oci/zfs-sysext.bst oci/drbd-sysext.bst oci/kubeadm-sysext.bst oci/homelab-sysext.bst oci/argo-workflows-sysext.bst oci/mcp-sysext.bst oci/kubestellar-sysext.bst oci/nvidia-open-595-sysext.bst oci/nvidia-open-620-sysext.bst oci/nvidia-container-toolkit-sysext.bst oci/amd-gpu-sysext.bst oci/firmware-server-nic-sysext.bst oci/intel-gpu-sysext.bst homebrew/seed.bst runtimes/podman-sysext.bst runtimes/docker-sysext.bst

# Run the unit test suite (pytest in parallel with coverage + bats; bats from
# a container if not installed). `pytest -m "not slow"` skips the slow tests
# (docs/skills/ci-tooling.md, "Python lint").
[group('dev')]
test-unit:
    #!/usr/bin/env bash
    set -euo pipefail
    python3 -m pytest -n auto --cov --cov-report=term-missing:skip-covered
    if command -v bats >/dev/null 2>&1; then
        if command -v parallel >/dev/null 2>&1; then
            exec bats --jobs "$(nproc)" tests/unit
        fi
        exec bats tests/unit
    fi
    echo "==> bats is not installed; running it from ${bats_image}" >&2
    exec {{sudo_cmd}} podman run --rm --security-opt label=disable -e CI \
        -v "{{justfile_directory()}}:/code:ro" -w /code "${bats_image}" tests/unit

# Lint the Python (ruff) and type-check the scripts (mypy), as the unit-tests workflow does.
[group('dev')]
lint-python:
    python3 -m ruff check
    python3 -m mypy

# ── Build ─────────────────────────────────────────────────────────────
# Build the k0s systemd-sysext image.
[group('sysext')]
build-sysext:
    just bst build oci/k0s-sysext.bst

# Export one opt-in sysext element's .raw.zst + SHA256SUMS line to dist/sysext/.
# Every export-*sysext recipe goes through here so they stay order-independent:
# dist/sysext/ is never wiped, and a re-export replaces its own SHA256SUMS line
# instead of appending a duplicate. PREFIX is the element's sysext-image name
# without the version; the artifact holds only the versioned .raw.zst release
# asset and its SHA256SUMS (include/sysext.yml).
_export-sysext-element ELEMENT PREFIX:
    #!/usr/bin/env bash
    set -euo pipefail
    scratch="dist/{{ELEMENT}}-checkout"
    rm -rf "${scratch}"
    mkdir -p dist/sysext
    just bst artifact checkout "oci/{{ELEMENT}}.bst" --directory "/src/${scratch}"
    cp "${scratch}"/{{PREFIX}}*.raw.zst dist/sysext/
    grep 'raw.zst$' "${scratch}/SHA256SUMS" > "${scratch}/new-sums"
    touch dist/sysext/SHA256SUMS
    awk 'NR == FNR { drop[$NF]; next } !($NF in drop)' "${scratch}/new-sums" dist/sysext/SHA256SUMS > "${scratch}/kept-sums"
    cat "${scratch}/kept-sums" "${scratch}/new-sums" > dist/sysext/SHA256SUMS
    rm -rf "${scratch}"
    echo "==> wrote {{PREFIX}} sysext:" && ls -lh dist/sysext/

# Export the k0s systemd-sysext image + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-sysext: build-sysext
    just _export-sysext-element k0s-sysext k0s-

# -- Diskless /usr image + signed boot chain ----------------------------------

# Generate local Secure Boot + module signing keys in files/boot-keys/.
[group('diskless')]
gen-dev-keys *ARGS:
    bash scripts/gen-dev-keys.sh {{ARGS}}

# Build the release image set: DDI, sysupdate sources, signed UKIs, netboot ESP.
[group('diskless')]
build-image: gen-dev-keys
    just bst build oci/bluefin-server-image.bst

# Export the release image set (default: dist/diskless/).
[group('diskless')]
export-image OUT="dist/diskless": build-image
    rm -rf {{OUT}}
    just bst artifact checkout oci/bluefin-server-image.bst --directory /src/{{OUT}}
    @echo "==> wrote image artifacts:" && ls -lh {{OUT}}/

# Export the minimal update-test image set (CI 1.<run>.1 / 1.<run>.2 only).
[group('diskless')]
export-update-test OUT: gen-dev-keys
    just bst build oci/bluefin-server-update-test.bst
    rm -rf {{OUT}}
    just bst artifact checkout oci/bluefin-server-update-test.bst --directory /src/{{OUT}}
    @echo "==> wrote update-test artifacts:" && ls -lh {{OUT}}/

# Check an exported image set for broken library and program references
# (.github/scripts/check-image.py); BASELINE is an older *.usr.raw to diff.
[group('diskless')]
check-image DIR="dist/diskless" BASELINE="":
    #!/usr/bin/env bash
    set -euo pipefail
    args=(/src/{{DIR}})
    [ -n "{{BASELINE}}" ] && args+=(--baseline-usr "/src/{{BASELINE}}")
    {{sudo_cmd}} podman run --rm --security-opt label=disable -v "{{justfile_directory()}}:/src:ro" -w /src \
        {{check_image_base}} sh -c 'dnf -yq install erofs-utils binutils cpio zstd python3 >/dev/null && python3 .github/scripts/check-image.py "$@"' -- "${args[@]}"

# Set the image version in include/image.yml; it must increase under
# strverscmp() (CI uses YY.MM.<run number>).
[group('diskless')]
set-version VERSION:
    #!/usr/bin/env bash
    set -euo pipefail
    [[ "{{VERSION}}" =~ ^[0-9][0-9A-Za-z.]{0,16}$ ]] || { echo "invalid version (digits/letters/dots, at most 17 chars): {{VERSION}}" >&2; exit 1; }
    sed -i 's/^  image-version: .*/  image-version: "{{VERSION}}"/' include/image.yml
    grep image-version include/image.yml

# Install diskless -> disk, then (with NEXT) sysupdate A->B and reboot, and (with
# BROKEN) break that update and prove the boot-counted rollback, all in QEMU.
# DOGFOOD_SYSEXT=nvidia follows the NVIDIA driver and toolkit sysexts instead of ZFS,
# DOGFOOD_SYSEXT=zfs,nvidia follows both.
[group('diskless')]
dogfood-install NEXT="" BROKEN="":
    bash scripts/dogfood-install.sh dist/diskless {{NEXT}} {{BROKEN}}

# Boot the offline USB installer, install unattended to a blank disk, boot it, and
# (with NEXT) prove its updates: failed checks on the banner, sysupdate to NEXT, boot
# it (QEMU). NEXT=release checks against the image's own source (GitHub Releases).
# DOGFOOD_TARGET=foreign-gpt|ext4|xfs|prior-install installs onto a disk that is
# not empty (prior-install: install, then again over that install; no NEXT).
[group('diskless')]
dogfood-installer NEXT="":
    bash scripts/dogfood-installer.sh dist/diskless {{NEXT}}

# REF=ghcr.io/<owner>/bluefin-server or <registry-host>:30500/bluefin-server
# (PLAIN_HTTP=1); log in with podman login first. One layer per file; latest
# never moves back. Runs the release job's scripts/publish-release.sh verify
# and oci: DIR must verify against its own sysupdate-keys/ and hold nothing
# SHA256SUMS does not list (move dogfood logs out first), and the pushed
# manifest is checked against DIR. oras comes from oras_image unless on PATH.
# Publish an image set as an ORAS OCI artifact tagged <version> and latest.
[group('diskless')]
publish-oci REF DIR="dist/diskless" PLAIN_HTTP="0":
    #!/usr/bin/env bash
    set -euo pipefail
    uki="$(cd "{{DIR}}" && ls bluefin-server-netboot_*.efi)"
    ver="${uki#bluefin-server-netboot_}"; ver="${ver%.efi}"
    extra=()
    [ "{{PLAIN_HTTP}}" = 1 ] && extra+=(--plain-http)
    bash scripts/publish-release.sh verify "{{DIR}}" "${ver}" "{{DIR}}/sysupdate-keys/import-pubring.pgp"
    if ! command -v oras >/dev/null; then
        shim="$(mktemp -d)"
        trap 'rm -rf "${shim}"' EXIT
        auth="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/containers/auth.json"
        mounts=""
        [ -f "${auth}" ] && mounts="-v $(printf %q "${auth}"):/auth/config.json:ro -e DOCKER_CONFIG=/auth"
        printf '#!/bin/sh\nexec podman run --rm --network=host --security-opt label=disable %s -v "$PWD:$PWD:ro" -w "$PWD" %q "$@"\n' \
            "${mounts}" "{{oras_image}}" > "${shim}/oras"
        chmod +x "${shim}/oras"
        PATH="${shim}:${PATH}"
    fi
    bash scripts/publish-release.sh oci "{{DIR}}" "${ver}" "{{REF}}" "${extra[@]}"

# Boot dist/diskless/ in QEMU with Secure Boot, pulling /usr over HTTP.
[group('diskless')]
dogfood:
    bash scripts/dogfood-diskless.sh dist/diskless

# Headless dogfood boot; passes when the in-guest probe reports no failed units.
[group('diskless')]
dogfood-check:
    bash scripts/dogfood-diskless.sh dist/diskless --check

# QEMU: two diskless appliances on one L2 segment resolve each other as
# <hostname>.local over mDNS (a default bluefin-<machine-id> and a provisioned name).
[group('diskless')]
dogfood-mdns:
    bash scripts/dogfood-mdns.sh dist/diskless

# Build the OpenZFS systemd-sysext (locked to one image version).
[group('sysext')]
build-zfs-sysext: gen-dev-keys
    just bst build oci/zfs-sysext.bst

# Export the OpenZFS sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-zfs-sysext: build-zfs-sysext
    just _export-sysext-element zfs-sysext zfs_

# Build the homelab sysext (component manifests + bluefin-homelab-apply) and
# its add-on sysexts (Argo Workflows, MCP server, KubeStellar).
[group('sysext')]
build-homelab-sysext:
    just bst build oci/homelab-sysext.bst oci/argo-workflows-sysext.bst oci/mcp-sysext.bst oci/kubestellar-sysext.bst

# Export the homelab sysext and its add-ons + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-homelab-sysext: build-homelab-sysext
    just _export-sysext-element homelab-sysext homelab_
    just _export-sysext-element argo-workflows-sysext argo-workflows_
    just _export-sysext-element mcp-sysext mcp_
    just _export-sysext-element kubestellar-sysext kubestellar_

# Re-render files/homelab/manifests/ and files/homelab/addons/ from the pins in the render script (network, podman).
[group('sysext')]
render-homelab-manifests:
    python3 scripts/render-homelab-manifests.py

# Compile the homelab Butane templates (files/homelab/templates/*.bu) to the
# Ignition .ign next to each; CHECK=1 only fails if a committed .ign differs.
[group('sysext')]
homelab-templates CHECK="":
    #!/usr/bin/env bash
    set -euo pipefail
    rc=0
    for bu in files/homelab/templates/*.bu; do
        ign="${bu%.bu}.ign"
        out="$({{sudo_cmd}} podman run --rm -i --network=none "${butane_image}" --strict --pretty < "${bu}")"
        if [ -n "{{CHECK}}" ]; then
            [ "${out}" = "$(cat "${ign}")" ] || { echo "ERROR: ${ign} is not the compiled ${bu}; run just homelab-templates" >&2; rc=1; }
        else
            printf '%s\n' "${out}" > "${ign}"
            echo "==> ${ign}"
        fi
    done
    exit "${rc}"

# Build an NVIDIA driver sysext (open kernel modules; locked to one image version).
[group('sysext')]
build-nvidia-sysext FLAVOUR="nvidia-open-620": gen-dev-keys
    just bst build oci/{{FLAVOUR}}-sysext.bst

# Export an NVIDIA driver sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-nvidia-sysext FLAVOUR="nvidia-open-620": (build-nvidia-sysext FLAVOUR)
    just _export-sysext-element {{FLAVOUR}}-sysext {{FLAVOUR}}_

# Install dist/diskless/ in QEMU, merge its NVIDIA sysext and probe it (no GPU).
[group('sysext')]
dogfood-nvidia FLAVOUR="nvidia-open-620":
    bash scripts/dogfood-nvidia.sh dist/diskless "dist/diskless/{{FLAVOUR}}_$(sed -n 's/^  image-version: "\(.*\)"$/\1/p' include/image.yml).raw.zst"

# Boot dist/diskless/ in QEMU as a single-node kubeadm control plane (needs helm
# and guest internet for the control-plane and Cilium images).
[group('sysext')]
dogfood-kubeadm:
    bash scripts/dogfood-kubeadm.sh dist/diskless

# Boot dist/diskless/ in QEMU as a single-node k0s controller+worker (needs
# guest internet for k0s's control-plane and CoreDNS images).
[group('sysext')]
dogfood-k0s:
    bash scripts/dogfood-k0s.sh dist/diskless

# Install dist/diskless/ in QEMU and verify the Homebrew seed plus the podman,
# docker, nspawn-org, tailscale and netbird sysexts offline.
[group('sysext')]
dogfood-sysexts:
    bash scripts/dogfood-sysexts.sh dist/diskless

# Boot dist/diskless/ in QEMU as a two-node homelab (control plane + a node that
# joins with the passphrase over mDNS) plus a wrong-passphrase node (guest internet).
[group('sysext')]
dogfood-homelab-cluster:
    bash scripts/dogfood-homelab-cluster.sh dist/diskless

# QEMU: a diskless control plane and node from the homelab templates as
# published (needs guest internet).
[group('sysext')]
dogfood-homelab-templates:
    bash scripts/dogfood-homelab-templates.sh dist/diskless

# QEMU: offline installs of a control plane and a node from the USB
# installer's Homelab entries, then the cluster (needs guest internet).
[group('sysext')]
dogfood-homelab-installer:
    bash scripts/dogfood-homelab-installer.sh dist/diskless

# Build the NVIDIA Container Toolkit (CDI) systemd-sysext (own version axis).
[group('sysext')]
build-nvidia-container-toolkit-sysext:
    just bst build oci/nvidia-container-toolkit-sysext.bst

# Export the NVIDIA Container Toolkit sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-nvidia-container-toolkit-sysext: build-nvidia-container-toolkit-sysext
    just _export-sysext-element nvidia-container-toolkit-sysext nvidia-container-toolkit-

# Build the Tailscale systemd-sysext (locked to one image version).
[group('sysext')]
build-tailscale-sysext:
    just bst build oci/tailscale-sysext.bst

# Export the Tailscale sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-tailscale-sysext: build-tailscale-sysext
    just _export-sysext-element tailscale-sysext tailscale_

# Build the NetBird systemd-sysext (locked to one image version).
[group('sysext')]
build-netbird-sysext:
    just bst build oci/netbird-sysext.bst

# Export the NetBird sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-netbird-sysext: build-netbird-sysext
    just _export-sysext-element netbird-sysext netbird_

# Install dist/diskless/ in QEMU and verify the amd-gpu, intel-gpu,
# firmware-server-nic, and drbd sysexts offline (pass --with-nvidia to also run dogfood-nvidia).
[group('sysext')]
dogfood-hardware *ARGS:
    bash scripts/dogfood-hardware.sh dist/diskless {{ARGS}}

# Build the AMD GPU/NPU + amd-smi systemd-sysext (locked to one image version).
[group('sysext')]
build-amd-gpu-sysext: gen-dev-keys
    just bst build oci/amd-gpu-sysext.bst

# Export the AMD GPU sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-amd-gpu-sysext: build-amd-gpu-sysext
    just _export-sysext-element amd-gpu-sysext amd-gpu_

# Build the server NIC firmware systemd-sysext (locked to one image version).
[group('sysext')]
build-firmware-server-nic-sysext:
    just bst build oci/firmware-server-nic-sysext.bst

# Export the server NIC firmware sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-firmware-server-nic-sysext: build-firmware-server-nic-sysext
    just _export-sysext-element firmware-server-nic-sysext firmware-server-nic_

# Build the Intel GPU/NPU systemd-sysext (locked to one image version).
[group('sysext')]
build-intel-gpu-sysext: gen-dev-keys
    just bst build oci/intel-gpu-sysext.bst

# Export the Intel GPU sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-intel-gpu-sysext: build-intel-gpu-sysext
    just _export-sysext-element intel-gpu-sysext intel-gpu_

# Build the DRBD 9 kernel-modules systemd-sysext (locked to one image version).
[group('sysext')]
build-drbd-sysext: gen-dev-keys
    just bst build oci/drbd-sysext.bst

# Export the DRBD 9 sysext + SHA256SUMS to dist/sysext/.
[group('sysext')]
export-drbd-sysext: build-drbd-sysext
    just _export-sysext-element drbd-sysext drbd_

# Set up KubeStellar kc-agent for the user in ONE command.
[group('test')]
setup-kubestellar ORIGIN="":
    exec ./files/bin/bluefin-kubestellar start {{ if ORIGIN == "" { "" } else { "--origin " + quote(ORIGIN) } }}
