---
title: "k0s"
description: "Install, update, and operate the independent k0s Kubernetes sysext."
sidebar_position: 4
---

# k0s Sysext

The `k0s` sysext provides the single-binary k0s Kubernetes distribution (`k0scontroller.service` and `k0sworker.service`). Unlike `kubeadm`, `k0s` is an **independent component** (`ID=_any`) updated on its own version axis.

## Install and Activate

Download the latest `k0s` sysext via `systemd-sysupdate` and activate it:

```bash
sudo systemd-sysupdate --component=k0s update
sudo systemctl enable --now k0s-first-boot.service
```

`k0s-first-boot.service` stages the extension from `/var/lib/k0s/k0s.raw` into `/run/extensions/` and starts the appropriate role:

- **Controller** (default): starts `k0scontroller.service` when `/etc/k0s/token` does not exist.
- **Worker**: starts `k0sworker.service` when `/etc/k0s/token` exists.

To fetch and activate automatically on boot (for example via Ignition), enable `k0s-first-boot-fetch.service` and `k0s-first-boot.service`. Both ship disabled by default (`80-bluefin-opt-in.preset`).

## Joining a Worker Node

1. On the controller, generate a worker join token:

```bash
sudo k0s token create --role=worker
```

2. Write the token to `/etc/k0s/token` (`mode 0600`) on the worker node via Ignition or console.
3. Run the install and activation commands above.

## Check and Update

Check installed and available `k0s` versions:

```bash
updatectl check component:k0s
sudo systemd-sysupdate --component=k0s list
sudo systemd-sysupdate --component=k0s update
```

Follow upstream Kubernetes version-skew rules when upgrading clusters: upgrade controllers before workers, and avoid skipping minor versions.

## Verify and Troubleshoot

```bash
systemd-sysext status
systemctl status k0s-first-boot.service k0scontroller.service k0sworker.service
sudo k0s status
journalctl -u k0s-first-boot.service -u k0scontroller.service -b
```

## Related Pages

- [System Extensions](index.md) — independent vs image-locked extensions.
- [Homelab](homelab.md) — `homelab-k0s-control-plane` and `homelab-k0s-node` templates.
