kind: manual
description: |
  Opt-in systemd-sysext with curated server NIC and AMD SEV firmware blobs
  from freedesktop-sdk's linux-firmware, plus a safe unbound-only PCI Ethernet
  rebind helper. Ships no kernel modules or modules.* indexes.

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
  path: files/firmware-server-nic/sysext
  directory: sysext-src

variables:
  strip-binaries: ""
  sysext-name: "firmware-server-nic"
  sysext-image: "firmware-server-nic_%{image-version}"
  sysext-release: "firmware-server-nic_%{image-version}"
  sysext-version: "%{image-version}"
  sysext-architecture: "%{systemd-arch}"

config:
  install-commands:
  - |
    set -euo pipefail
    fw_src="/linux-firmware%{indep-libdir}/firmware"
    fw_dst="sysext%{indep-libdir}/firmware"
    mkdir -p "${fw_dst}"

    for dir in rtl_nic intel/ice bnx2 bnx2x qed tigon cxgb4 netronome amd; do
      if [ ! -d "${fw_src}/${dir}" ]; then
        echo "ERROR: missing required firmware directory ${fw_src}/${dir}" >&2
        exit 1
      fi
      mkdir -p "${fw_dst}/$(dirname "${dir}")"
      cp -a "${fw_src}/${dir}" "${fw_dst}/${dir}"
    done

    for pattern in 'phanfw.bin*' 'myri10ge_*.dat*'; do
      matched=0
      for f in "${fw_src}"/${pattern}; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        cp -a "$f" "${fw_dst}/"
        matched=$((matched + 1))
      done
      if [ "${matched}" -eq 0 ]; then
        echo "ERROR: no firmware files matched ${fw_src}/${pattern}" >&2
        exit 1
      fi
    done

    if [ -n "$(find "${fw_dst}" -xtype l -print -quit)" ]; then
      echo "ERROR: dangling firmware symlink in ${fw_dst}" >&2
      exit 1
    fi

    mkdir -p sysext%{libexecdir} \
             sysext%{indep-libdir}/systemd/system/multi-user.target.wants \
             sysext%{indep-libdir}/systemd/system-preset

    install -m0755 sysext-src/firmware-server-nic-rebind sysext%{libexecdir}/firmware-server-nic-rebind
    install -m0644 sysext-src/firmware-server-nic-rebind.service sysext%{indep-libdir}/systemd/system/firmware-server-nic-rebind.service
    install -m0644 sysext-src/50-firmware-server-nic.preset sysext%{indep-libdir}/systemd/system-preset/50-firmware-server-nic.preset
    ln -s ../firmware-server-nic-rebind.service sysext%{indep-libdir}/systemd/system/multi-user.target.wants/firmware-server-nic-rebind.service
  - "%{sysext-pack}"
