kind: manual
description: |
  Produce the opt-in amdgpu systemd-sysext (firmware + load unit for the
  in-tree amdgpu module, including Strix Halo gfx1151).

  Output: amdgpu_<image-version>.raw, its .raw.zst release asset, and
  SHA256SUMS. Installed nodes get it in lock-step with OS updates through
  the `amdgpu` sysupdate feature (`updatectl enable amdgpu`).

  Contents: /usr/lib/firmware/amdgpu/* from
  freedesktop-sdk.bst:components/linux-firmware.bst and amdgpu-load.service,
  which explicitly loads the in-tree amdgpu module (blacklisted from udev
  autoload in the base image via 50-bluefin-amdgpu.conf). Base /usr stays
  free of amdgpu firmware.

(@):
- include/arch.yml
- include/image.yml
- include/sysext.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/erofs-utils.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/zstd.bst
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
    fwdir="sysext%{indep-libdir}/firmware/amdgpu"
    mkdir -p "${fwdir}"
    cp -a "/linux-firmware%{indep-libdir}/firmware/amdgpu/." "${fwdir}/"

  - |
    set -euo pipefail
    unitdir="sysext%{indep-libdir}/systemd/system"
    install -D -m 0644 sysext-src/amdgpu-load.service "${unitdir}/amdgpu-load.service"

    # Presets are inert inside a sysext; link directly into multi-user.target.wants
    # so bluefin-sysext-activate.service starts it after the boot-time merge.
    mkdir -p "${unitdir}/multi-user.target.wants"
    ln -s ../amdgpu-load.service "${unitdir}/multi-user.target.wants/amdgpu-load.service"

  - "%{sysext-pack}"
