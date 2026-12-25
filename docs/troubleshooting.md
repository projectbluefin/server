---
title: "Troubleshooting"
description: "Minimum RAM for diskless boot, failure symptoms, log capture, and recovery."
sidebar_position: 8
---

# Troubleshooting

Use this guide to diagnose diskless boot failures, size RAM, collect logs, and inspect failed services.

## Minimum RAM for Diskless Boot

Diskless nodes load the entire compressed OS DDI into tmpfs RAM before pivoting into `/usr` and keeping a writable tmpfs root.

- Plan at least **4 GiB RAM** for minimal diskless nodes.
- Plan **8 GiB+ RAM** when enabling Kubernetes (`kubeadm` or `k0s`), Homelab add-ons, or large container workloads.
- When the image cannot fit, the initrd stops before the download, prints `BLUEFIN: NOT ENOUGH RAM FOR A DISKLESS BOOT` with the RAM needed, and reboots.

## Common Failure Symptoms

| Symptom | Likely Cause | Next Step |
|---|---|---|
| Initrd loops retrying download | Network/DHCP failure or unreachable boot origin URL | Inspect initrd console logs; verify HTTP server serves `bluefin-server_<ver>.raw`, `SHA256SUMS`, and `SHA256SUMS.gpg`. |
| Signature verification failed | Missing/tampered `SHA256SUMS.gpg` or wrong signing key | Re-sync release artifacts and verify with `gpgv --keyring /usr/lib/systemd/import-pubring.pgp`. |
| `bluefin-ignition-credentials.service` fails | Bad/missing `bluefin-node.ign.gpg`, unreadable keyring, or HTTP error | Run `journalctl -u bluefin-ignition-credentials.service -b`. |
| Secure Boot refusal at boot | Bluefin keys not enrolled in firmware | Clear PK into Setup Mode and reboot. See [Secure Boot](secure-boot.md). |
| `modprobe zfs` or `nvidia` says not found | Bare `modprobe` ignores sysext module indexes | Load via the boot unit or `sudo /usr/libexec/bluefin-sysext-modules --basedir`. See [System Extensions](sysexts/index.md#kernel-module-sysexts). |
| `systemd-sysext` refuses to merge | Extension version does not match host `VERSION_ID` | Match image-locked extension versions to `/etc/os-release`. |
| SSH connection refused | `sshd` is disabled by default | Start manually with `sudo systemctl start sshd` or provision `ssh.listen`. |

## Check System Health

```bash
systemctl --failed
journalctl -p err -b
systemd-sysext status
sudo bootctl status
```

## Collect Logs

View logs for a specific service or the previous boot:

```bash
journalctl -u <unit> -b --no-pager
journalctl -b -1
```

On diskless nodes, the journal lives in RAM and is lost on reboot unless you either:

- Mount a persistent `/var` partition via Ignition (do not reformat on every boot).
- Stream logs off-node with `systemd-journal-upload`.
- Capture serial console output (`console=ttyS0,115200`) on your hypervisor or BMC.

## Recovery

- **Failed OS update**: Let boot counting (`TriesLeft=3`) roll back automatically to the previous slot, or pick the previous UKI from the `systemd-boot` menu.
- **Stuck counted boot**: `bluefin-boot-deadline.timer` reboots after 15 minutes if `boot-complete.target` is never reached.
- **Broken `/etc` state on a diskless node**: Fix the Ignition config and reboot; diskless nodes start from a clean `/etc` every boot.

## Related Pages

- [Network Boot](network-boot.md) — HTTP boot and Ignition verification.
- [Updates and Verification](updates.md) — rollback, boot counting, and release checks.
- [System Extensions](sysexts/index.md) — extension status and refresh commands.
