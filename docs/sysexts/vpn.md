---
title: "VPN"
description: "Enable and configure Tailscale and NetBird system extensions."
sidebar_position: 7
---

# VPN Sysexts

Bluefin Server provides opt-in, image-locked sysexts for **Tailscale** and **NetBird**. Both daemons ship disabled by systemd presets (`80-tailscale.preset` and `80-netbird.preset`).

## Tailscale

Enable, fetch, and merge the `tailscale` sysext:

```bash
sudo updatectl enable --now tailscale
sudo systemd-sysext refresh
```

Verify the binary and start `tailscaled.service`:

```bash
tailscale version
sudo systemctl enable --now tailscaled.service
sudo tailscale up
```

Check status:

```bash
tailscale status
systemctl status tailscaled.service
```

Available units:

- `tailscaled.service` — node agent daemon (state in `/var/lib/tailscale/tailscaled.state`).
- `tailscale-wait-online.service` — waits until Tailscale is online.
- `tailscale-online.target` — target reached when Tailscale connects.

Override daemon defaults via `/etc/default/tailscaled` if needed.

## NetBird

Enable, fetch, and merge the `netbird` sysext:

```bash
sudo updatectl enable --now netbird
sudo systemd-sysext refresh
```

Verify the binary and start `netbird.service`:

```bash
netbird version
sudo systemctl enable --now netbird.service
sudo netbird up
```

Check status:

```bash
netbird status
systemctl status netbird.service
```

`netbird.service` listens on `unix:///var/run/netbird.sock` and reads optional environment overrides from `/etc/default/netbird` or `/etc/sysconfig/netbird`.

## Disable and Remove

```bash
sudo systemctl disable --now tailscaled.service   # or netbird.service
sudo updatectl disable tailscale                  # or netbird
sudo rm -f /var/lib/extensions/tailscale_*.raw    # or netbird_*.raw
sudo systemd-sysext refresh
```

## Related Pages

- [System Extensions](index.md) — full sysext matrix and management commands.
- [Provisioning and Node Access](../provisioning.md) — SSH and network configuration.
