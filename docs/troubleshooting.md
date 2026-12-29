# Troubleshooting

Use this guide to diagnose diskless boot failures, size RAM, collect logs, inspect failed services, and opt nodes into the testing branch.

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

## Opt into the testing branch

Use `testing` to validate fixes before the weekly Tuesday `stable` promotion. `testing` updates every time a new change goes into Bluefin. 

### Installed nodes (disk install)

Bluefin Server ships `/usr/lib/sysupdate-testing.d/` alongside `/usr/lib/sysupdate.d/`, pointing at the rolling `testing` GitHub pre-release (`https://github.com/projectbluefin/server/releases/download/testing/`). Opt in with a standard `tmpfiles.d` drop-in (or Ignition file):

```bash
# Switch to the testing channel
sudo mkdir -p /etc/tmpfiles.d
echo 'L /run/sysupdate.d - - - - /usr/lib/sysupdate-testing.d' | sudo tee /etc/tmpfiles.d/bluefin-testing.conf
sudo systemd-tmpfiles --create /etc/tmpfiles.d/bluefin-testing.conf

# Check and apply updates natively with updatectl / systemd-sysupdate
sudo updatectl check
sudo updatectl update host

# Switch back to stable
sudo rm -f /etc/tmpfiles.d/bluefin-testing.conf /run/sysupdate.d
```

- Because `/run/sysupdate.d` outranks `/usr/lib/sysupdate.d` and sits below `/etc/sysupdate.d`, enabled optional features (`/etc/sysupdate.d/<feature>.feature.d/`) continue to work in lock-step.
- `testing` is `x86_64`-only; independent components (`k0s`, `nvidia-container-toolkit`) stay on `releases/latest/download/`.
- **Upgrading from an older `testing` setup:** If a node previously used `/etc/bluefin/channel`, add `/etc/tmpfiles.d/bluefin-testing.conf` above after updating; rolling back to a pre-cutover image requires removing `/etc/tmpfiles.d/bluefin-testing.conf` first.
- To return to the previous `stable` slot sooner, select it in the `systemd-boot` menu (or run `sudo bootctl set-oneshot <entry-id>` using an entry ID from `sudo bootctl list`, then reboot).

### Diskless / network-boot nodes

Diskless nodes have no A/B slots. Point Booty (or your HTTP/PXE boot server) at `ghcr.io/projectbluefin/bluefin-server:testing` (or a specific build tag `ghcr.io/projectbluefin/bluefin-server:<ver>`) and reboot. To return to `stable`, point the boot server back to `ghcr.io/projectbluefin/bluefin-server:stable` (or `:latest`) and reboot. See [Network Boot](network-boot.md).

### Fresh USB installs

Download `bluefin-server-installer_<ver>.raw` (or `bluefin-server-netboot_<ver>.esp.raw` for USB diskless boot) from the rolling `testing` pre-release on [GitHub Releases](https://github.com/projectbluefin/server/releases/tag/testing) (or pull from `ghcr.io/projectbluefin/bluefin-server:testing`), verify it against `SHA256SUMS.gpg` per [Updates and Verification](updates.md#verify-a-release), and flash it per [Offline USB Installer](usb-installer.md#write-the-usb-stick).

### Verify the active version

```bash
grep ^IMAGE_VERSION= /etc/os-release
updatectl list
sudo bootctl list
```

## Related Pages

- [Network Boot](network-boot.md) — HTTP boot and Ignition verification.
- [Updates and Verification](updates.md) — rollback, boot counting, and release checks.
- [System Extensions](sysexts/index.md) — extension status and refresh commands.
