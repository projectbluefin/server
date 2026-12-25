---
title: "NVIDIA"
description: "Enable NVIDIA open kernel modules and the independent Container Toolkit (CDI) sysext."
sidebar_position: 2
---

# NVIDIA Sysexts

Bluefin Server ships GPU support as two separate extensions:

- **`nvidia-open-595`** (image-locked): NVIDIA open kernel modules (Turing and newer GPUs only), userspace libraries, and `nvidia-smi`.
- **`nvidia-container-toolkit`** (independent component): CDI spec generation and containerd runtime integration.

## Enable the Driver (`nvidia-open-595`)

Enable only **one** `nvidia-open-*` driver flavour per node. Merging multiple flavours causes `nvidia-flavour-guard.service` to fail.

```bash
sudo updatectl enable --now nvidia-open-595
sudo systemd-sysext refresh
```

Driver boot units (`nvidia-flavour-guard.service`, `nvidia-load.service`, `nvidia-device-nodes.service`, `nvidia-ldconfig.service`, `nvidia-persistenced.service`) skip nodes without an NVIDIA GPU.

Verify the driver:

```bash
systemctl status nvidia-load.service
nvidia-smi
```

Because `nvidia-open-595` omits `modules.*` indexes, do not run bare `modprobe nvidia`. Inspect module metadata with:

```bash
sudo modinfo -b "$(sudo /usr/libexec/bluefin-sysext-modules --basedir)" nvidia
```

## NVIDIA Container Toolkit (CDI)

The toolkit is updated independently of the OS image via `component:nvidia-container-toolkit`.

```bash
sudo systemd-sysupdate --component=nvidia-container-toolkit update
sudo systemctl enable --now nvidia-container-toolkit-activate.service
```

Check version and update status:

```bash
updatectl check component:nvidia-container-toolkit
sudo systemd-sysupdate --component=nvidia-container-toolkit list
```

When activated, the toolkit provides `nvidia-cdi-refresh.service` and `nvidia-cdi-refresh.path`, plus a containerd drop-in configuring the `nvidia` runtime handler (`nvidia-container-runtime.cdi`).

## Kubernetes and GPU Operator

When running on `kubeadm` with the NVIDIA Container Toolkit sysext:

- Disable GPU Operator driver management (`driver.enabled=false`) and toolkit installation (`toolkit.enabled=false`) so the operator does not try to compile modules or write into read-only `/usr`.
- Target pods using `runtimeClassName: nvidia` or CDI device specs generated under `/var/run/cdi/`.

## Updates and Rollback

- `nvidia-open-595` moves in lockstep with `host` OS updates and A/B rollback.
- `nvidia-container-toolkit` updates independently and stages under `/var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw` before activation.

## Related Pages

- [System Extensions](index.md) — full sysext matrix and kernel-module loader rules.
- [kubeadm](kubeadm.md) — Kubernetes worker setup and containerd drop-in imports.
