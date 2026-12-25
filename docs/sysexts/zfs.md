---
title: "OpenZFS"
description: "Enable, load, and operate OpenZFS kernel modules and pools on Bluefin Server."
sidebar_position: 1
---

# OpenZFS Sysext

The `zfs` sysext provides OpenZFS signed kernel modules and userland tools (`zpool`, `zfs`). It is **image-locked** to the host kernel and OS version.

## Enable and Merge

On an installed node:

```bash
sudo updatectl enable --now zfs
sudo systemd-sysext refresh
```

Verify the extension is merged:

```bash
systemd-sysext status
```

On diskless nodes, deliver `zfs_<ver>.raw` to `/etc/extensions/` through Booty or Ignition.

## Kernel Module Loading

Do **not** run bare `modprobe zfs`. Because extension modules omit `modules.*` indexes, `zfs-load-module.service` loads `zfs` through `/usr/libexec/bluefin-sysext-modules`.

Check module load status and metadata:

```bash
systemctl status zfs-load-module.service
lsmod | grep zfs
sudo modinfo -b "$(sudo /usr/libexec/bluefin-sysext-modules --basedir)" zfs
```

## Services

Once merged, the sysext provides:

- `zfs.target`
- `zfs-load-module.service`
- `zfs-import-scan.service`
- `zfs-mount.service`
- `zfs-zed.service`

Check pools and datasets with standard commands:

```bash
sudo zpool status
sudo zfs list
```

## Updates and Rollback

Because `zfs` is image-locked, `systemd-sysupdate` downloads the matching `zfs_<ver>.raw` alongside every OS update and retains the previous version for A/B rollback. Do not delete the previous version's `.raw` file until the previous **Slot** is retired.

## Related Pages

- [System Extensions](index.md) — full sysext matrix and management commands.
- [Boot and Install](../boot-and-install.md) — base-OS NFS and iSCSI clients.
