kind: manual
description: |
  Uncompressed early-initrd cpio archive with AMD and Intel x86_64 CPU
  microcode updates, embedded into the signed UKIs via `ukify --microcode=`
  (.ucode PE section). Linux requires early microcode before the initramfs is
  unpacked, so it cannot be delivered via a late systemd-sysext.

  AMD blobs come from freedesktop-sdk.bst:components/linux-firmware.bst; Intel
  blobs come from the pinned upstream Intel-Linux-Processor-Microcode-Data-Files
  release (include/microcode.yml). On aarch64 this element is a clean no-op.

(@):
- include/arch.yml
- include/microcode.yml

variables:
  strip-binaries: ''

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/cpio.bst
- freedesktop-sdk.bst:components/findutils.bst

(?):
- arch == "x86_64":
    build-depends:
      (>):
      - filename: freedesktop-sdk.bst:components/linux-firmware.bst
        config:
          location: /linux-firmware
    sources:
    - kind: tar
      url: github:intel/Intel-Linux-Processor-Microcode-Data-Files/archive/refs/tags/microcode-%{intel-ucode-version}.tar.gz
      ref: '%{intel-ucode-sha256}'

config:
  install-commands:
  - |
    set -eu
    case "%{arch}" in
      x86_64)
        mkdir -p work/kernel/x86/microcode "%{install-root}"

        amd_list="$(find -L /linux-firmware/usr/lib/firmware/amd-ucode -maxdepth 1 -type f -name 'microcode_amd*.bin' | LC_ALL=C sort)"
        if [ -z "${amd_list}" ]; then
          echo "ERROR: no AMD microcode blobs found in /linux-firmware/usr/lib/firmware/amd-ucode" >&2
          exit 1
        fi
        : > work/kernel/x86/microcode/AuthenticAMD.bin
        for f in ${amd_list}; do
          cat "${f}" >> work/kernel/x86/microcode/AuthenticAMD.bin
        done
        [ -s work/kernel/x86/microcode/AuthenticAMD.bin ]

        intel_list="$(find intel-ucode -maxdepth 1 -type f -name '[0-9a-f][0-9a-f]-[0-9a-f][0-9a-f]-[0-9a-f][0-9a-f]' | LC_ALL=C sort)"
        if [ -z "${intel_list}" ]; then
          echo "ERROR: no Intel microcode blobs found in intel-ucode/" >&2
          exit 1
        fi
        : > work/kernel/x86/microcode/GenuineIntel.bin
        for f in ${intel_list}; do
          cat "${f}" >> work/kernel/x86/microcode/GenuineIntel.bin
        done
        [ -s work/kernel/x86/microcode/GenuineIntel.bin ]

        find work -mindepth 1 -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +
        (cd work && find . -mindepth 1 -printf '%P\n' | LC_ALL=C sort | cpio -o -H newc --reproducible --quiet > "%{install-root}/ucode.cpio")

        contents="$(cpio -it --quiet < "%{install-root}/ucode.cpio")"
        nl="$(printf '\nx')"; nl="${nl%x}"
        for req in kernel/x86/microcode/AuthenticAMD.bin kernel/x86/microcode/GenuineIntel.bin; do
          case "${nl}${contents}${nl}" in
            *"${nl}${req}${nl}"*) ;;
            *) echo "ERROR: ucode.cpio missing ${req}" >&2; exit 1 ;;
          esac
        done
        ls -lh "%{install-root}/ucode.cpio"
        ;;
      *)
        mkdir -p "%{install-root}"
        ;;
    esac
