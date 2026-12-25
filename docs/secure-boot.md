---
title: "Secure Boot"
description: "Key inventory, enrollment, shim status, and key rotation for Bluefin Server."
sidebar_position: 6
---

# Secure Boot

Bluefin Server enforces UEFI Secure Boot with `lockdown=integrity` across the boot loader, kernel, initrd, and kernel modules.

## Key Inventory

| Key | Format / Location | Purpose |
|---|---|---|
| **PK / KEK / DB** | `efi-keys/*.auth` in release set | UEFI Secure Boot chain verifying `systemd-boot` and signed UKIs. |
| **Module signing key** | Embedded public cert in kernel | Signs in-tree kernel modules and out-of-tree sysext modules (`zfs`, `nvidia-open-595`). |
| **Release signing key** | `/usr/lib/systemd/import-pubring.pgp` | Signs `SHA256SUMS.gpg` verified by `systemd-sysupdate` and initrd `rd.systemd.pull`. |
| **Ignition signing key** | `ignition-pubring.pgp` | Signs per-node `bluefin-node.ign` configs served over UEFI HTTP boot. |

## Enrolling Secure Boot Keys

Both the Netboot ESP and the Offline USB Installer carry the public enrollment payloads under `/loader/keys/auto/` with `secure-boot-enroll if-safe` set in `loader.conf`.

1. Enter UEFI firmware setup.
2. Clear the existing Platform Key (PK) to place firmware in **Setup Mode**.
3. Save and boot the Bluefin Server USB stick or Netboot ESP.
4. VMs may enroll the Bluefin PK, KEK, and DB automatically. On bare metal, choose **Enroll Secure Boot keys: auto** in the `systemd-boot` menu, or accept the USB installer's enrollment prompt. The machine then restarts.

Verify Secure Boot and boot loader status after boot:

```bash
sudo bootctl status
```

Look for `Secure Boot: enabled` and `Current Boot Loader: Product: systemd-boot`.

## Firmware Without Automatic Enrollment

If firmware rejects automatic enrollment, enter UEFI Setup and manually enroll the `.auth` or `.esl` files from the release `efi-keys/` directory (DB first, then KEK, then PK).

For the USB installer's Secure Boot behavior and testing override, see [Offline USB Installer](usb-installer.md#firmware-requirements).

## Shim Status

Direct `systemd-boot` DB signing is the default layout. An optional `shim` build layout (including MokManager `mmx64.efi`) exists for environments that trust only Microsoft's third-party UEFI CA, pending upstream `shim-review` approval.

## Key Rotation

- **Release signing key**: Rotate via a bridge release that ships both old and new public keys in `/usr/lib/systemd/import-pubring.pgp`, so existing nodes verify the transition release before the old key is retired.
- **Secure Boot / module keys**: Rotating PK/KEK/DB or the module certificate requires re-enrolling updated `efi-keys/` and rebuilding all kernel-module sysexts (`zfs`, `nvidia-open-595`).

For CI secrets and key generation during local development, see `docs/skills/secure-boot-keys.md` in the repository.
