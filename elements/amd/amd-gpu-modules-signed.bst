kind: manual
description: |
  AMD GPU (amdgpu) and XDNA2 NPU (amdxdna) kernel modules from
  kernel/linux-lts.bst, signed (sha512) with our module signing key
  (files/boot-keys/linux-module-cert.key) and zstd-compressed for the
  lockdown=integrity kernel.

  Stages only amdgpu.ko.zst and amdxdna.ko.zst under
  /usr/lib/modules/<kver>/extra/amd-gpu/ with no modules.* index.

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/sign-file.bst
- freedesktop-sdk.bst:components/zstd.bst
- kernel/linux-lts.bst
- bluefin-server/keys/module-signing-key.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    set -euo pipefail
    moddir="%{indep-libdir}/modules"
    kver="$(ls "${moddir}")"
    if [ "$(echo "${kver}" | wc -w)" -ne 1 ]; then
      echo "ERROR: expected exactly one kernel in ${moddir}, found: ${kver}" >&2
      exit 1
    fi

    dest="%{install-root}${moddir}/${kver}/extra/amd-gpu"
    install -d "${dest}"

    openssl x509 -inform PEM -outform DER \
      -in /boot-keys/modules/linux-module-cert.crt -out module-cert.der

    for entry in "amdgpu:kernel/drivers/gpu/drm/amd/amdgpu/amdgpu" "amdxdna:kernel/drivers/accel/amdxdna/amdxdna"; do
      m="${entry%%:*}"
      src="${moddir}/${kver}/${entry#*:}"
      ko="${dest}/${m}.ko"
      if [ -f "${src}.ko.zst" ]; then
        zstd -d -c "${src}.ko.zst" > "${ko}"
        chmod 0644 "${ko}"
      else
        install -m 0644 "${src}.ko" "${ko}"
      fi
      sign-file sha512 /boot-keys/linux-module-cert.key module-cert.der "${ko}"
      if [ "$(modinfo -F sig_hashalgo "${ko}")" != sha512 ]; then
        echo "ERROR: ${ko#%{install-root}} is not signed with sha512" >&2
        exit 1
      fi
      zstd -19 --rm -q "${ko}"
    done

    if [ -n "$(find "%{install-root}${moddir}" -name 'modules.*' -print -quit)" ]; then
      echo "ERROR: amd-gpu-modules-signed must not ship a modules.* index" >&2
      exit 1
    fi
