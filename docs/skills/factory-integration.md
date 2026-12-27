---
name: factory-integration
description: How Bluefin Server serves as the OS for the downstream CI/OS factory and why runtimes ship only as opt-in sysexts.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
---
# Factory Integration

## When to Use

- Deciding whether a component belongs in base `/usr`, an opt-in sysext, or a system container.
- Understanding why SSH and container runtimes are disabled by default.

## When NOT to Use

- Building or operating k0s — see [k0s-sysext.md](k0s-sysext.md) and [`docs/sysexts/k0s.md`](../sysexts/k0s.md).

## Role and Boundaries

- **Base `/usr`**: minimal freedesktop-sdk runtime, `systemd`, `systemd-networkd`, `systemd-resolved`, NFS/iSCSI clients, `machinectl`, and the Homebrew seed archive.
- **Opt-in runtimes (sysexts only)**: Kubernetes (`k0s`, `kubeadm`, `homelab` + add-ons), container engines (`podman`, `docker`, `nspawn-org`), storage (`zfs`), GPU (`nvidia-open-595`, `nvidia-open-620`, `nvidia-container-toolkit`), and VPN (`tailscale`, `netbird`). None are enabled by base-OS presets.
- **SSH**: OpenSSH is installed for diagnostics but disabled by default via preset (`os-sshd-preset.bst`). Enable explicitly via `systemctl start sshd`, `ssh.listen`, or Ignition.

## See also

- [AGENTS.md](../../AGENTS.md) — hard rules.
- [`docs/sysexts/index.md`](../sysexts/index.md) — complete 15-sysext matrix.
