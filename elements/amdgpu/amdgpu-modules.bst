kind: manual
description: |
  Out-of-tree build of the amdgpu kernel module for Bluefin Server's Linux
  7.3 LTS kernel (kernel/linux-lts.bst). Keeps DRM_AMDGPU disabled in the base
  kernel and /usr free of GPU firmware while supporting Strix Halo (gfx1151)
  and other AMD GPUs through the opt-in amdgpu sysext.

  This element installs unsigned, uncompressed module(s) under
  /usr/lib/modules/<kver>/extra/amdgpu/; amdgpu/amdgpu-signed.bst signs and
  compresses them for lockdown=integrity. No runtime `depends:`, so
  oci/amdgpu-sysext.bst stages exactly these files.

(@):
- include/arch.yml
- include/linux-lts.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/bison.bst
- freedesktop-sdk.bst:components/bc.bst
- freedesktop-sdk.bst:components/cpio.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/flex.bst
- freedesktop-sdk.bst:components/gzip.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/pahole.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/rsync.bst
- freedesktop-sdk.bst:components/util-linux.bst
- freedesktop-sdk.bst:components/zstd.bst
- filename: kernel/linux-lts.bst
  config:
    location: /kernel-lts

environment:
  ARCH: '%{kernel_arch}'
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
    set -euo pipefail
    kver="$(ls "/kernel-lts%{indep-libdir}/modules")"
    if [ "$(echo "${kver}" | wc -w)" -ne 1 ]; then
      echo "ERROR: expected exactly one kernel in kernel/linux-lts.bst, found: ${kver}" >&2
      exit 1
    fi
    cp "/kernel-lts%{indep-libdir}/modules/${kver}/config" .config
    cp "/kernel-lts%{prefix}/src/linux-${kver}/Module.symvers" Module.symvers
    # Re-enable amdgpu (and its display/compute helpers) as modules while
    # matching the running LTS kernel's config and ABI.
    scripts/config --module DRM_AMDGPU
    scripts/config --enable DRM_AMDGPU_SI
    scripts/config --enable DRM_AMDGPU_CIK
    scripts/config --enable DRM_AMDGPU_USERPTR
    scripts/config --enable DRM_AMD_DC
    scripts/config --enable DRM_AMD_DC_FP
    scripts/config --enable DRM_AMD_SECURE_DISPLAY
    scripts/config --enable HSA_AMD
    scripts/config --enable DRM_AMD_ACP
    scripts/config --module DRM_SCHED
    scripts/config --module DRM_EXEC
    scripts/config --module DRM_SUBALLOC_HELPER
    scripts/config --module DRM_BUDDY
    scripts/config --module DRM_AMDXCP
    make -j1 olddefconfig
    make -j%{max-jobs} modules_prepare

  build-commands:
  - |
    set -euo pipefail
    make -j%{max-jobs} M=drivers/gpu/drm/amd/amdgpu modules

  install-commands:
  - |
    set -euo pipefail
    kver="$(ls "/kernel-lts%{indep-libdir}/modules")"
    moddir="%{install-root}%{indep-libdir}/modules/${kver}/extra/amdgpu"
    install -d "${moddir}"
    # Install unsigned, uncompressed amdgpu.ko; amdgpu-signed.bst signs and
    # compresses it. No modules.* index is generated here.
    make -j1 M=drivers/gpu/drm/amd/amdgpu \
      INSTALL_MOD_PATH="%{install-root}%{prefix}" \
      INSTALL_MOD_DIR=extra/amdgpu \
      INSTALL_MOD_STRIP=1 DEPMOD=true modules_install
    find "%{install-root}%{indep-libdir}/modules/${kver}" -maxdepth 1 -type f -name 'modules.*' -delete
    test -f "${moddir}/amdgpu.ko"
