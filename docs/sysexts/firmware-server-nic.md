# Server NIC Firmware Sysext

The `firmware-server-nic` sysext provides curated server NIC firmware blobs from freedesktop-sdk's `linux-firmware` package, locked to the host image version (`VERSION_ID`) and architecture. It ships no kernel modules or `modules.*` indexes.

## Included Firmware Families

| Path under `/usr/lib/firmware/` | Notes |
|---|---|
| `rtl_nic/` | Realtek Ethernet NIC firmware |
| `intel/ice/` | Intel E800 series (`ice`) DDP/firmware |
| `bnx2/` | Broadcom NetXtreme II (`bnx2`) |
| `bnx2x/` | Broadcom NetXtreme II 10GbE (`bnx2x`) |
| `qed/` | QLogic/Marvell FastLinQ (`qed`, `qede`, `qedf`, `qedi`) |
| `tigon/` | Broadcom Tigon3 (`tg3`) |
| `cxgb4/` | Chelsio T4/T5/T6 (`cxgb4`) |
| `netronome/` | Netronome Agilio (`nfp`) |
| `phanfw.bin*` | QLogic/NetXen Phantom (`qlcnic`) |
| `myri10ge_*.dat*` | Myricom Myri-10G (`myri10ge`) |

## Enable and Merge

The feature is disabled by default (`Enabled=false`). Enable, fetch, and merge it on an installed node:

```bash
sudo updatectl enable --now firmware-server-nic
sudo systemd-sysext refresh
```

On an already-booted host, `systemd-sysext refresh` reloads units without starting `multi-user.target` wants. Run `sudo systemctl start firmware-server-nic-rebind.service` (or reboot) to run the rebind immediately.

Verify the extension is merged:

```bash
systemd-sysext status
systemctl status firmware-server-nic-rebind.service
```

## Safe Unbound-Only Rebind Behavior

Drivers that attempt to load firmware before `systemd-sysext` merges (for example `bnx2`, `bnx2x`, `qed`, `nfp`, or `myri10ge`) can leave Ethernet PCI functions unbound. When merged, `firmware-server-nic-rebind.service` runs `/usr/libexec/firmware-server-nic-rebind` after `systemd-sysext.service`:

- Scans `/sys/bus/pci/devices/*` for PCI Ethernet class `0x0200*` devices that have no `driver` symlink.
- Skips SR-IOV virtual functions (`physfn` present) and devices with an explicit `driver_override` (non-empty and not `(null)`).
- Writes each remaining unbound device's PCI address to `/sys/bus/pci/drivers_probe` (ignoring errors so unsupported devices never fail boot).
- **Never unbinds or touches already-bound NICs**, so active SSH, management, and Kubernetes links are not disrupted (drivers already bound before `systemd-sysext` merges, such as `ice`, `r8169`, or `tg3`, stay bound as-is).
- **Intel E800 (`ice`) needs a manual rebind after each boot.** Without its DDP package at probe, `ice` runs in Safe Mode with advanced features off. From a console or another NIC (this drops the link), run as root: `echo <pci-address> > /sys/bus/pci/drivers/ice/unbind; echo <pci-address> > /sys/bus/pci/drivers/ice/bind`.

## Disable and Remove

```bash
sudo updatectl disable firmware-server-nic
sudo rm -f /var/lib/extensions/firmware-server-nic_*.raw
sudo systemd-sysext refresh
```

## Related Pages

- [System Extensions](index.md) — full sysext matrix and management commands.
