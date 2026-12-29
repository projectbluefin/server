---
name: ddi-installer
description: BuildStream internals for the Bluefin Server boot chain, diskless network pull, systemd-sysinstall layout, and A/B systemd-sysupdate transfers.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-25"
  context7-sources:
    - /systemd/systemd
    - /apache/buildstream
---
# Boot, Install, and Update Internals

Operator procedures live in [`docs/boot-and-install.md`](../boot-and-install.md) and [`docs/updates.md`](../updates.md). This skill covers BuildStream elements, unit drop-ins, and invariants.

## When to Use

- Editing `elements/oci/bluefin-server-{image,usr,boot}.bst` or `files/os/repart.d/`.
- Changing `files/os/sysupdate.d/`, `bluefin-host` update helpers, or initrd units.
- Working on the `shim` option or Ignition initrd staging.

## Release Set (`oci/bluefin-server-image.bst`)

One build produces the release set for a single `image-version` (`include/image.yml`, set by `just set-version`, `YY.MM.<run>` on `main`, `0.<run>` on PRs, ≤17 chars for GPT labels):

- **Core images**: `bluefin-server_<ver>.raw` (OS DDI), `bluefin-server_<ver>_<uuid>.usr{,-verity}.raw`, `bluefin-server-<ver>.efi` (LTS Disk UKI), `bluefin-server_mainline-<ver>.efi` (opt-in mainline Disk UKI), `bluefin-server-netboot_<ver>.efi` (LTS Netboot UKI), `bluefin-server-netboot-mainline_<ver>.efi` (opt-in mainline Netboot UKI), `bluefin-server-netboot_<ver>.esp.raw`, `bluefin-server-installer_<ver>.raw`.
- **Templates**: `homelab-{,k0s-}{control-plane,node}.{bu,ign}`, `home-server{,-cluster}.bu`.
- **Image-locked sysexts (`<name>_<ver>.raw.zst`)**: `zfs`, `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar`, `nvidia-open-620`, `nvidia-open-595`, `podman`, `docker`, `nspawn-org`, `tailscale`, `netbird`.
- **Independent sysexts**: `k0s-<k0s-ver>.raw.zst`, `nvidia-container-toolkit-<ctk-ver>.raw.zst`.
- **Trust & metadata**: `efi-keys/`, `bluefin-server_<ver>.spdx.json`, `SHA256SUMS`, `SHA256SUMS.gpg` (signed in-element with `files/boot-keys/sysupdate-signing.asc`; verified against `/usr/lib/systemd/import-pubring.pgp`).

`main` publishes `dist/diskless/` as a `testing` pre-release (`:testing`); `promote-stable.yml` promotes to `stable`/`:latest` on Tuesdays.

## `/usr` and Boot Chain

- `oci/bluefin-server-usr.bst` creates an erofs `/usr` partition (`bluefin_usr_<ver>`) + dm-verity hash partition (`bluefin_usr_verity_<ver>`), writing the root hash to `bluefin-server_<ver>.usrhash`.
- `/etc` defaults live in `/usr/share/factory/etc`. `systemd-tmpfiles` copies them only when missing, so sysctl and journald drop-ins ship in `/usr/lib`, while the `sshd_config.d` drop-in installs directly into the factory `/etc/ssh/sshd_config.d/`.
- `oci/bluefin-server-boot.bst` builds DB-signed UKIs from `bluefin-server/kernel-modules.bst` (Linux 7.3 LTS default) and `bluefin-server/kernel-modules-mainline.bst` (opt-in FSDK current stable kernel) with the systemd-native initrd (`bluefin-server/initrd/initrd-stack.bst`, no dracut). All pin the same `usrhash=` and `lockdown=integrity`. The USB installer, netboot ESP, and out-of-tree kernel-module sysexts (`zfs`, `nvidia-open-620`, `nvidia-open-595`) target LTS only.
- `os-sd-boot-signed.bst` signs `systemd-boot` with the same DB key.

### Shim Path (`-o shim True`, off by default)

When enabled, netboot and installer ESPs place shim (`bluefin-server/shim.bst`) at `EFI/BOOT/BOOT<ARCH>.EFI` + `mm<arch>.efi` (no fallback loader), chain-loading DB-signed `EFI/systemd/systemd-boot<arch>.efi`. `loader.conf` keeps `secure-boot-enroll if-safe`. Installed disks (`bootctl install`) and UEFI HTTP boot do not yet use shim; see [secure-boot-keys.md](secure-boot-keys.md).

### Diskless and HTTP Boot

- Netboot UKI pulls `bluefin-server_<ver>.raw` with `rd.systemd.pull` (`verify=signature`) using `bootorigin:` (`StubDeviceURL`) or `import.pull`.
- Initrd failures never drop to an emergency shell: `files/initrd/usr/lib/systemd/system/emergency.service.d/10-reboot.conf` prints diagnostics and reboots.
- `bluefin-ignition-credentials` reads `ignition.config` / `ignition.config.url`, Linode Metadata with `bluefin.ignition.platform=linode` ([akamai.md](akamai.md)), or `bluefin-node.ign` beside the UKI ([booty-integration.md](booty-integration.md)).

## Disk Layout (`files/os/repart.d/`)

- `systemd-sysinstall` writes ESP + slot A (`usr` / `usr-verity` UUIDs pinned to `usrhash=`) and links the Disk UKI. First disk boot runs initrd `systemd-repart` against `/sysusr/usr/lib/repart.d` to create slot B and XFS root.
- `usr` slots are 2 GiB min / 4 GiB max (minimum disk ~9.2 GiB). Never raise `SizeMinBytes=` above 2 GiB or existing disks will fail first-boot repart.
- Slot B has `Priority=1`: an interrupted update leaves it with a temporary partition type, and repart must then leave the slot out instead of failing every boot. `oci/bluefin-server-boot.bst` drops the setting from the installer's copy, so the installer still refuses disks too small for both slots.
- On the OS DDI ESP, `oci/bluefin-server-image.bst` rewrites `CopyBlocks=auto` to `/dev/disk/by-loop-ref/rootdisk.raw-part{1,2}` so active sysexts do not break diskless `systemd-sysinstall`.

### From a diskless node

```bash
systemctl start run-bluefin-boot.mount
kernel="$(ls /run/bluefin/boot/EFI/Linux/bluefin-server-[0-9]*.efi)"
systemd-sysinstall --kernel="${kernel}" \
    --definitions=/run/bluefin/boot/bluefin/repart.d
```

## `systemd-sysupdate` Transfers & Helpers

See [updates-operations.md](updates-operations.md) for full automatic-update, rollback deadline, kured/FleetLock interlock, and diskless update-check details.

Base transfers in `files/os/sysupdate.d/`: `10-usr.transfer`, `11-usr-verity.transfer`, `20-uki.transfer` (LTS default, `TriesLeft=3`, `InstancesMax=2`).

Optional kernel feature: `21-uki-mainline.transfer` (`Features=kernel-mainline`, installs `bluefin-server_mainline-<ver>.efi` into `/EFI/Linux` with `TriesLeft=3`, `InstancesMax=2`; opt in with `updatectl enable --now kernel-mainline && bootctl set-preferred 'bluefin-server_mainline-*'`).

Optional image-locked feature transfers (`ProtectVersion=%A`, `InstancesMax=2`):
- `30-zfs`, `31-kubestellar`, `32-kubeadm`, `33-nvidia-open-595`, `34-nvidia-open-620`, `35-homelab`, `36-argo-workflows`, `37-mcp`, `41-podman`, `42-docker`, `43-nspawn-org`, `44-tailscale`, `45-netbird`.

Independent component transfers: `files/os/sysupdate.k0s.d/70-k0s.transfer`, `files/os/sysupdate.nvidia-container-toolkit.d/71-nvidia-container-toolkit.transfer`.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "Add a shell installer." | Must stay `systemd-sysinstall`-native and `systemd-repart`-based. |
| "Hardcode `root=/dev/vda2`." | Always use discoverable partitions and verity-derived UUIDs. |
| "Use dracut for initrd." | Initrd is hand-assembled (`initrd-stack.bst`) as cpio + zstd. |
| "Pass `ignition.*` kargs." | Signed UKI locks cmdline; use credentials or `bluefin-node.ign`. |

## Verification

- [ ] `just validate` passes.
- [ ] `just dogfood-check` passes (reports `PROBE updatectl-features=ok` and `PROBE update-check=success`).
- [ ] `just dogfood-install NEXT=<dir> BROKEN=<dir>` passes (A/B update and boot-counted rollback).
- [ ] No hardcoded device paths in boot configs.

## See also

- [`docs/boot-and-install.md`](../boot-and-install.md), [`docs/updates.md`](../updates.md)
- [updates-operations.md](updates-operations.md) — transfers, automatic updates, rollback deadline, kured/FleetLock interlocks, diskless update check.
- [ddi-installer-build.md](ddi-installer-build.md), [usb-installer.md](usb-installer.md), [systemd-sysupdate-verification.md](systemd-sysupdate-verification.md)
- [CONTEXT.md](../../CONTEXT.md)
