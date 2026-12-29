kind: manual
description: |
  Produce the opt-in Intel GPU and NPU systemd-sysext (x86_64).

  Output: intel-gpu_<image-version>.raw.zst and SHA256SUMS. The xe and
  intel_vpu modules only load on the kernel they were built against, so the
  sysext is locked to one image: its extension-release file is
  extension-release.intel-gpu_<image-version> (matching the installed file
  name) with ID=bluefin-server and VERSION_ID=<image-version>. Several
  versions can sit side by side in /var/lib/extensions; systemd-sysext
  merges only the one matching the booted image, so an A/B rollback keeps
  Intel GPU/NPU support.

  Contents: signed xe.ko.zst and intel_vpu.ko.zst under
  /usr/lib/modules/<kver>/extra/intel-gpu/, and i915, xe, and intel/vpu
  firmware from linux-firmware.bst. No modules.* index:
  intel-gpu-load.service loads them through the base image's
  /usr/libexec/bluefin-sysext-modules.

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
- filename: bluefin-server/kernel-modules.bst
  config:
    location: /kernel-modules
- filename: intel/intel-gpu-modules-signed.bst
  config:
    location: /intel-modules

sources:
- kind: local
  path: files/intel-gpu/sysext
  directory: sysext-src

variables:
  strip-binaries: ""
  sysext-name: "intel-gpu"
  sysext-image: "intel-gpu_%{image-version}"
  sysext-release: "intel-gpu_%{image-version}"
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
    intel_kver="$(ls "/intel-modules${moddir}")"
    if [ "${intel_kver}" != "${kver}" ]; then
      echo "ERROR: Intel GPU modules were built for '${intel_kver}', the image kernel is '${kver}'" >&2
      exit 1
    fi

    # Only the modules, in a directory of their own; the base image's
    # bluefin-sysext-modules indexes them at runtime. A modules.* index here
    # would hide the base image's and every other module sysext's.
    mkdir -p "sysext${moddir}/${kver}/extra"
    cp -a "/intel-modules${moddir}/${kver}/extra/intel-gpu" "sysext${moddir}/${kver}/extra/"
    if [ -n "$(find "sysext${moddir}" -name 'modules.*' -print -quit)" ]; then
      echo "ERROR: the sysext would ship a modules.* index" >&2
      exit 1
    fi

  - |
    set -euo pipefail
    fwdir="sysext%{indep-libdir}/firmware"
    mkdir -p "${fwdir}/intel"
    cp -a /linux-firmware%{indep-libdir}/firmware/i915 "${fwdir}/"
    cp -a /linux-firmware%{indep-libdir}/firmware/xe "${fwdir}/"
    cp -a /linux-firmware%{indep-libdir}/firmware/intel/vpu "${fwdir}/intel/"
    if [ -n "$(find "${fwdir}" -xtype l -print -quit)" ]; then
      echo "ERROR: dangling firmware symlink in ${fwdir}" >&2
      exit 1
    fi

  - |
    set -euo pipefail
    unitdir="sysext%{indep-libdir}/systemd/system"
    install -D -m 0644 sysext-src/intel-gpu-load.service "${unitdir}/intel-gpu-load.service"
    install -D -m 0644 sysext-src/50-intel-gpu.preset \
      "sysext%{indep-libdir}/systemd/system-preset/50-intel-gpu.preset"
    mkdir -p "${unitdir}/multi-user.target.wants"
    ln -s ../intel-gpu-load.service "${unitdir}/multi-user.target.wants/intel-gpu-load.service"

  - "%{sysext-pack}"
