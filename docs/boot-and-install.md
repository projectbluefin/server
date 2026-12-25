# Boot and Install

Bluefin Server is a freedesktop-sdk-based Linux server OS built around immutable, dm-verity-verified `/usr` images, signed Unified Kernel Images (UKIs), and native systemd tooling.

## Architecture

| Component | Artifact | Role |
|---|---|---|
| OS DDI | `bluefin-server_<ver>.raw` | Discoverable Disk Image with `/usr` erofs, dm-verity hash partition, and ESP holding the Disk UKI. |
| Netboot UKI | `bluefin-server-netboot_<ver>.efi` | Signed UEFI HTTP/PXE target (LTS default) that pulls the OS DDI into RAM with `rd.systemd.pull`. |
| Netboot UKI (Mainline) | `bluefin-server-netboot-mainline_<ver>.efi` | Opt-in mainline kernel UEFI HTTP/PXE target pulling the same OS DDI. |
| Disk UKI | `bluefin-server-<ver>.efi` | Signed UKI (LTS default) for installed disks; discovers the active `/usr` slot by verity-derived UUID. |
| Disk UKI (Mainline) | `bluefin-server_mainline-<ver>.efi` | Opt-in mainline kernel UKI enabled via `updatectl enable --now kernel-mainline`. |
| Installer | `bluefin-server-installer_<ver>.raw` | Offline USB image that boots `systemd-sysinstall.service`. |
| Netboot ESP | `bluefin-server-netboot_<ver>.esp.raw` | USB-bootable ESP with signed `systemd-boot`, Netboot UKI, and Secure Boot keys. |
| Sysexts | `<name>_<ver>.raw.zst` | Opt-in `systemd-sysext` layers mounted over `/usr`. See [System Extensions](sysexts/index.md). |

Every boot enforces `lockdown=integrity` with Secure Boot and dm-verity pinned by `usrhash=` on the signed UKI command line.

## Diskless Boot

Diskless nodes boot from the Netboot UKI over UEFI HTTP boot or the Netboot ESP image written to USB:

1. `systemd-boot` verifies and launches the Netboot UKI.
2. In the initrd, `rd.systemd.pull` downloads `bluefin-server_<ver>.raw` into RAM and verifies its signature (`verify=signature`) against `/usr/lib/systemd/import-pubring.pgp`.
3. The system mounts the dm-verity erofs `/usr` and runs with an ephemeral tmpfs root.

Nodes update by rebooting into a newer release. See [Network Boot](network-boot.md) for Booty setup and [Troubleshooting](troubleshooting.md) for RAM sizing and initrd diagnostics.

## Install to Disk from a Diskless Node

A running diskless node carries the OS DDI partitions and `repart.d` definitions required to install itself onto a local disk using `systemd-sysinstall`:

```bash
sudo systemctl start run-bluefin-boot.mount
kernel="$(ls /run/bluefin/boot/EFI/Linux/bluefin-server-[0-9]*.efi)"
sudo systemd-sysinstall --kernel="${kernel}" \
    --definitions=/run/bluefin/boot/bluefin/repart.d
sudo reboot
```

On the first disk boot, `systemd-repart` creates:

- **Slot B** (`usr` and `usr-verity` partitions) for A/B updates.
- **Persistent root** (XFS) mounted via GPT auto-discovery.

`systemd-sysinstall` copies `/usr` from slot A of the running OS DDI and installs the Disk UKI onto the target ESP. For air-gapped or profile-based installations, use the [Offline USB Installer](usb-installer.md).

## Check Boot State

Inspect the active OS version, boot loader, and partition layout on any node:

```bash
cat /etc/os-release
sudo bootctl status
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT
```

## Base-OS Storage Clients

Bluefin Server includes NFS and iSCSI client tools in the base `/usr` image (no sysext required):

- **NFSv3/v4**: `nfs-utils` (`mount.nfs`, `rpcinfo`) and `rpcbind`. Verify with `command -v mount.nfs rpcinfo`.
- **iSCSI**: `open-iscsi` (`iscsiadm`). Verify with `command -v iscsiadm`.

Mount an NFS share:

```bash
sudo mkdir -p /mnt/data
sudo mount -t nfs <server>:/export/path /mnt/data
```

Discover and log in to an iSCSI target:

```bash
sudo iscsiadm -m discovery -t sendtargets -p <portal-ip>
sudo iscsiadm -m node --targetname <iqn> --portal <portal-ip> --login
```

For ZFS pools and datasets, enable the [OpenZFS sysext](sysexts/zfs.md).

## Next Steps

- [Offline USB Installer](usb-installer.md) — burn a stick and choose an installation profile.
- [Provisioning and Node Access](provisioning.md) — Ignition, SSH keys, hostnames, and TPM2 credentials.
- [Updates and Verification](updates.md) — A/B `systemd-sysupdate`, rollback, and release signing.
- [Secure Boot](secure-boot.md) — key enrollment and signing trust chain.
