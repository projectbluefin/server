---
title: "Provisioning and Node Access"
description: "Ignition, SSH access, hostnames, mDNS, and TPM2 credential sealing."
sidebar_position: 4
---

# Provisioning and Node Access

Bluefin Server provisions accounts, SSH access, hostnames, and configuration declaratively via Ignition and `systemd-creds`.

## Node Access Defaults

- **Root account**: Locked by default. On an installed node with no credential or Ignition override, `tty1` prompts for a root password on first boot.
- **SSH daemon**: Installed for diagnostics and administration, but **disabled by default** by systemd presets.
- **Local console**: Start SSH manually when needed:

```bash
sudo systemctl start sshd
```

To enable SSH automatically at boot, supply the `ssh.listen` credential (e.g. `22`) or enable `sshd.service` via Ignition.

## Supported Credentials

Pass credentials via SMBIOS (VMs), `/loader/credentials/*.cred` on the ESP, or Ignition:

| Credential | Purpose |
|---|---|
| `ignition.config` | Inline Ignition JSON applied in the initrd. |
| `ignition.config.url` | URL pointing to an Ignition config (HTTP boot). |
| `ssh.authorized_keys.root` | Authorized SSH public keys for `root`. |
| `ssh.authorized_keys.<user>` | Authorized SSH public keys for `<user>`. |
| `ssh.listen` | Enables `sshd` on the specified TCP port(s). |
| `passwd.hashed-password.root` | Pre-hashed password (`openssl passwd -6`) for `root`. |
| `passwd.hashed-password.<user>` | Pre-hashed password for `<user>`. |
| `sysusers.extra` | `sysusers.d(5)` entries creating local users/groups. |
| `tmpfiles.extra` | `tmpfiles.d(5)` entries creating home directories or files. |
| `bluefin.install-home-server` | Set to `1` by the Home Server installer profile. |

## Encrypt and Seal Credentials with TPM2

Check whether the host exposes a usable TPM2 device:

```bash
systemd-analyze has-tpm2
```

Seal a credential to the local node's TPM2:

```bash
sudo systemd-creds encrypt --with-key=tpm2 --name=ssh.authorized_keys.root \
  authorized_keys /boot/loader/credentials/ssh.authorized_keys.root.cred
```

Use `--with-key=null` only when credentials must boot on any machine without a shared TPM2 (for example, installer sticks or ephemeral test VMs). Null-key credentials are **not encrypted at rest**; treat them as plaintext secrets. They are also refused when Secure Boot is enabled (use `--with-key=tpm2` on Secure Boot nodes, or disable Secure Boot for throwaway testing).

Inspect or decrypt a credential on the target host:

```bash
sudo systemd-creds decrypt /boot/loader/credentials/ssh.authorized_keys.root.cred
```

## Stable SSH Host Keys on Diskless Nodes

Diskless nodes start with an empty `/etc` and generate new SSH host keys on every boot unless persistent host keys are provisioned. To keep host keys stable across reboots, supply `ssh_host_*_key` files via Ignition or encrypted credentials.

## Hostname and mDNS

Nodes without a configured hostname derive `bluefin-<machine-id>` and advertise `<hostname>.local` over mDNS via `systemd-resolved`.

Check or set the static hostname:

```bash
hostnamectl --static
sudo hostnamectl set-hostname <host>
```

## Static Networking

Configure `systemd-networkd` via Ignition by writing a `.network` unit under `/etc/systemd/network/`:

```ini
[Match]
Name=en*

[Network]
Address=192.0.2.10/24
Gateway=192.0.2.1
DNS=192.0.2.53
```

Reload networking after changes:

```bash
sudo networkctl reload
networkctl status
```

## Ignition Rules

- Ignition runs in the initrd on every boot. Write **idempotent** configs (`overwrite: true` where appropriate).
- Do not modify `/usr`; `/usr` is read-only under dm-verity.
- Place persistent state under `/var` and configuration under `/etc`.
- Do not use `storage.filesystems` to reformat an existing persistent `/var` disk on every boot.
