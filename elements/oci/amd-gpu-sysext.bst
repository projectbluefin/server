kind: manual
description: |
  Opt-in systemd-sysext for AMD GPUs and XDNA2 NPUs (including Strix Halo /
  Radeon 8060S).

  Output: amd-gpu_<image-version>.raw.zst and SHA256SUMS. The amdgpu and
  amdxdna modules only load on the kernel they were built against, so the
  sysext is locked to one image: extension-release.amd-gpu_<image-version>
  with ID=bluefin-server and VERSION_ID=<image-version>.

  Contents: signed amdgpu.ko.zst and amdxdna.ko.zst under
  /usr/lib/modules/<kver>/extra/amd-gpu/ (no modules.* index:
  amd-gpu-load.service loads them through /usr/libexec/bluefin-sysext-modules),
  amdgpu and amdnpu firmware from linux-firmware, amd-smi CLI/Python wrapper/
  libamd_smi.so* from amd/amd-smi.bst, and libdrm.so.2* + libdrm_amdgpu.so.1*
  from amd/libdrm-amdgpu.bst.

(@):
- include/arch.yml
- include/image.yml
- include/sysext.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/erofs-utils.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/zstd.bst
- filename: amd/libdrm-amdgpu.bst
  config:
    location: /libdrm
- filename: freedesktop-sdk.bst:components/linux-firmware.bst
  config:
    location: /linux-firmware
- filename: bluefin-server/kernel-modules.bst
  config:
    location: /kernel-modules
- filename: amd/amd-gpu-modules-signed.bst
  config:
    location: /amd-modules
- filename: amd/amd-smi.bst
  config:
    location: /amd-smi
- filename: amd/amd-ctk.bst
  config:
    location: /amd-ctk
- filename: amd/amdgpu-top.bst
  config:
    location: /amdgpu-top

sources:
- kind: local
  path: files/amd-gpu/sysext
  directory: sysext-src

variables:
  strip-binaries: ""
  sysext-name: "amd-gpu"
  sysext-image: "amd-gpu_%{image-version}"
  sysext-release: "amd-gpu_%{image-version}"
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
    amd_kver="$(ls "/amd-modules${moddir}")"
    if [ "${amd_kver}" != "${kver}" ]; then
      echo "ERROR: amd-gpu modules were built for '${amd_kver}', the image kernel is '${kver}'" >&2
      exit 1
    fi

    mkdir -p "sysext${moddir}/${kver}/extra"
    cp -a "/amd-modules${moddir}/${kver}/extra/amd-gpu" "sysext${moddir}/${kver}/extra/"

    if [ -n "$(find "sysext${moddir}" -name 'modules.*' -print -quit)" ]; then
      echo "ERROR: the sysext would ship a modules.* index" >&2
      exit 1
    fi

  - |
    set -euo pipefail
    fwdir="sysext%{indep-libdir}/firmware"
    install -d "${fwdir}"
    cp -a "/linux-firmware%{indep-libdir}/firmware/amdgpu" "${fwdir}/"
    cp -a "/linux-firmware%{indep-libdir}/firmware/amdnpu" "${fwdir}/"
    if [ -n "$(find "${fwdir}" -xtype l -print -quit)" ]; then
      echo "ERROR: dangling firmware symlink in ${fwdir}" >&2
      exit 1
    fi

  - |
    set -euo pipefail
    # Stage only amd-smi runtime artifacts (never cp the whole /amd-smi prefix,
    # which includes transitive runtime deps like python3, glibc, and debuginfo).
    # Keep libamd_smi.so (unversioned symlink) and libamd_smi.so.26*:
    # py-interface/amdsmi_wrapper.py loads both via ctypes.CDLL.
    install -d \
      "sysext%{bindir}" \
      "sysext%{libexecdir}" \
      "sysext%{datadir}" \
      "sysext%{libdir}"
    cp -a "/amd-smi%{bindir}/amd-smi" "sysext%{bindir}/"
    cp -a "/amd-smi%{libexecdir}/amdsmi_cli" "sysext%{libexecdir}/"
    cp -a "/amd-smi%{datadir}/amd_smi" "sysext%{datadir}/"
    rm -rf \
      "sysext%{datadir}/amd_smi/example" \
      "sysext%{datadir}/amd_smi/pyproject.toml" \
      "sysext%{datadir}/amd_smi/setup.py"
    cp -a "/amd-smi%{libdir}"/libamd_smi.so* "sysext%{libdir}/"

    # Runtime DRM libraries and PCI ID database loaded by libamd_smi.so and amdgpu_top.
    cp -a "/libdrm%{libdir}"/libdrm.so.2* "sysext%{libdir}/"
    cp -a "/libdrm%{libdir}"/libdrm_amdgpu.so.1* "sysext%{libdir}/"
    install -d "sysext%{datadir}/libdrm"
    cp -a "/libdrm%{datadir}/libdrm/amdgpu.ids" "sysext%{datadir}/libdrm/"

    # AMD Container Toolkit (CDI generator + runtime) and lean amdgpu_top telemetry.
    cp -a "/amd-ctk%{bindir}/amd-ctk" "sysext%{bindir}/"
    cp -a "/amd-ctk%{bindir}/amd-container-runtime" "sysext%{bindir}/"
    cp -a "/amdgpu-top%{bindir}/amdgpu_top" "sysext%{bindir}/"
    install -d "sysext%{datadir}/licenses"
    cp -a "/amd-ctk%{datadir}/licenses/amd-ctk" "sysext%{datadir}/licenses/"
    cp -a "/amdgpu-top%{datadir}/licenses/amdgpu_top" "sysext%{datadir}/licenses/"

  - |
    set -euo pipefail
    unitdir="sysext%{indep-libdir}/systemd/system"
    install -d "${unitdir}/multi-user.target.wants"

    install -m 0644 sysext-src/amd-gpu-load.service "${unitdir}/"
    install -m 0644 sysext-src/amd-gpu-ldconfig.service "${unitdir}/"
    install -m 0644 sysext-src/amd-gpu-cdi.service "${unitdir}/"
    install -D -m 0644 sysext-src/50-amd-gpu.preset \
      "sysext%{indep-libdir}/systemd/system-preset/50-amd-gpu.preset"

    # Presets are inert inside a sysext; enable all three units directly so
    # systemd-sysext merge activates them on reload.
    ln -s ../amd-gpu-load.service "${unitdir}/multi-user.target.wants/amd-gpu-load.service"
    ln -s ../amd-gpu-ldconfig.service "${unitdir}/multi-user.target.wants/amd-gpu-ldconfig.service"
    ln -s ../amd-gpu-cdi.service "${unitdir}/multi-user.target.wants/amd-gpu-cdi.service"

  - "%{sysext-pack}"
