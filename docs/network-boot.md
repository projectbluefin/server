---
title: "Network Boot"
description: "Serve Bluefin Server releases and per-node Ignition configs with Booty."
sidebar_position: 3
---

# Network Boot

Bluefin Server supports automated network boot through [Booty](https://github.com/jeefy/booty) using UEFI HTTP boot, iPXE chainloading, or a USB-bootable Netboot ESP.

## How Booty Serves Releases

Booty mirrors release artifacts from `ghcr.io/projectbluefin/bluefin-server:<ver>` (or `:stable` / `:testing`) and exposes:

- The signed **Netboot UKI** (`bluefin-server-netboot_<ver>.efi`).
- The **OS DDI** (`bluefin-server_<ver>.raw`) and GPG-signed `SHA256SUMS` / `SHA256SUMS.gpg`.
- Optional **sysext** images (`<name>_<ver>.raw.zst` and independent `k0s` / `nvidia-container-toolkit`).
- Per-node **Ignition** configurations (`bluefin-node.ign`).

## Boot Paths

| Path | Firmware Requirement | Notes |
|---|---|---|
| **UEFI HTTP Boot** | UEFI 2.5+ with HTTP boot | Preferred path. Firmware loads the Netboot UKI directly over HTTP/HTTPS. |
| **iPXE Chainload** | UEFI PXE | Chainloads `bluefin-server-netboot_<ver>.efi` when firmware lacks native HTTP boot. |
| **iPXE on legacy BIOS** | Legacy PXE | Boots the UKI's kernel and initrd sections directly. Diskless only; no disk install. |
| **Netboot ESP on USB** | UEFI | Flash `bluefin-server-netboot_<ver>.esp.raw` to USB to boot diskless without DHCP/HTTP boot options. |

The Netboot UKI pulls `bluefin-server_<ver>.raw` from the same origin directory it booted from and verifies it against `/usr/lib/systemd/import-pubring.pgp`.

## Per-Node Configuration (`bluefin-node.ign`)

On UEFI HTTP boot, `bluefin-ignition-credentials.service` fetches `bluefin-node.ign` from the boot origin directory alongside the Netboot UKI.

- **Signed configs**: Place a detached GPG signature at `bluefin-node.ign.gpg`, next to `bluefin-node.ign` (create it with `scripts/sign-node-config.sh`). It is verified against the Ignition keyring in the signed initrd (`ignition-pubring.pgp`).
- **Unsigned configs are currently accepted**: Default netboot builds still apply a config whose `.gpg` returns HTTP 404. An on-path attacker can force that case, so signing alone is not yet protection. Build with `BST_FLAGS="-o ignition_allow_unsigned False"` to require a signature. See [#327](https://github.com/projectbluefin/server/issues/327).
- **Verification failures**: Bad signatures, unreadable keyrings, or HTTP errors halt the boot with a diagnostic message in the journal.
- **Idempotency**: Ignition runs in the initrd on every diskless boot. Keep configurations idempotent.

For supported Ignition stages, RAM requirements, and failure diagnosis, see [Troubleshooting](troubleshooting.md).

## Provisioning Extensions on Diskless Nodes

Declare optional sysexts in the node's Booty configuration (for example, `zfs`, `nvidia-open-595`, `nvidia-container-toolkit`, `kubeadm`). Booty places matching images into `/etc/extensions/` with SHA-256 verification before handing control to the node.

See [System Extensions](sysexts/index.md) for the full list of 14 available extensions.

## Automated Install to Disk (`doInstall`)

To turn a diskless-booted node into an installed host, configure Booty with `doInstall` targeting the desired block device. On boot, `systemd-sysinstall` copies the running OS DDI `/usr` and Disk UKI onto the target disk and reboots into the installed system.

For manual installation from a diskless shell, see [Boot and Install](boot-and-install.md#install-to-disk-from-a-diskless-node).

## Provisioning kubeadm Workers

Booty can provision stateless Kubernetes workers by combining:

1. Diskless boot with the `kubeadm` sysext (and optionally `nvidia-open-595` + `nvidia-container-toolkit`).
2. A per-node `bluefin-node.ign` containing the `kubeadm join` configuration, hostname, and SSH authorized keys.
3. Optional `homelab` templates for mDNS-based cluster discovery.

See [kubeadm](sysexts/kubeadm.md) and [Homelab](sysexts/homelab.md) for cluster runtime details.
