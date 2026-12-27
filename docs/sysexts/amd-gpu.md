# amd-gpu sysext

Opt-in, image-locked `systemd-sysext` for AMD GPUs and XDNA2 NPUs on `x86_64`
(including AMD Strix Halo / Radeon 8060S). Built against the default LTS
kernel (`*-lts`), not `kernel-mainline`.

## Contents

- Signed kernel modules under `/usr/lib/modules/<kver>/extra/amd-gpu/`:
  - `amdgpu.ko.zst` (GPU / compute / DRM / KFD)
  - `amdxdna.ko.zst` (XDNA2 NPU accel driver)
- Firmware from `linux-firmware`: `/usr/lib/firmware/amdgpu/` and `/usr/lib/firmware/amdnpu/`
- `amd-smi` CLI, Python wrapper, and `libamd_smi.so*` from `ROCm/amdsmi`
- Runtime DRM libraries (`libdrm.so.2*`, `libdrm_amdgpu.so.1*`) and PCI ID table (`/usr/share/libdrm/amdgpu.ids`)
- Systemd units:
  - `amd-gpu-load.service` loads `amdgpu` and `amdxdna` via `/usr/libexec/bluefin-sysext-modules`
  - `amd-gpu-ldconfig.service` runs `/usr/bin/ldconfig -X` after merge

No `modules.*` index is shipped in the sysext. The base image helper builds a
combined index under `/run` so other kernel-module sysexts remain usable.

## Enable

```sh
sudo updatectl enable --now amd-gpu
sudo systemd-sysext refresh
```

On an already-booted host, `systemd-sysext refresh` reloads units without
starting `multi-user.target` wants. Either reboot or start the sysext units
before running `amd-smi list`:

```sh
sudo systemctl start amd-gpu-ldconfig.service amd-gpu-load.service
```

Default text and `--json` output work out of the box (`PyYAML` for `--yaml`
output is not shipped in base `/usr`).

The extension is locked to the OS `VERSION_ID` (`amd-gpu_<version>.raw`) and
tracked in lock-step with OS updates by `46-amd-gpu.transfer`.

## Device nodes and verification

After loading the modules, verify the exposed devices and `amd-smi`:

- `/dev/kfd` — ROCm compute (HSA/KFD)
- `/dev/dri/renderD*` and `/dev/dri/card*` — DRM render and display nodes
- `/dev/accel/accel*` — XDNA2 NPU accelerator node

```sh
ls -la /dev/kfd /dev/dri /dev/accel
amd-smi list
```

## ROCm containers

Pass the GPU (and optionally NPU) device nodes into a ROCm container:

```sh
podman run --rm -it \
  --device=/dev/kfd \
  --device=/dev/dri \
  --group-add keep-groups \
  rocm/rocm-terminal:latest \
  rocm-smi
```

For XDNA2 NPU workloads, add `--device=/dev/accel`.
