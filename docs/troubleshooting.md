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

## Updates stuck on "No update needed"

**Symptom**: an installed node stays on an old version while newer releases exist, and `systemd-sysupdate` reports "No update needed".

**Cause**: an optional feature enabled under `/etc/sysupdate.d/<feature>.feature.d/` has been retired from the releases. `systemd-sysupdate` only applies an update when the release provides every enabled feature. The known example is `homebrew`: Homebrew is now [part of the base image](system-containers.md).

Newer releases archive retired drop-ins automatically. A node that stalled before getting that cleanup needs this manual fix once.

1. List the features that have a drop-in:

   ```bash
   ls -d /etc/sysupdate.d/*.feature.d
   ```

2. If `homebrew` is not the one, check each listed feature. Find its transfer files and the file names they expect, then compare those names with the newest release manifest:

   ```bash
   grep -l 'Features=.*<feature>' /usr/lib/sysupdate.d/*.transfer
   grep '^MatchPattern=' <transfer-file>
   curl -fsSL https://github.com/projectbluefin/server/releases/latest/download/SHA256SUMS
   ```

   The first `MatchPattern=` is the release file name, with `@v` standing for the version. A feature is retired if the manifest lists no matching file.

3. Move the retired feature's drop-in aside and start the update (shown for `homebrew`):

   ```bash
   sudo mv /etc/sysupdate.d/homebrew.feature.d /etc/sysupdate.d/homebrew.feature.d.disabled
   sudo systemctl start systemd-sysupdate.service
   journalctl -u systemd-sysupdate.service -b
   ```

The update is staged into the inactive slot and takes effect after a reboot. See [Automatic Updates and Rollback](updates.md#automatic-updates-and-rollback).

## Opt into the testing branch

Use `testing` to validate fixes before the weekly Tuesday `stable` promotion. `testing` updates every time a new change goes into Bluefin. 

### Installed nodes (disk install)

Track `testing` persistently (writes `/etc/bluefin/channel`, or provision that file containing `testing` via Ignition):

```bash
# Switch to the testing channel (systemd-sysupdate.timer follows ghcr.io/projectbluefin/bluefin-server:testing)
sudo bluefinctl channel testing

# Check the configured channel
bluefinctl channel

# Switch back to stable
sudo bluefinctl channel stable
```

Or pull a single `testing` pre-release without changing `/etc/bluefin/channel`:

```bash
# Check enabled optional features (enable any needed extensions first so they update in lock-step)
updatectl features

# Pull the newest testing pre-release into the inactive A/B slot
sudo bluefinctl update-testing

# Or pull a specific pre-release tag
sudo bluefinctl update-testing v<ver>

# Reboot into the staged testing slot
sudo reboot
```

- Both commands resolve the newest `testing` version from `ghcr.io/projectbluefin/bluefin-server:testing` (avoiding GitHub API rate limits), download from GitHub Releases, verify against `/usr/lib/systemd/import-pubring.pgp`, and install with boot counting (`TriesLeft=3`).
- Enabled optional features (sysexts and `kernel-mainline`) update in lock-step; enable any needed extensions before updating.
- On the timer, `bluefinctl sysupdate` updates only the host OS and image-locked features. Manual `bluefinctl update-testing` also updates independent components (`k0s` when `/var/lib/k0s/k0s.raw` exists and `nvidia-container-toolkit` when `/var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw` exists); on k0s clusters, update controllers before workers.
- `updatectl check` and `updatectl update host` always use `stable`. To check `testing` immediately, run `sudo systemctl start systemd-sysupdate.service`.
- Without `bluefinctl channel testing`, nothing persists under `/etc`, so the node automatically returns to `stable` once a newer weekly `stable` release ships. To return to the previous `stable` slot sooner, select it in the `systemd-boot` menu (or run `sudo bootctl set-oneshot <entry-id>` using an entry ID from `sudo bootctl list`, then reboot).

### Diskless / network-boot nodes

Diskless nodes have no A/B slots and cannot run `bluefinctl update-testing`.

Point Booty (or your HTTP/PXE boot server) at `ghcr.io/projectbluefin/bluefin-server:testing` (or a specific pre-release tag `v<ver>` from GitHub Releases) and reboot. To return to `stable`, point the boot server back to `ghcr.io/projectbluefin/bluefin-server:stable` (or `:latest`) and reboot. See [Network Boot](network-boot.md).

### Fresh USB installs

Download `bluefin-server-installer_<ver>.raw` (or `bluefin-server-netboot_<ver>.esp.raw` for USB diskless boot) from a pre-release on [GitHub Releases](https://github.com/projectbluefin/server/releases) (or pull from `ghcr.io/projectbluefin/bluefin-server:testing`), verify it against `SHA256SUMS.gpg` per [Updates and Verification](updates.md#verify-a-release), and flash it per [Offline USB Installer](usb-installer.md#write-the-usb-stick).

### Verify the active version

```bash
grep ^IMAGE_VERSION= /etc/os-release
sudo bluefinctl update-status
sudo bootctl list
```

## Related Pages

- [Network Boot](network-boot.md) — HTTP boot and Ignition verification.
- [Updates and Verification](updates.md) — rollback, boot counting, and release checks.
- [System Extensions](sysexts/index.md) — extension status and refresh commands.
