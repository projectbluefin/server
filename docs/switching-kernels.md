# Switching Kernels

Bluefin Server ships two signed kernels that share the same `/usr` DDI and `usrhash=`, both enforcing Secure Boot and `lockdown=integrity`:

| Kernel | Feature / Default | Disk UKI | Netboot UKI | Notes |
|---|---|---|---|---|
| **Linux 7.3 LTS** (`*-lts`) | Default | `bluefin-server-<ver>.efi` | `bluefin-server-netboot_<ver>.efi` | Supports out-of-tree kernel-module sysexts (`zfs`, `nvidia-open-595`). |
| **Mainline** | Opt-in (`kernel-mainline`) | `bluefin-server_mainline-<ver>.efi` | `bluefin-server-netboot-mainline_<ver>.efi` | freedesktop-sdk's current stable kernel; updates in lock-step with the OS. |

## Check the Running Kernel

Inspect the active kernel release, installed boot entries, and available sysupdate features:

```bash
uname -r
sudo bootctl list
updatectl features
```

## Switch to Mainline (Installed Nodes)

Enable the `kernel-mainline` feature, prefer its UKI, and reboot:

```bash
sudo updatectl enable --now kernel-mainline
sudo bootctl set-preferred 'bluefin-server_mainline-*'
sudo reboot
```

`bootctl set-preferred` honors boot counting (`TriesLeft=3`), so a mainline boot that fails three tries falls back automatically to LTS.

To test mainline for a single boot without changing your preferred entry, run `sudo bootctl set-oneshot <entry-id>` using the entry ID from `sudo bootctl list`, or select `Bluefin Server <ver> (Mainline)` in the `systemd-boot` menu.

## Switch Back to LTS (Installed Nodes)

Clear the boot preference, disable the feature, and reboot:

```bash
sudo bootctl set-preferred ''
sudo updatectl disable --now kernel-mainline
sudo reboot
```

Clearing the boot preference is required alongside disabling the feature: `ProtectVersion=%A` retains the current OS version's mainline UKI on the ESP until a newer OS version is booted.

## Diskless / Network-Boot Nodes

Boot `bluefin-server-netboot-mainline_<ver>.efi` instead of `bluefin-server-netboot_<ver>.efi` against the same `bluefin-server_<ver>.raw` OS DDI.

To switch back to LTS, point your boot server back to `bluefin-server-netboot_<ver>.efi` and reboot.

## Compatibility and Limitations

- Out-of-tree kernel-module sysexts (`zfs` and `nvidia-open-595`) target the default LTS (`*-lts`) kernel only.
- The offline USB installer (`bluefin-server-installer_<ver>.raw`) and Netboot ESP (`bluefin-server-netboot_<ver>.esp.raw`) boot LTS.

## Related Pages

- [Updates and Verification](updates.md) — A/B `systemd-sysupdate`, release channels, and rollback.
- [Boot and Install](boot-and-install.md) — slot layout and UKI architecture.
- [Network Boot](network-boot.md) — UEFI HTTP boot and Booty configuration.
- [System Extensions](sysexts/index.md) — how image-locked sysexts follow OS updates and rollback.
