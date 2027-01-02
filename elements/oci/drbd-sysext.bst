kind: manual
description: |
  Produce the opt-in DRBD 9 kernel-modules systemd-sysext.

  Output: drbd_<image-version>.raw.zst and SHA256SUMS. The drbd and
  drbd_transport_tcp modules only load on the kernel they were built against,
  so the sysext is locked to one image: its extension-release file is
  extension-release.drbd_<image-version> (matching the installed file name)
  with ID=bluefin-server and VERSION_ID=<image-version>. Several versions can
  sit side by side in /var/lib/extensions; systemd-sysext merges only the one
  matching the booted image, so an A/B rollback keeps DRBD 9.

  Contents: signed drbd.ko.zst and drbd_transport_tcp.ko.zst under
  /usr/lib/modules/<kver>/extra/drbd/, and /usr/lib/modprobe.d/drbd.conf
  setting usermode_helper=disabled for LINSTOR/Piraeus. No modules.* index:
  drbd-load-module.service loads them through the base image's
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
- filename: bluefin-server/kernel-modules.bst
  config:
    location: /kernel-modules
- filename: drbd/drbd-signed.bst
  config:
    location: /drbd-modules

sources:
- kind: local
  path: files/drbd/sysext
  directory: sysext-src

variables:
  strip-binaries: ""
  sysext-name: "drbd"
  sysext-image: "drbd_%{image-version}"
  sysext-release: "drbd_%{image-version}"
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
    drbd_kver="$(ls "/drbd-modules${moddir}")"
    if [ "${drbd_kver}" != "${kver}" ]; then
      echo "ERROR: DRBD modules were built for '${drbd_kver}', the image kernel is '${kver}'" >&2
      exit 1
    fi

    # Only the modules, in a directory of their own; the base image's
    # bluefin-sysext-modules indexes them at runtime. A modules.* index here
    # would hide the base image's and every other module sysext's.
    mkdir -p "sysext${moddir}/${kver}/extra"
    cp -a "/drbd-modules${moddir}/${kver}/extra/drbd" "sysext${moddir}/${kver}/extra/"
    if [ -n "$(find "sysext${moddir}" -name 'modules.*' -print -quit)" ]; then
      echo "ERROR: the sysext would ship a modules.* index" >&2
      exit 1
    fi

  - |
    set -euo pipefail
    install -D -m 0644 sysext-src/drbd.conf \
      "sysext%{indep-libdir}/modprobe.d/drbd.conf"

    unitdir="sysext%{indep-libdir}/systemd/system"
    install -D -m 0644 sysext-src/drbd-load-module.service \
      "${unitdir}/drbd-load-module.service"
    mkdir -p "${unitdir}/multi-user.target.wants"
    ln -s ../drbd-load-module.service \
      "${unitdir}/multi-user.target.wants/drbd-load-module.service"

  - "%{sysext-pack}"
