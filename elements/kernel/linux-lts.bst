kind: manual
description: |
  Linux 7.3 LTS kernel (upstream linux-7.3.y, supported through October 2028),
  built with the freedesktop-sdk toolchain and a snapshot of FSDK 26.08's 7.3
  configuration (files/kernel-lts/) with Bluefin Server's networking, watchdog,
  no-firmware, zstd vmlinuz, and LOCALVERSION="-lts" settings folded in.

  Trusts our public module signing certificate (bluefin-server/keys/linux-module-cert.bst)
  so lockdown accepts modules signed by bluefin-server/kernel-modules.bst,
  zfs/openzfs-signed.bst, and nvidia/nvidia-open-595-signed.bst.

(@):
- include/arch.yml
- include/linux-lts.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/bison.bst
- freedesktop-sdk.bst:components/cpio.bst
- freedesktop-sdk.bst:components/flex.bst
- freedesktop-sdk.bst:components/bc.bst
- freedesktop-sdk.bst:components/gzip.bst
- freedesktop-sdk.bst:components/pahole.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/rsync.bst
- freedesktop-sdk.bst:components/rust.bst
- freedesktop-sdk.bst:components/rust-bindgen.bst
- freedesktop-sdk.bst:components/rust-src.bst
- freedesktop-sdk.bst:components/util-linux.bst
- freedesktop-sdk.bst:components/zstd.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/kmod.bst
- filename: bluefin-server/keys/linux-module-cert.bst
  strict: True

environment:
  ARCH: '%{kernel_arch}'
  # compile.h embeds a timestamp and user/host; keep them fixed for reproducibility.
  KBUILD_BUILD_TIMESTAMP: 'Thu Nov 10 15:00:00 UTC 2011'
  KBUILD_BUILD_USER: 'tomjon'
  KBUILD_BUILD_HOST: 'buildstream'
  MAXJOBS: '%{max-jobs}'

environment-nocache:
- MAXJOBS

variables:
  kernel_arch: '%{arch}'
  src-arch: '%{kernel_arch}'
  strip-binaries: ''
  optimize-debug: False
  (?):
  - arch == 'x86_64':
      src-arch: x86
  - arch == 'aarch64':
      kernel_arch: arm64

sources:
- kind: tar
  url: kernel_pub:linux/kernel/v7.x/linux-%{linux-lts-version}.tar.xz
  ref: '%{linux-lts-sha256}'
- kind: local
  path: files/kernel-lts

config:
  configure-commands:
  - |
    set -eu
    make defconfig
  - |
    set -eu
    . ./config-utils.sh
    rm -f expected-configs
    . ./fdsdk-config.sh "%{arch}"
  - |
    set -eu
    make -j1 olddefconfig
  - |
    set -eu
    . ./config-utils.sh
    missing_configs=0
    for config in $(cat expected-configs); do
      if ! has "${config}"; then
        echo "Missing ${config}" >&2
        missing_configs=1
      fi
    done
    case "%{arch}" in
      x86_64|aarch64)
        [ "${missing_configs}" = 0 ]
        ;;
    esac

  build-commands:
  - make -j%{max-jobs}

  install-commands:
  - |
    set -eu
    release="$(make -s kernelrelease)"
    image_name="$(make -s image_name)"
    install -Dm644 "${image_name}" "%{install-root}%{indep-libdir}/modules/${release}/vmlinuz"
    install -Dm644 vmlinux "%{install-root}%{indep-libdir}/modules/${release}/vmlinux"
    install -Dm644 System.map "%{install-root}%{indep-libdir}/modules/${release}/System.map"
    install -Dm644 .config "%{install-root}%{indep-libdir}/modules/${release}/config"
    ZSTD_CLEVEL=19 make -j1 INSTALL_MOD_PATH="%{install-root}%{prefix}" INSTALL_MOD_STRIP=1 modules_install

  - |
    set -eu
    release="$(make -s kernelrelease)"
    targetdir="%{install-root}%{prefix}/src/linux-${release}"
    rm "%{install-root}%{indep-libdir}/modules/${release}/build"
    to_copy=(
      Makefile
      Module.symvers
      .config
      "arch/%{src-arch}/include"
      "arch/%{src-arch}/Makefile"
      scripts
      include
    )
    if [ "$(scripts/config -s OBJTOOL)" = y ]; then
      to_copy+=(tools/objtool/objtool)
    fi
    for file in "${to_copy[@]}"; do
      targetfile="${targetdir}/${file}"
      dir="$(dirname "${targetfile}")"
      [ -d "${dir}" ] || install -d "${dir}"
      cp -aT "${file}" "${targetfile}"
    done
    ln -sr "${targetdir}" "%{install-root}%{indep-libdir}/modules/${release}/build"

  (?):
  - arch == 'aarch64':
      install-commands:
        (>):
        - |
          set -eu
          release="$(make -s kernelrelease)"
          make -j1 INSTALL_DTBS_PATH="%{install-root}%{indep-libdir}/modules/${release}/dtbs" dtbs_install

public:
  bst:
    split-rules:
      devel:
        (>):
        - '%{indep-libdir}/modules/*/System.map'
      debug:
        (>):
        - '%{indep-libdir}/modules/*/vmlinux'
    overlap-whitelist:
    - '%{project_licensedir}'
    - '%{project_licensedir}/**'
