# Updates and Verification

Bluefin Server uses `systemd-sysupdate` (`updatectl`) for atomic A/B OS updates with automatic boot-counted rollback and signed release manifests.

## Release Channels

| Channel | Tag / OCI Ref | Cadence | Purpose |
|---|---|---|---|
| **testing** | GitHub Pre-release `v<ver>`, `ghcr.io/projectbluefin/bluefin-server:testing` | Every merge to `main` | Continuous integration builds. |
| **stable** | GitHub Latest `v<ver>`, `ghcr.io/projectbluefin/bluefin-server:stable`, `:latest` | Promoted weekly on Tuesdays | Releases aged ≥ 48h that pass provenance and E2E checks. |

## Check and Apply Updates

Installed nodes expose three `updatectl` targets: `host` (the OS and image-locked sysexts), `component:k0s`, and `component:nvidia-container-toolkit`.

```bash
# List installed targets and versions
updatectl list

# Check for newer releases
sudo updatectl check
sudo updatectl check component:k0s
sudo updatectl check component:nvidia-container-toolkit

# Apply OS update into the inactive slot
sudo updatectl update host
```

Apply independent component updates separately:

```bash
sudo systemd-sysupdate --component=k0s list
sudo systemd-sysupdate --component=k0s update
sudo systemd-sysupdate --component=nvidia-container-toolkit list
sudo systemd-sysupdate --component=nvidia-container-toolkit update
```

### Try a Testing Release

Installed nodes can pull one `testing` pre-release without changing `/etc`:

```bash
sudo bluefin-host update-testing            # newest pre-release
sudo bluefin-host update-testing v<ver>     # a specific one
```

Enable any optional extensions first so they update with the OS, then reboot. The command also updates `k0s` and `nvidia-container-toolkit` if installed; update k0s controllers before workers. The OS returns to `stable` once a newer `stable` release ships. Diskless nodes cannot use this command; boot a testing image instead.

## Kernel Selection (LTS Default vs. Mainline)

Bluefin Server boots an LTS kernel by default and offers a mainline kernel as an opt-in feature (`kernel-mainline`). See [Switching Kernels](switching-kernels.md).

## Automatic Updates and Rollback

Installed nodes enable `systemd-sysupdate.timer` and `systemd-sysupdate-reboot.timer` by default.

1. `systemd-sysupdate` downloads the new `/usr`, `usr-verity`, and Disk UKI into the inactive A/B **Slot**.
2. The new Disk UKI starts with `TriesLeft=3` boot counting.
3. `systemd-boot-check-no-failures.service` gates `boot-complete.target`. Only a boot with no failed units is marked good.
4. `bluefin-boot-deadline.timer` reboots a counted boot that fails to reach `boot-complete.target` within 15 minutes. After three failed attempts, `systemd-boot` automatically rolls back to the previous slot.

Check update timers and health status:

```bash
systemctl is-active systemd-sysupdate.timer systemd-sysupdate-reboot.timer bluefin-boot-deadline.timer
sudo bluefin-host update-status
```

### Diskless Update Check

Diskless nodes do not run `systemd-sysupdate` timers. Instead, `bluefin-diskless-update-check` checks the boot server for a newer signed release and creates `/run/reboot-required` when an update is available (unless pinned to a versioned image).

## Reboot Holds and Coordination

- **Local hold**: Create `/run/reboot-lock` (until reboot) or `/etc/reboot-lock` (persistent) to pause automatic update reboots. Remove the file to resume.
- **Kubernetes nodes**: `bluefin-host kube-interlock` suppresses `systemd-sysupdate-reboot.service` and sets `/run/reboot-required` so `kured` drains and reboots the node safely.
- **Non-Kubernetes clusters (FleetLock)**: Configure `bluefin-host reboot-lock` to acquire a FleetLock lease before rebooting and release it via `bluefin-reboot-lock-release.service` after a healthy boot.

## Verify a Release

Every release publishes `SHA256SUMS`, `SHA256SUMS.gpg`, and an SPDX 2.3 SBOM (`bluefin-server_<ver>.spdx.json`).

On any Bluefin Server node, verify the manifest against the built-in keyring at `/usr/lib/systemd/import-pubring.pgp`:

```bash
curl -fsSLO https://github.com/projectbluefin/server/releases/latest/download/SHA256SUMS
curl -fsSLO https://github.com/projectbluefin/server/releases/latest/download/SHA256SUMS.gpg
gpgv --keyring /usr/lib/systemd/import-pubring.pgp SHA256SUMS.gpg SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS
```

Verify Sigstore provenance and SBOM attestations with GitHub CLI:

```bash
gh attestation verify bluefin-server_<ver>.raw --owner projectbluefin
```

To verify offline from another host, download `files/os/sysupdate-keys/import-pubring.gpg` from `projectbluefin/server` and pass it to `gpgv --keyring`.

## Related Pages

- [Boot and Install](boot-and-install.md) — slot layout and UKI architecture.
- [Switching Kernels](switching-kernels.md) — opt into the mainline kernel or switch back to LTS.
- [System Extensions](sysexts/index.md) — how image-locked sysexts follow OS updates and rollback.
- [Secure Boot](secure-boot.md) — signing key inventory and rotation.
