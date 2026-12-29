kind: manual
description: |
  Intel GPU and NPU kernel modules (xe, intel_vpu) extracted from
  kernel/linux-lts.bst, signed with our module key
  (files/boot-keys/linux-module-cert.key), and zstd-compressed so the
  lockdown=integrity kernel accepts them.

  Ships only extra/intel-gpu/{xe,intel_vpu}.ko.zst with no modules.* index
  and no runtime depends, so oci/intel-gpu-sysext.bst can stage them at a
  private location.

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
  strip-binaries: ''

config:
  install-commands:
  - |
    set -euo pipefail
    moddir="%{indep-libdir}/modules"
    kver="$(ls "${moddir}")"
    if [ "$(echo "${kver}" | wc -w)" -ne 1 ]; then
      echo "ERROR: expected exactly one kernel in kernel/linux-lts.bst, found: ${kver}" >&2
      exit 1
    fi
    dest="%{install-root}${moddir}/${kver}/extra/intel-gpu"
    install -d "${dest}"
    openssl x509 -inform PEM -outform DER \
      -in /boot-keys/modules/linux-module-cert.crt -out module-cert.der
    for entry in "xe:kernel/drivers/gpu/drm/xe/xe" "intel_vpu:kernel/drivers/accel/ivpu/intel_vpu"; do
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
      echo "ERROR: intel-gpu-modules-signed must not ship a modules.* index" >&2
      exit 1
    fi
