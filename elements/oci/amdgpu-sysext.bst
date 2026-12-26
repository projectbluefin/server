kind: manual
description: |
  Produce the opt-in amdgpu systemd-sysext (kernel module + firmware for AMD
  GPUs, including Strix Halo gfx1151).

  Output: amdgpu_<image-version>.raw, its .raw.zst release asset, and
  SHA256SUMS. The module only loads on the kernel it was built against, so
  the sysext is locked to one image like ZFS and NVIDIA:
  extension-release.amdgpu_<image-version> with ID=bluefin-server and
  VERSION_ID=<image-version>. Installed nodes get it in lock-step with OS
  updates through the `amdgpu` sysupdate feature (`updatectl enable amdgpu`).

  Contents: the signed amdgpu module under
  /usr/lib/modules/<kver>/extra/amdgpu/ (no modules.* index:
  amdgpu-load.service loads it through the base image's
  /usr/libexec/bluefin-sysext-modules), /usr/lib/firmware/amdgpu/* from
  freedesktop-sdk.bst:components/linux-firmware.bst, and amdgpu-load.service.
  The base /usr stays free of amdgpu firmware.

(@):
- include/arch.yml
- include/image.yml
- include/sysext.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/erofs-utils.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/zstd.bst
- filename: bluefin-server/kernel-modules.bst
  config:
    location: /kernel-modules
- filename: amdgpu/amdgpu-signed.bst
  config:
    location: /amdgpu
- filename: freedesktop-sdk.bst:components/linux-firmware.bst
  config:
    location: /linux-firmware

sources:
- kind: local
  path: files/amdgpu/sysext
  directory: sysext-src

variables:
  strip-binaries: ""
  sysext-name: "amdgpu"
  sysext-image: "amdgpu_%{image-version}"
  sysext-release: "amdgpu_%{image-version}"
  sysext-version: "%{image-version}"
  sysext-architecture: "%{systemd-arch}"

config:
  install-commands:
  - |
    set -euo pipefail
    moddir="%{indep-libdir}/modules"

    kver="$(ls "/kernel-modules${moddir}")"
    if [ "$(echo "${kver}" | wc -w)" -ne 1 ]; then
      echo "ERROR: expected exactly one kernel in bluefin-server/kernel-modules.bst, found: ${kver}" >&2
      exit 1
    fi
    amdgpu_kver="$(ls "/amdgpu${moddir}")"
    if [ "${amdgpu_kver}" != "${kver}" ]; then
      echo "ERROR: amdgpu modules were built for '${amdgpu_kver}', the image kernel is '${kver}'" >&2
      exit 1
    fi

    mkdir -p sysext
    cp -a "/amdgpu%{prefix}" "sysext%{prefix}"

    # Only the amdgpu firmware directory from linux-firmware; keep the base
    # /usr clean and avoid shipping unrelated firmware blobs.
    fwdir="sysext%{indep-libdir}/firmware/amdgpu"
    mkdir -p "${fwdir}"
    cp -a "/linux-firmware%{indep-libdir}/firmware/amdgpu/." "${fwdir}/"

    # Only the modules under extra/amdgpu/, no modules.* index: that would
    # hide the base image's and every other module sysext's.
    if [ -n "$(find "sysext${moddir}" -name 'modules.*' -print -quit)" ]; then
      echo "ERROR: the sysext would ship a modules.* index" >&2
      exit 1
    fi
    if [ "$(find "sysext${moddir}/${kver}" -mindepth 1 -maxdepth 2 ! -path '*/extra/amdgpu' ! -path '*/extra')" ]; then
      echo "ERROR: unexpected files next to extra/amdgpu in ${moddir}/${kver}" >&2
      exit 1
    fi

  - |
    set -euo pipefail
    unitdir="sysext%{indep-libdir}/systemd/system"
    install -D -m 0644 sysext-src/amdgpu-load.service "${unitdir}/amdgpu-load.service"

    # Presets are inert inside a sysext; link directly into multi-user.target.wants
    # so bluefin-sysext-activate.service starts it after the boot-time merge.
    mkdir -p "${unitdir}/multi-user.target.wants"
    ln -s ../amdgpu-load.service "${unitdir}/multi-user.target.wants/amdgpu-load.service"

  - "%{sysext-pack}"
