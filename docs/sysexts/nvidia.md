# NVIDIA Sysexts

Bluefin Server ships NVIDIA GPU support as an image-locked driver sysext (open kernel modules, Turing and newer GPUs) and an independent Container Toolkit sysext:

- **`nvidia-open-620`** (recommended): 620 LTS branch driver, userspace libraries, and `nvidia-smi` (built for the default LTS `*-lts` kernel only).
- **`nvidia-open-595`**: 595 branch driver, userspace libraries, and `nvidia-smi` (built for the default LTS `*-lts` kernel only).
- **`nvidia-container-toolkit`** (independent component): CDI spec generation and containerd runtime integration.

## Enable a Driver

Enable only **one** `nvidia-open-*` driver per node. Merging more than one causes `nvidia-flavour-guard.service` to fail and prevents the driver from loading.

```bash
sudo updatectl enable --now nvidia-open-620
sudo systemd-sysext refresh
```

To use the 595 branch instead, replace `nvidia-open-620` with `nvidia-open-595`.

Verify the driver:

```bash
systemctl status nvidia-load.service
nvidia-smi
```

Driver boot units (`nvidia-flavour-guard.service`, `nvidia-load.service`, `nvidia-device-nodes.service`, `nvidia-ldconfig.service`, `nvidia-persistenced.service`) skip nodes without an NVIDIA GPU.

Because driver sysexts omit `modules.*` indexes, do not run bare `modprobe nvidia`. Inspect module metadata with:

```bash
sudo modinfo -b "$(sudo /usr/libexec/bluefin-sysext-modules --basedir)" nvidia
```

## Switch Driver Versions

Make sure no OS update is pending (`updatectl list`), then disable the old branch, enable and fetch the new branch, remove the old image from `/var/lib/extensions/`, and reboot:

```bash
sudo updatectl disable nvidia-open-595
sudo updatectl enable --now nvidia-open-620
sudo rm -f /var/lib/extensions/nvidia-open-595_*.raw
sudo reboot
```

Verify the new driver after reboot with `nvidia-smi`. To switch in the other direction (`nvidia-open-620` to `nvidia-open-595`), swap the two feature names.

- Removing the old `.raw` file is required because `ProtectVersion=%A` keeps the running version's image on disk; leaving both branches in `/var/lib/extensions/` causes both to merge on reboot and trips `nvidia-flavour-guard.service` (which can also trigger an OS update rollback).
- Removing the old `.raw` files also removes the driver from the previous OS rollback slot. If you roll back, re-fetch a driver for that version.
- On diskless nodes, change the driver sysext name in your Booty or Ignition config and reboot.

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

When activated, the toolkit provides `nvidia-cdi-refresh.service` and `nvidia-cdi-refresh.path` plus a containerd drop-in configuring the `nvidia` runtime handler (`nvidia-container-runtime.cdi`). Activation also creates `/run/cdi` and `/etc/cdi` (`0755`) and restarts any running rootless Docker daemon so it picks up those directories and `/usr/bin/nvidia-cdi-hook`. The restart stops running Docker containers; those without a restart policy stay stopped.

### Rootless Podman and Docker

With the driver and toolkit sysexts merged, rootless Podman and rootless Docker both consume CDI specs from `/var/run/cdi/` and `/etc/cdi/`:

```bash
# Rootless Podman
/usr/lib/bluefin/podman/podman run --rm --device nvidia.com/gpu=all <image> nvidia-smi

# Rootless Docker (native CDI)
DOCKER_HOST=unix://$XDG_RUNTIME_DIR/bluefin-docker/api.sock \
  /usr/lib/bluefin/docker/bin/docker run --rm --device nvidia.com/gpu=all <image> nvidia-smi

# Rootless Docker (--gpus via native CDI hook)
DOCKER_HOST=unix://$XDG_RUNTIME_DIR/bluefin-docker/api.sock \
  /usr/lib/bluefin/docker/bin/docker run --rm --gpus all <image> nvidia-smi
```

## Kubernetes and GPU Operator

When running on `kubeadm` with the NVIDIA Container Toolkit sysext:

- Disable GPU Operator driver management (`driver.enabled=false`) and toolkit installation (`toolkit.enabled=false`) so the operator does not try to compile modules or write into read-only `/usr`.
- Target pods using `runtimeClassName: nvidia` or CDI device specs generated under `/var/run/cdi/`.

## Updates and Rollback

- `nvidia-open-620` and `nvidia-open-595` move in lockstep with `host` OS updates and A/B rollback.
- `nvidia-container-toolkit` updates independently and stages under `/var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw` before activation.

## Related Pages

- [System Extensions](index.md) — full sysext matrix and kernel-module loader rules.
- [kubeadm](kubeadm.md) — Kubernetes worker setup and containerd drop-in imports.
