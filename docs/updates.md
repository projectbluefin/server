# Updates and Verification

Bluefin Server uses `systemd-sysupdate` (`updatectl`) for atomic A/B OS updates with automatic boot-counted rollback and signed release manifests.

## Release Channels

| Channel | Tag / OCI Ref | Cadence | Purpose |
|---|---|---|---|
| **testing** | Rolling GitHub Pre-release `testing` (and immutable `v<ver>`), `ghcr.io/projectbluefin/bluefin-server:testing` | Every merge to `main` | Continuous integration builds. |
| **stable** | GitHub Latest `v<ver>`, `ghcr.io/projectbluefin/bluefin-server:stable`, `:latest` | Promoted weekly on Tuesdays | Releases aged ≥ 48h that pass provenance and E2E checks. |

## ARM64 (`aarch64`) Servers

ARM64 servers do not update themselves yet. GitHub Releases carry only x86_64 files, so `updatectl`, `systemd-sysupdate`, and the k0s and NVIDIA Container Toolkit component fetches are pointed at a release location that does not exist on ARM64: they fail with a download error and write nothing. Automatic updates are switched off as well, so an ARM64 server receives no OS or kernel security fixes until you move it yourself.

To move to a newer version, pull the newer ARM64 image `ghcr.io/projectbluefin/bluefin-server-aarch64:stable` and reinstall or network-boot from it. Check for a new version every Tuesday, when a new image is published.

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

See [Opt into the testing branch](troubleshooting.md#opt-into-the-testing-branch) for instructions covering installed nodes (via `tmpfiles.d` linking `/run/sysupdate.d` to `/usr/lib/sysupdate-testing.d`), diskless/network-boot nodes, fresh USB installs, and returning to `stable`.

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
updatectl list
```

## Reboot Holds and Coordination

- **Local hold**: Create `/run/reboot-lock` (until reboot) or `/etc/reboot-lock` (persistent) to pause automatic update reboots. Remove the file to resume.
- **Kubernetes nodes**: `/usr/libexec/bluefin-host kube-interlock` suppresses `systemd-sysupdate-reboot.service` and sets `/run/reboot-required` so `kured` drains and reboots the node safely.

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
