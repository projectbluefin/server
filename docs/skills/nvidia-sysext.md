---
name: nvidia-sysext
description: BuildStream recipes and maintenance guide for NVIDIA open kernel module driver sysexts and the independent NVIDIA Container Toolkit (CDI) sysext.
metadata:
  type: how-to
  status: stable
  last_updated: "2026-12-24"
  context7-sources:
    - /NVIDIA/nvidia-container-toolkit
---
# NVIDIA Sysext Packaging

Operator usage (enabling `nvidia-open-595`, Container Toolkit CDI, and GPU Operator values) lives in [`docs/sysexts/nvidia.md`](../sysexts/nvidia.md). This skill covers packaging, policy, and version bumps.

## When to Use

- Adding or bumping an `nvidia-open-<branch>` driver flavour or `nvidia-container-toolkit`.
- Debugging `nvidia-load.service`, `nvidia-flavour-guard.service`, or CDI containerd integration.

## Policy: Open Kernel Modules Only

Bluefin Server ships **open kernel modules only** (`nvidia-open-*`, Turing and newer GPUs) on both `x86_64` and `aarch64` (`nvidia-open-620` adds `libnvidia-rmapi-tegra` on `aarch64` via `nvidia-libs-extra`). Proprietary closed kernel modules are not packaged. Driver flavours are image-locked to the kernel version; `nvidia-container-toolkit` is an independent `ID=_any` component (`include/nvidia-container-toolkit.yml`).

## Repository Layout

- Driver element: `elements/oci/nvidia-open-{595,620}-sysext.bst` (built from `include/nvidia.yml` and `elements/nvidia/`).
- Toolkit element: `elements/oci/nvidia-container-toolkit-sysext.bst` (built from `include/nvidia-container-toolkit.yml`).
- Transfer definitions: `files/os/sysupdate.d/33-nvidia-open-595.transfer`, `files/os/sysupdate.d/34-nvidia-open-620.transfer`, and `files/os/sysupdate.nvidia-container-toolkit.d/71-nvidia-container-toolkit.transfer`.
- Runtime units: `nvidia-flavour-guard.service`, `nvidia-load.service`, `nvidia-device-nodes.service`, `nvidia-ldconfig.service`, `nvidia-persistenced.service` (driver); `nvidia-cdi-refresh.{service,path}` + containerd drop-in (toolkit). `nvidia-container-toolkit-activate.service` creates `/run/cdi` and `/etc/cdi` (`0755`) and restarts active rootless `bluefin-docker.service` user units for native CDI; Podman uses its built-in `/etc/cdi` and `/var/run/cdi` default.

## Adding a Driver Flavour

1. Add the branch pin and SHA-256 checksums to `include/nvidia.yml`.
2. Add `elements/oci/nvidia-open-<branch>-sysext.bst` matching `nvidia-open-595-sysext.bst`.
3. Add `files/os/sysupdate.d/<NN>-nvidia-open-<branch>.transfer` and `<name>.feature`.
4. Wire the element into `elements/oci/bluefin-server-image.bst`, `elements/oci/bluefin-server-sbom.bst`, and `Justfile` `validate`.
5. Register the branch in `.github/scripts/sync-pins.py` and `include/nvidia.yml`.
6. Update `docs/sysexts/index.md` and `docs/sysexts/nvidia.md`.
7. Verify with `just validate`, `just build-nvidia-sysext FLAVOUR=nvidia-open-<branch>`, and `just dogfood-nvidia FLAVOUR=nvidia-open-<branch>`.

## Driver and Toolkit Updates

Self-hosted Renovate batches `nvidia-container-toolkit` into `weekly-automerge` and `nvidia-open-*` branches (no `minimumReleaseAge` because `download.nvidia.com` emits no timestamps; `automerge: false`) into `weekly-review` on Tuesday post-release (`updateNotScheduled: false`). New major driver branches are added manually as new flavours.

## Verification

- [ ] `pytest tests/unit/test_nvidia_sysext.py tests/unit/test_nvidia_container_toolkit_sysext.py tests/unit/test_nvidia_container_toolkit_delivery.py tests/unit/test_kmod_sysexts.py` passes.
- [ ] `just dogfood-nvidia` passes (no GPU; proves merge and flavour guard).
- [ ] `just dogfood-install` with `DOGFOOD_SYSEXT=zfs,nvidia` proves A/B update and rollback.

## See also

- [`docs/sysexts/nvidia.md`](../sysexts/nvidia.md) — operator guide.
- [systemd-sysext-extensions.md](systemd-sysext-extensions.md) — module-loader internals.
