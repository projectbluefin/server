# DRBD 9 Sysext

The `drbd` sysext provides signed DRBD 9 kernel modules (`drbd` and `drbd_transport_tcp`) for LINSTOR and Cozystack. It is **image-locked** to the host kernel and OS version and targets the default LTS kernel (`*-lts`) only. The in-tree DRBD 8.4 module is excluded from the base image so it cannot shadow DRBD 9.

## Enable and Merge

On an installed node:

```bash
sudo updatectl enable --now drbd
sudo systemd-sysext refresh
```

On an already-booted host, `systemd-sysext refresh` reloads units without starting `multi-user.target` wants. Either reboot or run `sudo systemctl start drbd-load-module.service` to load `drbd` and `drbd_transport_tcp` immediately.

Verify the extension is merged:

```bash
systemd-sysext status
```

On diskless nodes, deliver `drbd_<ver>.raw` to `/etc/extensions/` through Booty or Ignition.

## Kernel Module Loading

Do **not** run bare `modprobe drbd`. Because extension modules omit `modules.*` indexes, `drbd-load-module.service` loads `drbd` and `drbd_transport_tcp` through `/usr/libexec/bluefin-sysext-modules`.

Check module load status, version, and signature metadata:

```bash
systemctl status drbd-load-module.service
cat /proc/drbd
cat /sys/module/drbd/parameters/usermode_helper
sudo modinfo -b "$(sudo /usr/libexec/bluefin-sysext-modules --basedir)" drbd drbd_transport_tcp
```

`/usr/lib/modprobe.d/drbd.conf` sets `options drbd usermode_helper=disabled` because LINSTOR/Piraeus drives DRBD from its containerized `linstor-satellite`. Override it under `/etc/modprobe.d/` if needed.

## LINSTOR and Cozystack

Configure Piraeus `LinstorSatelliteConfiguration` to skip the DKMS module-loader init container and use the pre-loaded DRBD 9 modules from this sysext. Userspace tools (`drbdadm`, `drbdsetup`, `drbdmeta`) are provided by the `linstor-satellite` container.

## Updates and Rollback

Because `drbd` is image-locked, `systemd-sysupdate` downloads the matching `drbd_<ver>.raw` alongside every OS update and retains the previous version for A/B rollback. Do not delete the previous version's `.raw` file until the previous **Slot** is retired.

## Related Pages

- [System Extensions](index.md) — full sysext matrix and management commands.
- [OpenZFS](zfs.md) — optional ZFS backing storage sysext.
