# System Extensions

Bluefin Server ships a minimal, read-only `/usr`. Optional runtimes, kernel modules, VPN clients, and cluster stacks ship as **Sysexts** (`systemd-sysext`) that overlay `/usr` and `/opt` without modifying the base image. Use `systemd-confext` when overlaying `/etc`.

## Available Extensions

On x86_64, Bluefin Server ships 16 **image-locked** extensions (pinned to `VERSION_ID=<image-version>`, updated and rolled back with `host`) and 2 **independent** extensions (`ID=_any`, updated on their own release axis).

On ARM64 (`aarch64`), Bluefin Server ships 14 image-locked extensions and the same 2 independent extensions (`amd-gpu` and `intel-gpu` are x86_64 only).

ARM64 servers cannot fetch extensions from GitHub Releases yet (it carries x86_64 files only), so the download step of `updatectl enable --now <feature>` and `component:` updates fail there. The failed download writes no extension image, but `updatectl enable` has already written `/etc/sysupdate.d/<feature>.feature.d/`, so the feature stays enabled; run `sudo updatectl disable <feature>` to undo it. Today, install the image-locked ARM64 extensions from the ARM64 image set: copy them from the offline USB installer (the extensions marked **Yes** under USB ESP) or serve them from a network-boot server built from `ghcr.io/projectbluefin/bluefin-server-aarch64`. The independent extensions (`k0s` and the NVIDIA Container Toolkit) are not on the USB installer and have no ARM64 install route yet. See [Updates](../updates.md#arm64-aarch64-servers).

| Extension | Feature / Component | Version Axis | USB ESP | Purpose |
|---|---|---|---|---|
| [OpenZFS](zfs.md) | `zfs` | Image-locked | No | ZFS kernel modules and `zpool`/`zfs` tools. |
| [NVIDIA Driver (620)](nvidia.md) | `nvidia-open-620` | Image-locked | No | NVIDIA 620 open kernel modules (Turing+, recommended), `nvidia-smi`. |
| [NVIDIA Driver (595)](nvidia.md) | `nvidia-open-595` | Image-locked | No | NVIDIA 595 open kernel modules (Turing+), `nvidia-smi`. |
| [AMD GPU](amd-gpu.md) | `amd-gpu` | Image-locked | No | AMD `amdgpu` + `amdxdna` modules, firmware, and `amd-smi`. |
| [Intel GPU](intel-gpu.md) | `intel-gpu` | Image-locked | No | Intel `xe` + `intel_vpu` modules and `i915`/`xe`/`vpu` firmware. |
| [Server NIC Firmware](firmware-server-nic.md) | `firmware-server-nic` | Image-locked | No | Curated server NIC firmware with safe unbound rebind. |
| [NVIDIA Container Toolkit](nvidia.md#nvidia-container-toolkit-cdi) | `component:nvidia-container-toolkit` | Independent | No | CDI specs and containerd `nvidia` runtime. |
| [kubeadm](kubeadm.md) | `kubeadm` | Image-locked | Yes | `kubelet`, `kubeadm`, `containerd`, `runc`, CNI. |
| [k0s](k0s.md) | `component:k0s` | Independent | No | Single-binary Kubernetes controller or worker. |
| [Homelab](homelab.md) | `homelab` | Image-locked | Yes | Cluster manifests, applier, and mDNS join service. |
| [Argo Workflows](homelab.md#add-ons) | `argo-workflows` | Image-locked | Yes | Argo Workflows homelab add-on (requires `homelab`). |
| [Kubernetes MCP](homelab.md#add-ons) | `mcp` | Image-locked | Yes | Kubernetes MCP server add-on (requires `homelab`). |
| [KubeStellar](homelab.md#add-ons) | `kubestellar` | Image-locked | Yes | KubeStellar Console add-on (requires `homelab`). |
| [Podman](containers.md#podman) | `podman` | Image-locked | Yes | Rootless host Podman engine and user socket. |
| [Docker](containers.md#docker) | `docker` | Image-locked | Yes | Rootless host Docker engine and user service. |
| [nspawn.org](containers.md#nspawnorg) | `nspawn-org` | Image-locked | Yes | `nspawn` CLI tool (`home-server` default). |
| [Tailscale](vpn.md#tailscale) | `tailscale` | Image-locked | Yes | Tailscale VPN daemon (`tailscaled`) and CLI. |
| [NetBird](vpn.md#netbird) | `netbird` | Image-locked | Yes | NetBird VPN daemon and CLI. |

## Search Paths

- **Sysexts**: `/etc/extensions/`, `/run/extensions/`, `/var/lib/extensions/`. Use `/var/lib/extensions/` for persistent images on installed nodes.
- **Confexts**: `/run/confexts/`, `/var/lib/confexts/`, `/usr/lib/confexts/`, `/usr/local/lib/confexts/`.
- **Masking**: An empty directory at `/etc/extensions/<name>` (without `.raw`) masks `<name>.raw` in lower-precedence directories.

## Enable, Fetch, and Merge on Installed Nodes

List available features and active extensions:

```bash
updatectl features
systemd-sysext status
systemd-sysext list
```

Enable an image-locked feature and download it immediately for the running image version, then refresh `/usr`:

```bash
sudo updatectl enable --now <feature>
sudo systemd-sysext refresh
```

`updatectl enable --now` writes `/etc/sysupdate.d/<feature>.feature.d/` and downloads `<name>_<ver>.raw` into `/var/lib/extensions/`. Run `systemd-sysext refresh` to merge the downloaded image into `/usr`.

On first boot of Homelab and Home Server installs, `bluefin-sysext-fetch.service` fetches enabled features automatically (preferring `<ESP>/bluefin/extensions/` when present, otherwise the boot origin or `systemd-sysupdate`).

To disable and remove an image-locked extension:

```bash
sudo updatectl disable <feature>
sudo rm -f /var/lib/extensions/<name>_*.raw
sudo systemd-sysext refresh
```

Wait until you no longer need a rollback **Slot** before deleting older versioned `.raw` files.

### Independent Extensions

`k0s` and `nvidia-container-toolkit` use separate `systemd-sysupdate` components and stage outside `/var/lib/extensions/` so two versions never merge together:

```bash
sudo systemd-sysupdate --component=k0s update
sudo systemd-sysupdate --component=nvidia-container-toolkit update
```

See [k0s](k0s.md) and [NVIDIA](nvidia.md) for activation services.

## Kernel-Module Sysexts

`zfs`, `nvidia-open-*`, `amd-gpu`, and `intel-gpu` ship signed kernel modules **without** `modules.*` indexes (an index inside an extension would shadow the base image's index). Their boot units load modules through `/usr/libexec/bluefin-sysext-modules`, which builds a combined index under `/run/bluefin/kmods`.

A bare `modprobe zfs` or `modprobe nvidia` reads only the base index and may fail with "module not found". Use `sudo`:

```bash
sudo modinfo -b "$(sudo /usr/libexec/bluefin-sysext-modules --basedir)" zfs
```

## Manual Install and Removal

To merge a compatible extension image manually:

```bash
sudo install -m 0444 myext.raw /var/lib/extensions/myext.raw
sudo systemd-sysext refresh
systemd-sysext status
```

Remove it with `sudo rm /var/lib/extensions/myext.raw && sudo systemd-sysext refresh`. Files written to `/etc` persist on installed nodes; delete stale configuration as needed. **Never** symlink an `sshd` drop-in into an extension path—a dangling symlink prevents `sshd` from starting.

## Constraints and Debugging

- Never ship `/usr/lib/os-release` inside an extension.
- Never bypass kernel-module version matching. Pure-userspace third-party extensions can be tested with `sudo systemd-sysext merge --force`.
- Inspect failures with `systemd-sysext status`, `systemd-sysext list`, and `journalctl -u bluefin-sysext-fetch.service -b`.
